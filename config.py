"""환경변수 로드와 팀 컨벤션 설정(.ai-gitgen.json)을 관리하는 모듈.

API 키와 기본 모델 파라미터를 중앙에서 관리하고, 선택적으로 팀 컨벤션 파일을 읽어 프롬프트에 반영한다.
"""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path

# 기본 API 설정값 (OpenAI 호환 REST API 기준)
DEFAULT_BASE_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 600
DEFAULT_TIMEOUT = 30

# safe-mode 기본 전송 제한 정책
DEFAULT_MAX_FILES = 10
DEFAULT_MAX_LINES = 200

DEFAULT_CONVENTION_FILE = ".ai-gitgen.json"


@dataclass
class ConventionConfig:
    """커밋/PR 생성 시 프롬프트에 주입할 팀 컨벤션 규칙."""

    language: str = "Korean"
    commit_prefixes: list[str] = field(
        default_factory=lambda: ["feat", "fix", "docs", "refactor", "test", "chore"]
    )
    use_scope: bool = False
    commit_body_required: bool = True
    pr_tone: str = "명확하고 간결한 실무 톤"
    pr_checklist: list[str] = field(default_factory=list)


@dataclass
class ApiConfig:
    """AI REST API 호출에 필요한 인증 및 생성 파라미터 묶음."""

    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout: int = DEFAULT_TIMEOUT


def load_api_key() -> str:
    """환경변수에서 AI API 키를 읽어 반환한다. 미설정 시 ValueError를 발생시킨다."""
    # 키가 코드나 Git 히스토리에 노출되지 않도록 환경변수로만 주입받는다.
    api_key = os.getenv("AI_API_KEY", "").strip()
    if not api_key:
        raise ValueError(
            "AI_API_KEY 환경변수가 설정되지 않았습니다.\n"
            '## 예) export AI_API_KEY="YOUR_KEY"'
        )
    return api_key


def load_base_url() -> str:
    """환경변수 AI_API_BASE_URL이 있으면 사용하고, 없으면 기본 엔드포인트를 반환한다."""
    # OpenAI 외 Gemini(OpenAI 호환), Groq 등 다른 호환 엔드포인트로 쉽게 교체하기 위함.
    return os.getenv("AI_API_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL


def load_convention(config_path: str | None = None) -> ConventionConfig:
    """컨벤션 설정 JSON 파일을 읽어 ConventionConfig로 반환한다. 파일이 없으면 기본값을 쓴다."""
    target = Path(config_path) if config_path else Path.cwd() / DEFAULT_CONVENTION_FILE

    # 명시적으로 경로를 지정했는데 파일이 없으면 오타를 바로 알 수 있도록 예외를 던진다.
    if config_path and not target.exists():
        raise FileNotFoundError(f"컨벤션 설정 파일을 찾을 수 없습니다: {target}")

    if not target.exists():
        return ConventionConfig()

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"컨벤션 파일 JSON 형식이 올바르지 않습니다: {exc}") from exc

    default = ConventionConfig()
    return ConventionConfig(
        language=raw.get("language", default.language),
        commit_prefixes=raw.get("commit_prefixes", default.commit_prefixes),
        use_scope=bool(raw.get("use_scope", default.use_scope)),
        commit_body_required=bool(
            raw.get("commit_body_required", default.commit_body_required)
        ),
        pr_tone=raw.get("pr_tone", default.pr_tone),
        pr_checklist=raw.get("pr_checklist", default.pr_checklist),
    )
