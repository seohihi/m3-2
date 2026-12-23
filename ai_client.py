"""환경변수 로드와 AI REST API 호출·응답 파싱·예외 처리를 담당하는 모듈.

표준 라이브러리(urllib)로 OpenAI 호환 Chat Completions REST API를 호출하고 호출 횟수를 기록한다.
"""

from dataclasses import dataclass
import json
import os
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 600
DEFAULT_TIMEOUT = 30


class AiApiError(RuntimeError):
    """AI API 인증 실패, 네트워크 오류, 응답 해석 실패를 전달하는 예외."""


@dataclass
class ApiConfig:
    """AI REST API 호출에 필요한 인증 정보와 생성 파라미터."""

    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout: int = DEFAULT_TIMEOUT


def load_api_key() -> str:
    """환경변수 AI_API_KEY를 읽어 반환하며, 미설정 시 안내 메시지와 함께 예외를 발생시킨다."""
    # API 키가 코드나 Git 히스토리에 노출되지 않도록 환경변수로만 주입받는다.
    api_key = os.getenv("AI_API_KEY", "").strip()
    if not api_key:
        raise ValueError(
            "AI_API_KEY 환경변수가 설정되지 않았습니다.\n"
            '## 예) export AI_API_KEY="YOUR_KEY"'
        )
    return api_key


def load_base_url() -> str:
    """환경변수 AI_API_BASE_URL이 있으면 사용하고, 없으면 기본 엔드포인트를 반환한다."""
    # OpenAI 외 Gemini(OpenAI 호환), Groq 등 호환 REST API로 쉽게 전환하기 위함.
    return os.getenv("AI_API_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL


class AiRestClient:
    """REST API 요청 전송과 누적 호출 횟수 추적을 담당하는 클라이언트."""

    def __init__(self, config: ApiConfig) -> None:
        self.config = config
        # 1회 실행당 API 호출 횟수(1회 권장)를 로그로 투명하게 확인하기 위해 기록한다.
        self.call_count = 0

    def generate(self, messages: list[dict[str, str]]) -> str:
        """프롬프트 메시지를 REST API로 전송하고 생성된 응답 텍스트를 반환한다."""
        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key}",
        }
        request = urllib.request.Request(
            url=self.config.base_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        self.call_count += 1
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout) as resp:
                raw_body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise AiApiError(self._format_http_error(exc)) from exc
        except urllib.error.URLError as exc:
            raise AiApiError(
                f"네트워크 오류로 AI API에 연결할 수 없습니다: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise AiApiError(
                f"AI API 응답 시간이 초과되었습니다({self.config.timeout}초)."
            ) from exc

        return self._parse_content(raw_body)

    def _format_http_error(self, exc: urllib.error.HTTPError) -> str:
        """HTTP 상태 코드별 오류 원인과 해결 힌트를 포함한 메시지를 생성한다."""
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = body.get("error", {}).get("message", "")
        except Exception:
            detail = ""

        # 자주 발생하는 401/403/404/429 오류를 원인이 바로 보이도록 분류해 안내한다.
        status_hints = {
            401: "인증 실패 — AI_API_KEY가 올바른지 확인하세요.",
            403: "권한 거부 — 해당 모델 또는 엔드포인트 접근 권한을 확인하세요.",
            404: "엔드포인트 또는 모델명 오류 — --model 또는 AI_API_BASE_URL을 확인하세요.",
            429: "요청 한도 초과(Rate Limit/Quota) — 잠시 후 다시 시도하거나 요금제를 확인하세요.",
        }
        hint = status_hints.get(exc.code, f"서버 오류(HTTP {exc.code})")
        return f"API 호출 실패 (HTTP {exc.code}): {hint}" + (
            f" 상세: {detail}" if detail else ""
        )

    def _parse_content(self, raw_body: str) -> str:
        """JSON 응답 본문에서 생성된 텍스트(content)를 안전하게 추출한다."""
        try:
            data = json.loads(raw_body)
            content = data["choices"][0]["message"]["content"].strip()
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AiApiError(f"AI API 응답 형식을 해석할 수 없습니다: {exc}") from exc

        if not content:
            raise AiApiError("AI API가 빈 응답을 반환했습니다.")
        return content
