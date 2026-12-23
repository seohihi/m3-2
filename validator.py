"""AI가 생성한 커밋 메시지와 PR 초안이 실무 길이·템플릿 규칙을 지키도록 검증·후처리하는 모듈.

AI 재호출 대신 결정적 후처리를 적용해 추가 API 비용 없이 출력 형식 준수를 보장한다.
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


def _strip_code_fence(text: str) -> str:
    """AI 응답이 마크다운 코드블록(```)으로 감싸져 있을 때 껍질을 제거한다."""
    cleaned = text.strip()
    if cleaned.startswith("```") and cleaned.endswith("```"):
        lines = cleaned.splitlines()
        return "\n".join(lines[1:-1]).strip()
    return cleaned


def _truncate_line(text: str, max_len: int) -> tuple[str, bool]:
    """한 줄 문자열이 최대 길이를 넘으면 말줄임(...)을 포함해 max_len 이내로 자른다."""
    single_line = " ".join(text.strip().splitlines()).strip()
    if len(single_line) <= max_len:
        return single_line, False
    return single_line[: max_len - 3].rstrip() + "...", True


def validate_and_refine_commit(
    raw_text: str,
    changed_files: list[str],
    include_body: bool = True,
) -> ValidatedCommit:
    """커밋 메시지의 제목 길이와 본문 요약 최소 기준을 검증하고 필요 시 다듬는다."""
    warnings: list[str] = []
    cleaned = _strip_code_fence(raw_text)
    lines = [line.rstrip() for line in cleaned.splitlines()]

    non_empty_indices = [i for i, line in enumerate(lines) if line.strip()]
    if not non_empty_indices:
        raise ValueError("생성된 커밋 메시지가 비어 있습니다.")

    first_idx = non_empty_indices[0]
    raw_title = lines[first_idx].strip().lstrip("#").strip()

    # 최대 72자 규칙을 강제하고, 50자 초과 시에는 실무 권장 길이를 안내한다.
    title, was_truncated = _truncate_line(raw_title, COMMIT_TITLE_MAX_LEN)
    if was_truncated:
        warnings.append(
            f"커밋 제목이 {COMMIT_TITLE_MAX_LEN}자를 초과해 자동으로 다듬었습니다."
        )
    elif len(title) > COMMIT_TITLE_RECOMMENDED_LEN:
        warnings.append(
            f"커밋 제목이 권장 길이({COMMIT_TITLE_RECOMMENDED_LEN}자)를 초과했습니다({len(title)}자)."
        )

    if not include_body:
        return ValidatedCommit(title=title, body="", warnings=warnings)

    raw_body_lines = [line for line in lines[first_idx + 1 :] if line.strip()]
    body_lines = [
        line if line.lstrip().startswith(("-", "*")) else f"- {line.strip()}"
        for line in raw_body_lines
    ]

    # 본문에 불릿이나 변경 파일 언급이 전혀 없으면 최소 품질 기준을 채워 보완한다.
    if not body_lines:
        sample_files = ", ".join(changed_files[:3]) if changed_files else "프로젝트 파일"
        body_lines = [f"- 주요 변경 파일: {sample_files}"]
        warnings.append("커밋 본문이 누락되어 변경 파일 요약을 자동 보완했습니다.")

    return ValidatedCommit(title=title, body="\n".join(body_lines), warnings=warnings)


def _extract_pr_title_and_body(cleaned: str) -> tuple[str, str]:
    """PR 응답에서 TITLE 라인과 BODY 본문 영역을 분리한다."""
    title_match = re.search(r"(?im)^TITLE\s*:\s*(.+)$", cleaned)
    body_match = re.search(r"(?im)^BODY\s*:\s*\n?", cleaned)

    if title_match:
        title = title_match.group(1).strip()
        if body_match:
            body = cleaned[body_match.end() :].strip()
        else:
            body = cleaned[title_match.end() :].strip()
        return title, body

    # AI가 TITLE/BODY 태그를 생략했더라도 첫 줄을 제목, 나머지를 본문으로 복구한다.
    lines = [line for line in cleaned.splitlines() if line.strip()]
    if not lines:
        raise ValueError("생성된 PR 초안이 비어 있습니다.")
    first = lines[0].lstrip("#").strip()
    rest = "\n".join(cleaned.splitlines()[1:]).strip()
    return first, rest


def _parse_pr_sections(body: str) -> dict[str, list[str]]:
    """본문에서 Why / What / How to Test 섹션별 내용 줄을 파싱한다."""
    sections: dict[str, list[str]] = {name: [] for name in REQUIRED_PR_SECTIONS}
    current_section: str | None = None

    for line in body.splitlines():
        stripped = line.strip()
        header_match = re.match(r"^#{1,3}\s*(.+)$", stripped)
        if header_match:
            header_text = header_match.group(1).strip().lower()
            matched_key = None
            for section_name in REQUIRED_PR_SECTIONS:
                if section_name.lower() in header_text:
                    matched_key = section_name
                    break
            current_section = matched_key
            continue

        if current_section and stripped:
            sections[current_section].append(stripped)

    return sections


def validate_and_refine_pr(raw_text: str, changed_files: list[str]) -> ValidatedPR:
    """PR 제목 길이(80자)와 필수 섹션(Why/What/How to Test + 각 1개 이상 불릿)을 검증·보정한다."""
    warnings: list[str] = []
    cleaned = _strip_code_fence(raw_text)

    raw_title, raw_body = _extract_pr_title_and_body(cleaned)
    title, was_truncated = _truncate_line(raw_title, PR_TITLE_MAX_LEN)
    if was_truncated:
        warnings.append(
            f"PR 제목이 {PR_TITLE_MAX_LEN}자를 초과해 자동으로 다듬었습니다."
        )

    sections = _parse_pr_sections(raw_body)
    sample_files = ", ".join(changed_files[:3]) if changed_files else "관련 파일"
    fallback_bullets = {
        "Why": "- 코드 변경 목적과 배경을 검토 후 보완해 주세요.",
        "What": f"- 주요 변경 파일({sample_files})의 변경 사항을 반영했습니다.",
        "How to Test": "- 로컬 환경에서 변경된 기능 및 테스트를 실행해 정상 동작을 확인합니다.",
    }

    rebuilt_blocks: list[str] = []
    for section_name in REQUIRED_PR_SECTIONS:
        raw_items = sections[section_name]
        bullet_items = [
            item if item.startswith(("-", "*")) else f"- {item}"
            for item in raw_items
        ]
        # 필수 섹션이 비어 있으면 기본 불릿을 채워 템플릿 누락을 방지한다.
        if not bullet_items:
            bullet_items = [fallback_bullets[section_name]]
            warnings.append(
                f"PR 본문에 '{section_name}' 섹션 또는 불릿이 누락되어 기본 항목을 보완했습니다."
            )

        rebuilt_blocks.append(f"## {section_name}\n" + "\n".join(bullet_items))

    return ValidatedPR(
        title=title,
        body="\n\n".join(rebuilt_blocks),
        warnings=warnings,
    )
