"""Git 변경 사항을 분석해 커밋 메시지와 PR 초안을 자동 생성하는 CLI 진입점.

Git 수집 -> (선택) safe-mode 정제 -> 프롬프트 생성 -> AI REST API 호출 -> 규칙 검증 순으로 실행한다.
"""

import argparse
import sys

from ai_client import AiApiError, AiRestClient
from config import (
    ApiConfig,
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_LINES,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    load_api_key,
    load_base_url,
    load_convention,
)
from git_collector import GitCollectionError, collect_git_changes
from prompt_builder import build_commit_messages, build_pr_messages
from sanitizer import apply_safe_mode
from validator import validate_and_refine_commit, validate_and_refine_pr


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """commit/pr 서브커맨드가 공통으로 사용하는 API·안전모드·컨벤션 옵션을 등록한다."""
    # 미션 문서의 단일 대시(-model)와 표준 POSIX(--model) 표기를 모두 지원한다.
    parser.add_argument(
        "--model",
        "-model",
        default=DEFAULT_MODEL,
        help=f"사용할 AI 모델명 (기본값: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--temperature",
        "-temperature",
        type=float,
        default=DEFAULT_TEMPERATURE,
        help=f"응답 다양성 제어 값 0.0~2.0 (기본값: {DEFAULT_TEMPERATURE})",
    )
    parser.add_argument(
        "--max-tokens",
        "-max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=f"응답 최대 토큰 수 (기본값: {DEFAULT_MAX_TOKENS})",
    )
    parser.add_argument(
        "--safe-mode",
        "-safe-mode",
        action="store_true",
        help="민감정보 마스킹 및 diff 전송량 제한(파일/줄 수) 활성화",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=DEFAULT_MAX_FILES,
        help=f"safe-mode 최대 전송 파일 수 (기본값: {DEFAULT_MAX_FILES})",
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=DEFAULT_MAX_LINES,
        help=f"safe-mode 최대 전송 줄 수 (기본값: {DEFAULT_MAX_LINES})",
    )
    parser.add_argument(
        "--convention",
        default=None,
        help="팀 컨벤션 설정 JSON 파일 경로 (미지정 시 .ai-gitgen.json 자동 로드)",
    )
    parser.add_argument(
        "--context",
        default="",
        help="변경 배경이나 요구사항 등 AI에게 추가로 전달할 한 줄 맥락",
    )


def build_parser() -> argparse.ArgumentParser:
    """CLI 명령어(commit, pr)와 옵션을 파싱하는 ArgumentParser를 생성한다."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Git 변경 사항(git status/diff)을 분석해 커밋 메시지와 PR 초안을 생성합니다.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    commit_parser = subparsers.add_parser(
        "commit", help="현재 변경 사항을 바탕으로 커밋 메시지 초안 생성"
    )
    _add_common_options(commit_parser)
    commit_parser.add_argument(
        "--no-body",
        action="store_true",
        help="커밋 본문을 생략하고 제목 1줄만 생성",
    )

    pr_parser = subparsers.add_parser(
        "pr", help="현재 변경 사항을 바탕으로 Pull Request 제목/본문 초안 생성"
    )
    _add_common_options(pr_parser)

    return parser


def _validate_cli_args(args: argparse.Namespace) -> None:
    """API 호출 전 수치형 CLI 옵션의 유효 범위를 먼저 검증한다."""
    if not (0.0 <= args.temperature <= 2.0):
        raise ValueError("--temperature 값은 0.0 이상 2.0 이하로 지정해야 합니다.")
    if args.max_tokens <= 0:
        raise ValueError("--max-tokens 값은 1 이상이어야 합니다.")
    if args.max_files <= 0 or args.max_lines <= 0:
        raise ValueError("--max-files와 --max-lines 값은 1 이상이어야 합니다.")


def _print_warnings(warnings: list[str]) -> None:
    """후처리 검증 과정에서 보정된 항목이 있으면 경고 로그로 알린다."""
    for warning in warnings:
        print(f"[WARN] {warning}")


def run(argv: list[str] | None = None) -> int:
    """CLI 전체 흐름을 실행하고 종료 코드(0: 정상, 1: 오류)를 반환한다."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        _validate_cli_args(args)
        api_key = load_api_key()
        convention = load_convention(args.convention)
        git_changes = collect_git_changes()
    except (ValueError, FileNotFoundError, GitCollectionError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not git_changes.has_changes:
        target_label = "커밋 메시지를" if args.command == "commit" else "PR 초안을"
        print(f"[INFO] 변경 사항이 없습니다. {target_label} 생성하지 않고 종료합니다.")
        return 0

    print(
        f"[INFO] Git status 수집 완료: {len(git_changes.changed_files)}개 파일 변경 감지"
    )
    print(f"[INFO] Git diff 수집 완료: {git_changes.diff_line_count}줄")

    diff_to_send = git_changes.diff_text
    if args.safe_mode:
        # 외부 API 전송 전 민감정보를 가리고 파일/줄 수를 잘라 보안·비용 위험을 줄인다.
        sanitized = apply_safe_mode(
            diff_to_send,
            max_files=args.max_files,
            max_lines=args.max_lines,
        )
        diff_to_send = sanitized.sanitized_diff
        print(
            f"[INFO] safe-mode 적용: 민감정보 {sanitized.masked_count}건 마스킹, "
            f"{sanitized.included_files}/{sanitized.total_files}개 파일, "
            f"{sanitized.included_lines}/{sanitized.original_lines}줄 전송"
        )

    include_body = (
        False
        if args.command == "commit" and getattr(args, "no_body", False)
        else convention.commit_body_required
    )
    if args.command == "commit":
        convention.commit_body_required = include_body
        messages = build_commit_messages(
            status_text=git_changes.status_text,
            diff_text=diff_to_send,
            changed_files=git_changes.changed_files,
            convention=convention,
            extra_context=args.context,
        )
    else:
        messages = build_pr_messages(
            status_text=git_changes.status_text,
            diff_text=diff_to_send,
            changed_files=git_changes.changed_files,
            convention=convention,
            extra_context=args.context,
        )

    api_config = ApiConfig(
        api_key=api_key,
        base_url=load_base_url(),
        model=args.model,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
    )
    client = AiRestClient(api_config)

    print(
        f"[INFO] AI API 요청 중... "
        f"(model={api_config.model}, temperature={api_config.temperature}, "
        f"max_tokens={api_config.max_tokens})"
    )
    try:
        response = client.generate(messages)
    except AiApiError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    try:
        if args.command == "commit":
            commit_result = validate_and_refine_commit(
                response.content,
                changed_files=git_changes.changed_files,
                include_body=include_body,
            )
            _print_warnings(commit_result.warnings)
            print(f"[DONE] 커밋 메시지 생성 완료 (AI API 호출 횟수: {client.call_count}회)\n")
            print("--- Commit Message ---")
            print(commit_result.formatted())
            print("----------------------")
        else:
            pr_result = validate_and_refine_pr(
                response.content,
                changed_files=git_changes.changed_files,
            )
            _print_warnings(pr_result.warnings)
            print(f"[DONE] PR 초안 생성 완료 (AI API 호출 횟수: {client.call_count}회)\n")
            print("--- PR Title ---")
            print(pr_result.title)
            print("\n--- PR Body ---")
            print(pr_result.body)
            print("----------------------")
    except ValueError as exc:
        print(f"[ERROR] 출력 형식 검증 실패: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(run())
