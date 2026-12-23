"""로컬 Git 저장소에서 변경 파일 목록과 diff 텍스트를 수집하는 모듈.

외부 라이브러리 없이 git status, git diff 명령의 표준 출력을 파이프라인 입력 데이터로 변환한다.
"""

from dataclasses import dataclass
from pathlib import Path
import subprocess


class GitCollectionError(RuntimeError):
    """Git 저장소가 아니거나 명령 실행에 실패했을 때 발생하는 예외."""


@dataclass
class GitChanges:
    """수집된 Git 상태, 변경 파일 목록, diff 본문을 담는 데이터 구조."""

    repo_root: str
    status_text: str
    changed_files: list[str]
    diff_text: str

    @property
    def has_changes(self) -> bool:
        """변경된 파일이나 diff 내용이 하나라도 있는지 여부를 반환한다."""
        return bool(self.changed_files or self.diff_text.strip())

    @property
    def diff_line_count(self) -> int:
        """수집된 diff 텍스트의 전체 줄 수를 반환한다."""
        return len(self.diff_text.splitlines()) if self.diff_text.strip() else 0


def _run_git(args: list[str], cwd: Path) -> str:
    """지정된 디렉토리에서 git 서브커맨드를 실행하고 표준 출력을 반환한다."""
    try:
        # shell=False로 인자를 리스트 전달해 명령어 인젝션 위험을 차단한다.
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


def ensure_git_project_root(cwd: Path | None = None) -> Path:
    """현재 디렉토리가 Git 저장소의 프로젝트 루트인지 검증하고 루트 경로를 반환한다."""
    current = (cwd or Path.cwd()).resolve()

    # 미션 요구사항에 따라 Git이 초기화된 프로젝트 루트에서의 실행을 보장한다.
    if not (current / ".git").exists():
        raise GitCollectionError(
            "Git이 초기화된 프로젝트 루트 디렉토리에서 실행해 주세요. (.git 폴더 없음)"
        )

    return current


def parse_changed_files(status_text: str) -> list[str]:
    """git status --short 출력에서 변경된 파일 경로 목록을 추출한다."""
    files: list[str] = []
    for line in status_text.splitlines():
        if not line.strip():
            continue
        # --short 형식은 앞 3글자가 상태 코드("XY ")이므로 이후 문자열이 파일 경로다.
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", maxsplit=1)[1].strip()
        if entry:
            files.append(entry)
    return files


def collect_git_changes(cwd: Path | None = None) -> GitChanges:
    """프로젝트 루트에서 git status와 git diff 결과를 수집해 GitChanges로 반환한다."""
    repo_root = ensure_git_project_root(cwd)

    # 첫 줄 앞의 상태 코드 공백(" M file.py")이 잘리지 않도록 rstrip()만 사용한다.
    status_text = _run_git(["status", "--short"], repo_root).rstrip()
    changed_files = parse_changed_files(status_text)

    # 작업 트리(unstaged)와 스테이징 영역(staged) 변경분을 모두 포함해 누락을 방지한다.
    unstaged_diff = _run_git(["diff"], repo_root).strip()
    staged_diff = _run_git(["diff", "--cached"], repo_root).strip()

    diff_parts = [part for part in (staged_diff, unstaged_diff) if part]
    diff_text = "\n\n".join(diff_parts)

    return GitChanges(
        repo_root=str(repo_root),
        status_text=status_text,
        changed_files=changed_files,
        diff_text=diff_text,
    )
