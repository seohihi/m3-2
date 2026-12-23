"""외부 AI API 전송 전 민감정보 마스킹과 diff 크기 제한을 수행하는 안전 모드 모듈.

API 키·개인정보 유출을 막고, 과도한 토큰 소비를 방지하기 위해 파일 수와 줄 수를 제한한다.
"""

from dataclasses import dataclass
import re

from config import DEFAULT_MAX_FILES, DEFAULT_MAX_LINES

# 자주 유출되는 시크릿·개인정보 패턴 목록 (순서대로 마스킹 적용)
SENSITIVE_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "PRIVATE_KEY",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
        ),
        "[MASKED_PRIVATE_KEY]",
    ),
    (
        "OPENAI_KEY",
        re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
        "[MASKED_API_KEY]",
    ),
    (
        "GITHUB_TOKEN",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
        "[MASKED_GITHUB_TOKEN]",
    ),
    (
        "AWS_ACCESS_KEY",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "[MASKED_AWS_KEY]",
    ),
    (
        "GOOGLE_API_KEY",
        re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
        "[MASKED_API_KEY]",
    ),
    (
        "BEARER_TOKEN",
        re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]{16,}"),
        r"\1[MASKED_TOKEN]",
    ),
    (
        "SECRET_ASSIGNMENT",
        # key=value 또는 "password": "..." 형태의 시크릿 값만 가리고 키 이름은 유지한다.
        re.compile(
            r'(?i)(\b(?:api[_-]?key|secret|token|password|passwd|access[_-]?key)\b\s*[:=]\s*["\']?)([^"\'\s,;]{6,})(["\']?)'
        ),
        r"\1[MASKED_SECRET]\3",
    ),
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[MASKED_EMAIL]",
    ),
    (
        "PHONE",
        re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b"),
        "[MASKED_PHONE]",
    ),
]


@dataclass
class SanitizeResult:
    """안전 모드 적용 결과와 마스킹·절단 통계 정보를 담는 데이터 구조."""

    sanitized_diff: str
    masked_count: int
    total_files: int
    included_files: int
    original_lines: int
    included_lines: int
    truncated: bool


def mask_sensitive_data(text: str) -> tuple[str, int]:
    """정규표현식 기반으로 민감정보 패턴을 마스킹하고 치환된 건수를 함께 반환한다."""
    masked_text = text
    total_masked = 0

    for _, pattern, replacement in SENSITIVE_PATTERNS:
        masked_text, count = pattern.subn(replacement, masked_text)
        total_masked += count

    return masked_text, total_masked


def limit_diff_size(
    diff_text: str,
    max_files: int = DEFAULT_MAX_FILES,
    max_lines: int = DEFAULT_MAX_LINES,
) -> tuple[str, int, int, int, int, bool]:
    """diff 텍스트를 최대 파일 수와 최대 줄 수 이내로 자르고 요약 통계를 반환한다."""
    if not diff_text.strip():
        return "", 0, 0, 0, 0, False

    original_lines = len(diff_text.splitlines())

    # git diff는 파일마다 "diff --git "으로 시작하므로 파일 단위 블록으로 나눈다.
    file_blocks = re.split(r"(?=^diff --git )", diff_text, flags=re.MULTILINE)
    file_blocks = [block for block in file_blocks if block.strip()]
    total_files = len(file_blocks)

    truncated = False
    if total_files > max_files:
        file_blocks = file_blocks[:max_files]
        truncated = True
    included_files = len(file_blocks)

    limited_text = "\n".join(block.rstrip("\n") for block in file_blocks)
    lines = limited_text.splitlines()

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True

    included_lines = len(lines)
    if truncated:
        lines.append(
            f"\n... [safe-mode] 보안 및 비용 절감을 위해 diff를 "
            f"{included_files}/{total_files}개 파일, {included_lines}/{original_lines}줄로 제한함 ..."
        )

    return (
        "\n".join(lines),
        total_files,
        included_files,
        original_lines,
        included_lines,
        truncated,
    )


def apply_safe_mode(
    diff_text: str,
    max_files: int = DEFAULT_MAX_FILES,
    max_lines: int = DEFAULT_MAX_LINES,
) -> SanitizeResult:
    """민감정보 마스킹 후 diff 크기 제한을 순차 적용해 안전한 입력을 만든다."""
    # 먼저 마스킹을 수행해야 잘려나가지 않은 본문 전체에서 시크릿이 일관되게 제거된다.
    masked_text, masked_count = mask_sensitive_data(diff_text)
    (
        limited_text,
        total_files,
        included_files,
        original_lines,
        included_lines,
        truncated,
    ) = limit_diff_size(masked_text, max_files=max_files, max_lines=max_lines)

    return SanitizeResult(
        sanitized_diff=limited_text,
        masked_count=masked_count,
        total_files=total_files,
        included_files=included_files,
        original_lines=original_lines,
        included_lines=included_lines,
        truncated=truncated,
    )
