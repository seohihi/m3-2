"""AI REST API 요청 전송, 응답 파싱, 예외 처리를 담당하는 클라이언트 모듈.

Python 표준 라이브러리(urllib)로 OpenAI 호환 Chat Completions REST API를 직접 호출한다.
"""

from dataclasses import dataclass
import json
import urllib.error
import urllib.request

from config import ApiConfig


class AiApiError(RuntimeError):
    """AI API 인증 실패, 네트워크 오류, 응답 형식 오류 등을 통합 전달하는 예외."""


@dataclass
class AiResponse:
    """AI API 호출 결과 텍스트와 메타데이터(모델, 토큰 사용량)를 담는 구조."""

    content: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class AiRestClient:
    """REST API 호출과 누적 호출 횟수 추적을 담당하는 클라이언트."""

    def __init__(self, config: ApiConfig) -> None:
        self.config = config
        # 비용 제어를 위해 실행당 실제 API 호출 횟수를 기록한다.
        self.call_count = 0

    def generate(self, messages: list[dict[str, str]]) -> AiResponse:
        """프롬프트 메시지를 REST API로 전송하고 생성된 텍스트 응답을 반환한다."""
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

        return self._parse_response(raw_body)

    def _format_http_error(self, exc: urllib.error.HTTPError) -> str:
        """HTTP 상태 코드별로 사용자가 원인을 바로 파악할 수 있는 안내 메시지를 만든다."""
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = body.get("error", {}).get("message", "")
        except Exception:
            detail = ""

        # 자주 발생하는 401/403/404/429 오류를 원인과 해결 힌트로 구분해 안내한다.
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

    def _parse_response(self, raw_body: str) -> AiResponse:
        """REST API JSON 응답에서 생성 텍스트와 토큰 사용량을 안전하게 추출한다."""
        try:
            data = json.loads(raw_body)
            content = data["choices"][0]["message"]["content"].strip()
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AiApiError(f"AI API 응답 형식을 해석할 수 없습니다: {exc}") from exc

        if not content:
            raise AiApiError("AI API가 빈 응답을 반환했습니다.")

        usage = data.get("usage") or {}
        return AiResponse(
            content=content,
            model=data.get("model", self.config.model),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )
