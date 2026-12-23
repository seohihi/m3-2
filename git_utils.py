"""Git 변경 사항 수집과 -safe-mode 민감정보 정제를 담당하는 모듈.

git status/diff 결과를 수집하고, 안전 모드 시 시크릿 마스킹과 diff 크기(파일/줄) 제한을 적용한다.
"""

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

DEFAULT_MAX_FILES = 10
DEFAULT_MAX_LINES = 200

# 외부 AI API로 유출될 수 있는 시크릿·개인정보 정규식 패턴
SENSITIVE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
        ),
        "[MASKED_PRIVATE_KEY]",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[MASKED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[MASKED_GITHUB_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[MASKED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[MASKED_API_KEY]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]{16,}"), r"\1[MASKED_TOKEN]"),
    (
        # 키 이름은 유지하고 할당된 시크릿 값만 가려 코드 맥락을 보존한다.
        re.compile(
            r'(?i)(\b(?:api[_-]?key|secret|token|password|passwd|access[_-]?key)\b\s*[:=]\s*["\']?)([^"\'\s,;]{6,})(["\']?)'
        ),
        r"\1[MASKED_SECRET]\3",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[MASKED_EMAIL]"),
    (re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b"), "[MASKED_PHONE]"),
]


class GitCollectionError(RuntimeError):
    """Git 저장소 루트가 아니거나 git 명령 실행에 실패했을 때 발생하는 예외."""


@dataclass
class GitChanges:
    """수집된 git status, 변경 파일 목록, diff 본문을 담는 구조."""

    status_text: str
    changed_files: list[str]
    diff_text: str

    @property
    def has_changes(self) -> bool:
        """변경된 파일이나 diff 텍스트가 하나라도 있는지 확인한다."""
        return bool(self.changed_files or self.diff_text.strip())

    @property
    def diff_line_count(self) -> int:
        """수집된 diff의 전체 줄 수를 반환한다."""
        return len(self.diff_text.splitlines()) if self.diff_text.strip() else 0


@dataclass
class SanitizeResult:
    """safe-mode 적용 결과와 마스킹·전송 제한 통계를 담는 구조."""

    sanitized_diff: str
    masked_count: int
    total_files: int
    included_files: int
    original_lines: int
    included_lines: int


def _run_git(args: list[str], cwd: Path) -> str:
    """프로젝트 루트에서 git 명령을 실행하고 표준 출력을 반환한다."""
    try:
        # shell=False로 인자를 분리 전달해 셸 인젝션 위험을 차단한다.
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitCollectionError(
            "git 명령을 찾을 수 없습니다. Git이 설치되어 있는지 확인해 주세요."
        ) from exc

    if result.returncode != 0:
        err_msg = result.stderr.strip() or "알 수 없는 Git 오류"
        raise GitCollectionError(f"git {' '.join(args)} 실행 실패: {err_msg}")

    return result.stdout


def parse_changed_files(status_text: str) -> list[str]:
    """git status --short 출력에서 변경된 파일 경로 목록만 추출한다."""
    files: list[str] = []
    for line in status_text.splitlines():
        if not line.strip():
            continue
        # --short 형식은 앞 3글자가 상태 코드("XY ")이므로 이후가 파일 경로다.
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", maxsplit=1)[1].strip()
        if entry:
            files.append(entry)
    return files


def collect_git_changes(cwd: Path | None = None) -> GitChanges:
    """Git 프로젝트 루트 여부를 검증한 뒤 git status와 git diff를 수집한다."""
    repo_root = (cwd or Path.cwd()).resolve()

    # 미션 요구사항에 따라 Git이 초기화된 프로젝트 루트 실행을 보장한다.
    if not (repo_root / ".git").exists():
        raise GitCollectionError(
            "Git이 초기화된 프로젝트 루트 디렉토리에서 실행해 주세요. (.git 폴더 없음)"
        )

    # 첫 줄 앞 상태 공백(" M file.py")이 잘리지 않도록 rstrip()만 사용한다.
    status_text = _run_git(["status", "--short"], repo_root).rstrip()
    changed_files = parse_changed_files(status_text)

    # 스테이징(staged)과 미스테이징(unstaged) 변경 사항을 모두 수집해 누락을 막는다.
    staged_diff = _run_git(["diff", "--cached"], repo_root).strip()
    unstaged_diff = _run_git(["diff"], repo_root).strip()
    diff_text = "\n\n".join(part for part in (staged_diff, unstaged_diff) if part)

    return GitChanges(
        status_text=status_text,
        changed_files=changed_files,
        diff_text=diff_text,
    )


def apply_safe_mode(
    diff_text: str,
    max_files: int = DEFAULT_MAX_FILES,
    max_lines: int = DEFAULT_MAX_LINES,
) -> SanitizeResult:
    """민감정보를 마스킹한 뒤 diff를 최대 파일 수·최대 줄 수 이내로 제한한다."""
    # 절단 전에 전체 diff를 마스킹해야 남아 있는 구간에서 시크릿이 확실히 제거된다.
    masked_text = diff_text
    masked_count = 0
    for pattern, replacement in SENSITIVE_PATTERNS:
        masked_text, count = pattern.subn(replacement, masked_text)
        masked_count += count

    if not masked_text.strip():
        return SanitizeResult("", masked_count, 0, 0, 0, 0)

    original_lines = len(masked_text.splitlines())
    file_blocks = [
        block
        for block in re.split(r"(?=^diff --git )", masked_text, flags=re.MULTILINE)
        if block.strip()
    ]
    total_files = len(file_blocks)

    truncated = total_files > max_files
    file_blocks = file_blocks[:max_files]
    included_files = len(file_blocks)

    lines = "\n".join(block.rstrip("\n") for block in file_blocks).splitlines()
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True
    included_lines = len(lines)

    if truncated:
        lines.append(
            f"\n... [safe-mode] 보안 및 비용 절감을 위해 diff를 "
            f"{included_files}/{total_files}개 파일, {included_lines}/{original_lines}줄로 제한함 ..."
        )

    return SanitizeResult(
        sanitized_diff="\n".join(lines),
        masked_count=masked_count,
        total_files=total_files,
        included_files=included_files,
        original_lines=original_lines,
        included_lines=included_lines,
    )
