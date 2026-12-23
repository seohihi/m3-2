"""커밋/PR 프롬프트 생성과 출력 형식(길이·템플릿) 검증·후처리를 담당하는 모듈.

AI에게 명확한 형식을 지시하고, 응답 후에는 재호출 없이 결정적 후처리로 실무 규칙 준수를 보장한다.
"""

from dataclasses import dataclass, field
import re

COMMIT_TITLE_RECOMMENDED_LEN = 50
COMMIT_TITLE_MAX_LEN = 72
PR_TITLE_MAX_LEN = 80
REQUIRED_PR_SECTIONS = ("Why", "What", "How to Test")


@dataclass
class ValidatedCommit:
    """검증 및 후처리가 완료된 커밋 메시지 결과."""

    title: str
    body: str
    warnings: list[str] = field(default_factory=list)

    def formatted(self) -> str:
        """터미널에 복사하기 좋은 최종 커밋 메시지 문자열을 반환한다."""
        return f"{self.title}\n\n{self.body}".strip() if self.body else self.title


@dataclass
class ValidatedPR:
    """검증 및 후처리가 완료된 PR 제목과 본문 결과."""

    title: str
    body: str
    warnings: list[str] = field(default_factory=list)


def _format_git_context(
    status_text: str,
    diff_text: str,
    changed_files: list[str],
    extra_context: str = "",
) -> str:
    """git status/diff와 추가 변경 맥락을 AI가 읽기 쉬운 입력 텍스트로 묶는다."""
    files_summary = ", ".join(changed_files[:10]) if changed_files else "(없음)"
    diff_section = (
        diff_text.strip()
        if diff_text.strip()
        else "(diff 텍스트 없음 — git status의 변경 파일 목록을 참고해 작성하세요)"
    )

    sections = [
        f"[변경 파일 목록 ({len(changed_files)}개)]\n{files_summary}",
        f"[git status --short]\n{status_text or '(없음)'}",
        f"[git diff]\n{diff_section}",
    ]
    if extra_context.strip():
        sections.append(f"[추가 변경 맥락]\n{extra_context.strip()}")
    return "\n\n".join(sections)


def build_commit_messages(
    status_text: str,
    diff_text: str,
    changed_files: list[str],
    include_body: bool = True,
    extra_context: str = "",
) -> list[dict[str, str]]:
    """커밋 메시지 생성용 System/User 프롬프트를 구성한다."""
    body_rule = (
        "2. 제목 다음 한 줄을 비우고, 본문에 변경된 주요 파일/모듈 1~3개 언급과 "
        "핵심 변경 사항 2~3개를 '- ' 불릿으로 요약하세요."
        if include_body
        else "2. 본문은 생략하고 커밋 제목 1줄만 작성하세요."
    )

    # AI가 마크다운 코드블록이나 서론 멘트를 붙이지 않도록 출력 형식을 엄격히 고정한다.
    system_prompt = f"""당신은 실무 개발팀의 Git 커밋 메시지 작성 전문가입니다.
주어진 git status와 git diff만을 근거로 한국어 커밋 메시지를 작성하세요.

[작성 규칙]
1. 첫 줄은 반드시 커밋 제목 1줄로 작성하며, prefix(feat/fix/docs/refactor/test/chore)를 붙이세요.
   - 제목 길이는 50자 이내를 권장하며 절대 72자를 넘기지 마세요.
{body_rule}
3. diff에 없는 내용은 추측해서 지어내지 마세요.
4. 코드블록(```), 인사말, 부가 설명 없이 최종 커밋 메시지만 출력하세요."""

    user_prompt = _format_git_context(status_text, diff_text, changed_files, extra_context)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def build_pr_messages(
    status_text: str,
    diff_text: str,
    changed_files: list[str],
    extra_context: str = "",
) -> list[dict[str, str]]:
    """PR 제목/본문 초안 생성용 System/User 프롬프트를 구성한다."""
    # 후처리 파서가 제목과 본문을 안정적으로 분리할 수 있도록 TITLE/BODY 태그를 지시한다.
    system_prompt = """당신은 실무 개발팀의 Pull Request 문서 작성 전문가입니다.
주어진 git status와 git diff만을 근거로 한국어 PR 제목과 본문 초안을 작성하세요.

[작성 규칙]
1. 반드시 아래 출력 형식을 그대로 따르세요:
TITLE: <PR 제목 1줄>
BODY:
## Why
- <변경 배경 및 목적 1~2개>

## What
- <핵심 변경 사항 및 주요 수정 파일 2~4개>

## How to Test
- <실행 명령어 및 검증 방법 2~3개>

2. PR 제목은 prefix(feat/fix/docs/refactor/test/chore)를 포함해 1줄로 작성하며 최대 80자를 넘기지 마세요.
3. Why, What, How to Test 3개 섹션 헤더와 각 섹션당 최소 1개 이상의 '- ' 불릿을 반드시 포함하세요.
4. 코드블록(```)으로 전체를 감싸거나 서론·결론 멘트를 붙이지 마세요."""

    user_prompt = _format_git_context(status_text, diff_text, changed_files, extra_context)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _strip_code_fence(text: str) -> str:
    """응답 전체가 마크다운 코드블록(```)으로 감싸져 있으면 껍질을 제거한다."""
    cleaned = text.strip()
    if cleaned.startswith("```") and cleaned.endswith("```"):
        return "\n".join(cleaned.splitlines()[1:-1]).strip()
    return cleaned


def _truncate_line(text: str, max_len: int) -> tuple[str, bool]:
    """한 줄 제목이 최대 길이를 넘으면 말줄임(...)을 포함해 max_len 이내로 다듬는다."""
    single_line = " ".join(text.strip().splitlines()).strip()
    if len(single_line) <= max_len:
        return single_line, False
    return single_line[: max_len - 3].rstrip() + "...", True


def validate_and_refine_commit(
    raw_text: str,
    changed_files: list[str],
    include_body: bool = True,
) -> ValidatedCommit:
    """커밋 제목 길이(50자 권장/최대 72자)와 본문 불릿 기준을 검증·후처리한다."""
    warnings: list[str] = []
    lines = [line.rstrip() for line in _strip_code_fence(raw_text).splitlines()]
    non_empty = [i for i, line in enumerate(lines) if line.strip()]
    if not non_empty:
        raise ValueError("생성된 커밋 메시지가 비어 있습니다.")

    first_idx = non_empty[0]
    raw_title = lines[first_idx].strip().lstrip("#").strip()

    # 72자 초과는 자동 절단하고, 50자 초과는 실무 권장 길이 경고로 알린다.
    title, was_truncated = _truncate_line(raw_title, COMMIT_TITLE_MAX_LEN)
    if was_truncated:
        warnings.append(f"커밋 제목이 {COMMIT_TITLE_MAX_LEN}자를 초과해 자동으로 다듬었습니다.")
    elif len(title) > COMMIT_TITLE_RECOMMENDED_LEN:
        warnings.append(
            f"커밋 제목이 권장 길이({COMMIT_TITLE_RECOMMENDED_LEN}자)를 초과했습니다({len(title)}자)."
        )

    if not include_body:
        return ValidatedCommit(title=title, body="", warnings=warnings)

    body_lines = [
        line if line.lstrip().startswith(("-", "*")) else f"- {line.strip()}"
        for line in lines[first_idx + 1 :]
        if line.strip()
    ]
    # 본문이 비어 있으면 최소 요약 품질 기준(변경 파일 언급 + 불릿)을 보완한다.
    if not body_lines:
        sample_files = ", ".join(changed_files[:3]) if changed_files else "프로젝트 파일"
        body_lines = [f"- 주요 변경 파일: {sample_files}"]
        warnings.append("커밋 본문이 누락되어 변경 파일 요약을 자동 보완했습니다.")

    return ValidatedCommit(title=title, body="\n".join(body_lines), warnings=warnings)


def _extract_pr_parts(cleaned: str) -> tuple[str, str]:
    """PR 응답에서 TITLE 라인과 BODY 영역을 분리한다."""
    title_match = re.search(r"(?im)^TITLE\s*:\s*(.+)$", cleaned)
    body_match = re.search(r"(?im)^BODY\s*:\s*\n?", cleaned)

    if title_match:
        title = title_match.group(1).strip()
        body = (
            cleaned[body_match.end() :].strip()
            if body_match
            else cleaned[title_match.end() :].strip()
        )
        return title, body

    # AI가 태그를 생략했더라도 첫 줄을 제목, 나머지를 본문으로 복구한다.
    lines = [line for line in cleaned.splitlines() if line.strip()]
    if not lines:
        raise ValueError("생성된 PR 초안이 비어 있습니다.")
    return lines[0].lstrip("#").strip(), "\n".join(cleaned.splitlines()[1:]).strip()


def validate_and_refine_pr(raw_text: str, changed_files: list[str]) -> ValidatedPR:
    """PR 제목 최대 80자와 필수 섹션(Why/What/How to Test + 각 1개 이상 불릿)을 검증·보정한다."""
    warnings: list[str] = []
    raw_title, raw_body = _extract_pr_parts(_strip_code_fence(raw_text))

    title, was_truncated = _truncate_line(raw_title, PR_TITLE_MAX_LEN)
    if was_truncated:
        warnings.append(f"PR 제목이 {PR_TITLE_MAX_LEN}자를 초과해 자동으로 다듬었습니다.")

    sections: dict[str, list[str]] = {name: [] for name in REQUIRED_PR_SECTIONS}
    current: str | None = None
    for line in raw_body.splitlines():
        stripped = line.strip()
        header = re.match(r"^#{1,3}\s*(.+)$", stripped)
        if header:
            header_lower = header.group(1).strip().lower()
            current = next(
                (name for name in REQUIRED_PR_SECTIONS if name.lower() in header_lower),
                None,
            )
            continue
        if current and stripped:
            sections[current].append(stripped)

    sample_files = ", ".join(changed_files[:3]) if changed_files else "관련 파일"
    fallbacks = {
        "Why": "- 변경 배경과 목적을 검토 후 보완해 주세요.",
        "What": f"- 주요 변경 파일({sample_files})의 수정 사항을 반영했습니다.",
        "How to Test": "- 로컬 환경에서 변경된 기능을 실행해 정상 동작을 확인합니다.",
    }

    rebuilt: list[str] = []
    for name in REQUIRED_PR_SECTIONS:
        bullets = [
            item if item.startswith(("-", "*")) else f"- {item}"
            for item in sections[name]
        ]
        # 필수 섹션이나 불릿이 누락된 경우 기본 항목으로 채워 템플릿 규칙을 유지한다.
        if not bullets:
            bullets = [fallbacks[name]]
            warnings.append(f"PR 본문에 '{name}' 섹션 또는 불릿이 누락되어 기본 항목을 보완했습니다.")
        rebuilt.append(f"## {name}\n" + "\n".join(bullets))

    return ValidatedPR(title=title, body="\n\n".join(rebuilt), warnings=warnings)
