"""핵심 모듈(수집·마스킹·프롬프트·REST 클라이언트·검증·CLI) 동작을 검증하는 단위 테스트.

외부 AI API를 실제로 호출하지 않고 모킹(unittest.mock)으로 예외·정상 흐름을 재현한다.
"""

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from ai_client import AiApiError, AiRestClient
from config import ApiConfig, ConventionConfig
from git_collector import collect_git_changes, parse_changed_files
import main
from prompt_builder import build_commit_messages, build_pr_messages
from sanitizer import apply_safe_mode, mask_sensitive_data
from validator import validate_and_refine_commit, validate_and_refine_pr


class TestGitCollector(unittest.TestCase):
    """git status 파싱 및 실제 임시 Git 저장소에서의 변경 사항 수집을 검증한다."""

    def test_parse_changed_files_preserves_leading_space(self) -> None:
        raw_status = " M main.py\nA  config.py\nR  old.py -> new.py\n?? notes.md"
        files = parse_changed_files(raw_status)
        self.assertEqual(files, ["main.py", "config.py", "new.py", "notes.md"])

    def test_collect_git_changes_in_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=repo,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Tester"], cwd=repo, check=True
            )

            sample = repo / "app.py"
            sample.write_text("print('v1')\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(
                ["git", "commit", "-m", "init"],
                cwd=repo,
                check=True,
                capture_output=True,
            )

            # 변경 사항이 없을 때 has_changes가 False인지 확인
            clean_changes = collect_git_changes(repo)
            self.assertFalse(clean_changes.has_changes)

            # 파일 수정 후 status와 diff가 모두 수집되는지 확인
            sample.write_text("print('v2')\n", encoding="utf-8")
            dirty_changes = collect_git_changes(repo)
            self.assertTrue(dirty_changes.has_changes)
            self.assertEqual(dirty_changes.changed_files, ["app.py"])
            self.assertIn("print('v2')", dirty_changes.diff_text)


class TestSanitizer(unittest.TestCase):
    """safe-mode의 민감정보 마스킹과 diff 크기 제한 정책을 검증한다."""

    def test_mask_sensitive_patterns(self) -> None:
        sample_diff = (
            '+API_KEY="sk-proj-1234567890abcdefghijklmnop"\n'
            "+email = 'dev.user@example.com'\n"
            "+phone = '010-1234-5678'\n"
            "+Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\n"
        )
        masked, count = mask_sensitive_data(sample_diff)
        self.assertGreaterEqual(count, 4)
        self.assertNotIn("sk-proj-1234567890", masked)
        self.assertNotIn("dev.user@example.com", masked)
        self.assertNotIn("010-1234-5678", masked)
        self.assertIn("[MASKED_EMAIL]", masked)
        self.assertIn("[MASKED_PHONE]", masked)

    def test_limit_diff_by_files_and_lines(self) -> None:
        blocks = [
            f"diff --git a/file{i}.py b/file{i}.py\n" + "\n".join(
                f"+line {j}" for j in range(15)
            )
            for i in range(5)
        ]
        big_diff = "\n".join(blocks)
        result = apply_safe_mode(big_diff, max_files=2, max_lines=20)
        self.assertTrue(result.truncated)
        self.assertEqual(result.total_files, 5)
        self.assertEqual(result.included_files, 2)
        self.assertEqual(result.included_lines, 20)
        self.assertIn("[safe-mode]", result.sanitized_diff)


class TestValidator(unittest.TestCase):
    """커밋/PR 출력 길이 및 필수 섹션 검증·후처리 로직을 검증한다."""

    def test_commit_title_truncation_and_body_fallback(self) -> None:
        long_title = "feat: " + "아주긴커밋제목" * 15
        result = validate_and_refine_commit(long_title, changed_files=["main.py"])
        self.assertLessEqual(len(result.title), 72)
        self.assertTrue(result.body.startswith("- "))
        self.assertGreaterEqual(len(result.warnings), 2)

    def test_pr_required_sections_auto_fill(self) -> None:
        raw_pr = "TITLE: " + "feat: " + "PR제목" * 30 + "\nBODY:\n## What\n- 로직 수정"
        result = validate_and_refine_pr(raw_pr, changed_files=["ai_client.py"])
        self.assertLessEqual(len(result.title), 80)
        self.assertIn("## Why", result.body)
        self.assertIn("## What", result.body)
        self.assertIn("## How to Test", result.body)
        self.assertGreaterEqual(len(result.warnings), 2)


class TestAiRestClientAndCli(unittest.TestCase):
    """REST API 응답 파싱, HTTP 오류 메시지, CLI 인자 파싱을 검증한다."""

    def test_generate_success_and_call_count(self) -> None:
        fake_payload = {
            "model": "gpt-4o-mini",
            "choices": [{"message": {"content": "feat: 테스트 커밋\n\n- main.py 수정"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 20},
        }

        class DummyResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return json.dumps(fake_payload).encode("utf-8")

        client = AiRestClient(ApiConfig(api_key="test-key"))
        messages = build_commit_messages(" M main.py", "+x = 1", ["main.py"], ConventionConfig())

        with patch("urllib.request.urlopen", return_value=DummyResponse()):
            resp = client.generate(messages)

        self.assertEqual(client.call_count, 1)
        self.assertIn("feat: 테스트 커밋", resp.content)

    def test_http_401_error_message(self) -> None:
        client = AiRestClient(ApiConfig(api_key="invalid-key"))
        err_body = BytesIO(json.dumps({"error": {"message": "Invalid key"}}).encode("utf-8"))
        http_err = urllib.error.HTTPError(
            url="https://api.openai.com/v1/chat/completions",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=err_body,
        )
        messages = build_pr_messages(" M main.py", "+x = 1", ["main.py"], ConventionConfig())

        with patch("urllib.request.urlopen", side_effect=http_err):
            with self.assertRaises(AiApiError) as ctx:
                client.generate(messages)

        self.assertIn("401", str(ctx.exception))
        self.assertIn("인증 실패", str(ctx.exception))

    def test_cli_accepts_both_single_and_double_dash_options(self) -> None:
        parser = main.build_parser()
        args = parser.parse_args(
            [
                "commit",
                "-model",
                "gpt-4o",
                "-temperature",
                "0.5",
                "-max-tokens",
                "400",
                "-safe-mode",
            ]
        )
        self.assertEqual(args.model, "gpt-4o")
        self.assertEqual(args.temperature, 0.5)
        self.assertEqual(args.max_tokens, 400)
        self.assertTrue(args.safe_mode)

    def test_cli_missing_api_key_returns_error(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            code = main.run(["commit"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
