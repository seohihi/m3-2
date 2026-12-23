"""Git 변경 사항을 분석해 커밋 메시지와 PR 초안을 자동 생성하는 CLI 진입점.

Git 수집 -> (선택) safe-mode 정제 -> 프롬프트 생성 -> AI REST API 호출 -> 규칙 검증 순으로 실행한다.
"""

import argparse
import sys

from ai_client import (
    AiApiError,
    AiRestClient,
    ApiConfig,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    load_api_key,
    load_base_url,
)
from formatter import (
    build_commit_messages,
    build_pr_messages,
    validate_and_refine_commit,
    validate_and_refine_pr,
)
from git_utils import (
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_LINES,
    GitCollectionError,
    apply_safe_mode,
    collect_git_changes,
)


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """commit과 pr 명령어가 공통으로 사용하는 API·안전모드 옵션을 등록한다."""
    # 미션 예시의 단일 대시(-model)와 표준 POSIX(--model) 표기를 모두 지원한다.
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
        help=f"민감정보 마스킹 및 diff 전송 제한(최대 {DEFAULT_MAX_FILES}파일/{DEFAULT_MAX_LINES}줄) 활성화",
    )
    parser.add_argument(
        "--context",
        default="",
        help="변경 배경 등 AI에게 추가로 전달할 한 줄 맥락",
    )


def build_parser() -> argparse.ArgumentParser:
    """commit/pr 서브커맨드를 지원하는 CLI 인자 파서를 생성한다."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="git status/diff를 분석해 커밋 메시지와 PR 초안을 생성하는 CLI 도구입니다.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    commit_parser = subparsers.add_parser("commit", help="커밋 메시지 초안 생성")
    _add_common_options(commit_parser)
    commit_parser.add_argument(
        "--no-body",
        action="store_true",
        help="커밋 본문을 생략하고 제목 1줄만 생성",
    )

    pr_parser = subparsers.add_parser("pr", help="Pull Request 제목/본문 초안 생성")
    _add_common_options(pr_parser)

    return parser


def run(argv: list[str] | None = None) -> int:
    """전체 자동화 파이프라인을 실행하고 종료 코드(0: 정상, 1: 오류)를 반환한다."""
    args = build_parser().parse_args(argv)

    # API 호출 전에 파라미터 범위·환경변수·Git 루트를 먼저 검증해 불필요한 비용을 막는다.
    try:
        if not (0.0 <= args.temperature <= 2.0):
            raise ValueError("--temperature 값은 0.0 이상 2.0 이하로 지정해야 합니다.")
        if args.max_tokens <= 0:
            raise ValueError("--max-tokens 값은 1 이상이어야 합니다.")

        api_key = load_api_key()
        git_changes = collect_git_changes()
    except (ValueError, GitCollectionError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not git_changes.has_changes:
        target = "커밋 메시지를" if args.command == "commit" else "PR 초안을"
        print(f"[INFO] 변경 사항이 없습니다. {target} 생성하지 않고 종료합니다.")
        return 0

    print(f"[INFO] Git status 수집 완료: {len(git_changes.changed_files)}개 파일 변경 감지")
    print(f"[INFO] Git diff 수집 완료: {git_changes.diff_line_count}줄")

    diff_to_send = git_changes.diff_text
    if args.safe_mode:
        sanitized = apply_safe_mode(diff_to_send)
        diff_to_send = sanitized.sanitized_diff
        print(
            f"[INFO] safe-mode 적용: 민감정보 {sanitized.masked_count}건 마스킹, "
            f"{sanitized.included_files}/{sanitized.total_files}개 파일, "
            f"{sanitized.included_lines}/{sanitized.original_lines}줄 전송"
        )

    include_body = not getattr(args, "no_body", False)
    if args.command == "commit":
        messages = build_commit_messages(
            status_text=git_changes.status_text,
            diff_text=diff_to_send,
            changed_files=git_changes.changed_files,
            include_body=include_body,
            extra_context=args.context,
        )
    else:
        messages = build_pr_messages(
            status_text=git_changes.status_text,
            diff_text=diff_to_send,
            changed_files=git_changes.changed_files,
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
        raw_output = client.generate(messages)
    except AiApiError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    try:
        if args.command == "commit":
            result = validate_and_refine_commit(
                raw_output,
                changed_files=git_changes.changed_files,
                include_body=include_body,
            )
            for warn in result.warnings:
                print(f"[WARN] {warn}")
            print(f"[DONE] 커밋 메시지 생성 완료 (AI API 호출 횟수: {client.call_count}회)\n")
            print("--- Commit Message ---")
            print(result.formatted())
            print("----------------------")
        else:
            result = validate_and_refine_pr(
                raw_output,
                changed_files=git_changes.changed_files,
            )
            for warn in result.warnings:
                print(f"[WARN] {warn}")
            print(f"[DONE] PR 초안 생성 완료 (AI API 호출 횟수: {client.call_count}회)\n")
            print("--- PR Title ---")
            print(result.title)
            print("\n--- PR Body ---")
            print(result.body)
            print("----------------------")
    except ValueError as exc:
        print(f"[ERROR] 출력 형식 검증 실패: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(run())
