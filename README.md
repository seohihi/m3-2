# AI Git Helper — 커밋 메시지 & PR 초안 자동 생성 CLI

로컬 Git 저장소의 `git status`와 `git diff` 결과를 수집해 AI REST API로 전달하고, 실무 규칙(길이·템플릿)에 맞게 검증·다듬은 **커밋 메시지**와 **Pull Request 제목/본문 초안**을 터미널에 출력하는 Python CLI 도구입니다.

> 원격 저장소 자동 반영(`git push`, GitHub PR 자동 생성)은 수행하지 않으며, 사용자가 출력된 초안을 검토한 뒤 직접 적용하는 안전한 워크플로를 따릅니다.

---

## 1. 폴더 구조와 파일별 역할

```text
ai-git-helper/
├── main.py              # CLI 진입점: 명령어(commit/pr)·옵션 파싱 및 전체 실행 파이프라인 제어
├── config.py            # 환경변수(AI_API_KEY, AI_API_BASE_URL), 기본 파라미터, 컨벤션(.ai-gitgen.json) 로드
├── git_collector.py     # 프로젝트 루트 검증 및 git status / git diff(staged + unstaged) 수집
├── sanitizer.py         # --safe-mode 민감정보(API Key, 이메일 등) 마스킹 및 diff 전송량(파일/줄) 제한
├── prompt_builder.py    # 커밋/PR 양식과 팀 컨벤션, 변경 맥락을 조합해 System/User 프롬프트 구성
├── ai_client.py         # 표준 라이브러리(urllib) 기반 OpenAI 호환 REST API 호출, 응답 파싱, 예외 처리
├── validator.py         # 커밋 제목(50자 권장/72자 최대), PR 제목(80자), PR 필수 섹션 검증 및 후처리
├── .ai-gitgen.json      # 팀 커밋/PR 컨벤션 커스터마이징 예시 설정 파일
├── .gitignore           # .env, __pycache__ 등 Git 추적 제외 목록
├── tests/
│   └── test_helper.py   # 수집·마스킹·검증·REST 예외·CLI 인자 단위 테스트
└── README.md            # 프로젝트 구조, 설치/실행 방법, 출력 예시, 보안·비용 가이드
```

### 전체 실행 흐름

```text
[프로젝트 루트에서 CLI 실행]
   ↓
1. 설정/환경변수 검증 (config.py)
   ↓
2. git status / git diff 수집 (git_collector.py) ── 변경 없음 → 안내 후 종료
   ↓
3. (선택) --safe-mode 마스킹 & 크기 제한 (sanitizer.py)
   ↓
4. 커밋/PR 프롬프트 구성 (prompt_builder.py)
   ↓
5. AI REST API 1회 호출 및 예외 처리 (ai_client.py)
   ↓
6. 길이·템플릿 규칙 검증 및 후처리 (validator.py)
   ↓
[터미널에 구분선과 함께 초안 출력]
```

---

## 2. 설치 및 사전 요구사항

- **Python 3.10 이상**
- **Git** 설치 및 초기화된 Git 저장소(`.git` 디렉토리가 있는 프로젝트 루트)
- **외부 패키지 설치 불필요**: Python 표준 라이브러리(`urllib`, `subprocess`, `argparse`, `json`, `re`)만 사용하므로 별도 `pip install` 없이 바로 실행할 수 있습니다.

```bash
# Python 버전 확인
python3 --version
```

---

## 3. 환경변수(API Key) 설정 방법

API Key는 코드에 절대 하드코딩하지 않고 환경변수로만 주입합니다.

### macOS / Linux (bash, zsh)

```bash
export AI_API_KEY="YOUR_API_KEY"
```

### Windows (PowerShell)

```powershell
$env:AI_API_KEY="YOUR_API_KEY"
```

### 다른 OpenAI 호환 API 사용하기 (선택)

기본 엔드포인트는 OpenAI Chat Completions(`https://api.openai.com/v1/chat/completions`)입니다. Google Gemini(OpenAI 호환 엔드포인트)나 Groq 등 다른 호환 서비스를 사용하려면 `AI_API_BASE_URL`과 `--model`만 변경하면 됩니다.

```bash
# 예: Gemini OpenAI 호환 엔드포인트 사용 시
export AI_API_KEY="YOUR_GEMINI_API_KEY"
export AI_API_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
python3 main.py commit --model gemini-2.5-flash
```

---

## 4. 실행 방법 및 주요 옵션

반드시 **Git이 초기화된 프로젝트 루트 디렉토리**에서 실행하세요.

### 기본 명령어

```bash
# 1) 커밋 메시지 초안 생성
python3 main.py commit

# 2) Pull Request 제목/본문 초안 생성
python3 main.py pr
```

### 주요 CLI 옵션

미션 예시의 단일 대시(`-model`)와 표준 POSIX(`--model`) 표기를 모두 지원합니다.

| 옵션 | 기본값 | 설명 |
| --- | --- | --- |
| `--model` / `-model` | `gpt-4o-mini` | 호출할 AI 모델명 |
| `--temperature` / `-temperature` | `0.2` | 출력 다양성 제어 (`0.0`~`2.0`, 낮을수록 일관적이고 사실 기반) |
| `--max-tokens` / `-max-tokens` | `600` | AI 응답의 최대 토큰 수 제한 |
| `--safe-mode` / `-safe-mode` | 꺼짐 | 민감정보 마스킹 + diff 파일/줄 수 제한 활성화 |
| `--max-files` | `10` | `safe-mode` 시 전송할 최대 파일 수 |
| `--max-lines` | `200` | `safe-mode` 시 전송할 최대 diff 줄 수 |
| `--convention` | `.ai-gitgen.json` | 커스텀 컨벤션 JSON 파일 경로 지정 |
| `--context` | `""` | 변경 배경·이슈 번호 등 추가 맥락 전달 |
| `--no-body` (`commit` 전용) | 꺼짐 | 커밋 본문 없이 제목 1줄만 생성 |

### 옵션 조합 실행 예시

```bash
# 파라미터 조정 + 안전 모드 활성화
python3 main.py commit --model gpt-4o-mini --temperature 0.1 --max-tokens 400 --safe-mode

# safe-mode 제한 정책 커스터마이징 + 변경 맥락 전달
python3 main.py pr --safe-mode --max-files 5 --max-lines 150 --context "결제 타임아웃 예외 처리 개선"

# 커밋 제목 1줄만 빠르게 생성
python3 main.py commit --no-body
```

---

## 5. 터미널 출력 예시

### 커밋 메시지 생성 예시

```text
$ python3 main.py commit --safe-mode
[INFO] Git status 수집 완료: 3개 파일 변경 감지
[INFO] Git diff 수집 완료: 128줄
[INFO] safe-mode 적용: 민감정보 0건 마스킹, 3/3개 파일, 128/128줄 전송
[INFO] AI API 요청 중... (model=gpt-4o-mini, temperature=0.2, max_tokens=600)
[DONE] 커밋 메시지 생성 완료 (AI API 호출 횟수: 1회)

--- Commit Message ---
feat: Git 변경 사항 기반 커밋 메시지 자동 생성 기능 추가

- git_collector.py, prompt_builder.py, validator.py 모듈 구현
- git status/diff 결과를 수집해 AI 프롬프트 컨텍스트로 전달하도록 구성
- 커밋 제목 길이 제한(50자 권장/72자 최대) 및 본문 검증 후처리 적용
----------------------
```

### PR 제목/본문 생성 예시

```text
$ python3 main.py pr
[INFO] Git status 수집 완료: 3개 파일 변경 감지
[INFO] Git diff 수집 완료: 128줄
[INFO] AI API 요청 중... (model=gpt-4o-mini, temperature=0.2, max_tokens=600)
[DONE] PR 초안 생성 완료 (AI API 호출 횟수: 1회)

--- PR Title ---
feat: Git diff 기반 커밋 및 PR 초안 자동 생성 CLI 구현

--- PR Body ---
## Why
- 커밋 메시지와 PR 설명 작성 시 일관된 형식을 유지하고 작성 시간을 줄이기 위해 자동화 도구를 추가했습니다.

## What
- git_collector.py: 프로젝트 루트 검증 및 git status/diff 수집 로직 구현
- ai_client.py: OpenAI 호환 REST API 요청, 응답 파싱, 상태 코드별 예외 처리 구현
- validator.py: PR 제목 80자 제한 및 Why/What/How to Test 필수 섹션 후처리 적용

## How to Test
- 환경변수 설정: export AI_API_KEY="YOUR_KEY"
- 커밋 초안 생성: python3 main.py commit --safe-mode
- PR 초안 생성: python3 main.py pr --safe-mode
- 단위 테스트 실행: python3 -m unittest discover -s tests -v
----------------------
```

### 예외 및 종료 상황 예시

```text
# 1) API Key 미설정 시
$ python3 main.py commit
[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.
## 예) export AI_API_KEY="YOUR_KEY"

# 2) 변경 사항이 없는 경우
$ python3 main.py commit
[INFO] 변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.
```

---

## 6. 보안 및 민감정보 대응 (`--safe-mode`)

`git diff`에는 실수로 포함된 API Key, 토큰, 비밀번호, 개인 이메일·전화번호가 섞여 외부 AI 서버로 전송될 위험이 있습니다. 이를 방지하기 위해 `--safe-mode`를 제공합니다.

### 안전 모드 정책

1. **정규표현식 기반 민감정보 마스킹** (`sanitizer.py`)
   - Private Key 블록(`-----BEGIN ... PRIVATE KEY-----`) → `[MASKED_PRIVATE_KEY]`
   - OpenAI / Google / AWS / GitHub 토큰(`sk-...`, `AIza...`, `AKIA...`, `ghp_...`) → `[MASKED_API_KEY]` 등
   - `Bearer` 인증 토큰 및 `api_key=...`, `password=...`, `secret=...` 할당 값 → `[MASKED_SECRET]`
   - 이메일 주소 및 한국 휴대전화 번호(`010-xxxx-xxxx`) → `[MASKED_EMAIL]`, `[MASKED_PHONE]`
2. **diff 전송량 제한 정책**
   - 기본값: **최대 10개 파일, 최대 200줄** (`--max-files`, `--max-lines`로 조정 가능)
   - 초과분은 잘라내고 제한 사실을 안내 주석으로 대체해 대규모 변경 시 불필요한 코드 유출과 토큰 폭증을 방지합니다.

### safe-mode OFF vs ON 비교

| 구분 | `safe-mode` OFF | `safe-mode` ON |
| --- | --- | --- |
| 민감정보(`sk-...`, 이메일 등) | 원문 그대로 AI API에 전송 | 정규표현식으로 `[MASKED_*]` 치환 후 전송 |
| 대규모 diff(예: 15개 파일, 800줄) | 전체 diff 전송 (토큰 비용 증가) | 최대 10개 파일, 200줄로 제한해 전송 |

---

## 7. 비용·요청 횟수 제한 및 파라미터 권장 사용법

- **1회 실행 = AI API 1회 호출**: `commit` / `pr` 명령은 각각 **1회 호출**만 수행하며, 완료 로그에 `(AI API 호출 횟수: 1회)`를 출력합니다. 출력 형식 보정은 AI를 재호출하지 않고 `validator.py`의 결정적 후처리로 해결해 추가 비용을 막습니다.
- **파라미터가 품질에 미치는 영향**:
  - `temperature` (권장 `0.1` ~ `0.3`): 값이 낮을수록 diff에 있는 사실만 정확히 요약하고 형식을 잘 지킵니다. 높이면(`0.8` 이상) 표현은 다양해지지만 없는 내용을 지어내거나 형식이 깨질 위험이 커집니다.
  - `max_tokens` (권장 `300` ~ `600`): 커밋 메시지에는 `300~400`, 상세한 PR 본문에는 `500~800`이 적당합니다. 너무 작으면 문장이 중간에 잘리고, 너무 크면 불필요하게 장황해져 비용이 늘어납니다.
- **검토 원칙**: 생성된 커밋/PR 문구는 초안이므로 반드시 사람이 사실 관계와 보안 사항을 확인한 뒤 적용하세요.

---

## 8. 팀 컨벤션 커스터마이징 (`.ai-gitgen.json`)

프로젝트 루트에 `.ai-gitgen.json` 파일이 있으면 자동으로 불러와 프롬프트 규칙에 반영합니다(`--convention <경로>`로 별도 지정 가능).

```json
{
  "language": "Korean",
  "commit_prefixes": ["feat", "fix", "docs", "refactor", "test", "chore"],
  "use_scope": true,
  "commit_body_required": true,
  "pr_tone": "명확하고 간결한 실무 톤",
  "pr_checklist": [
    "단위 테스트 통과 여부 확인",
    "민감정보 미포함 여부 확인"
  ]
}
```

- `use_scope: false` → `feat: 로그인 검증 로직 추가`
- `use_scope: true` → `feat(auth): 로그인 검증 로직 추가`

---

## 9. 테스트 실행

외부 API를 호출하지 않고 로컬에서 핵심 로직(Git 수집, 마스킹/제한, 검증 후처리, HTTP 401 예외 처리, CLI 옵션 파싱)을 검증할 수 있습니다.

```bash
python3 -m unittest discover -s tests -v
```
