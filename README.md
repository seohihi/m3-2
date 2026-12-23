# AI Git Helper — 커밋 메시지 & PR 초안 자동 생성 CLI

로컬 Git 저장소의 `git status`와 `git diff` 결과를 수집해 AI REST API로 전달하고, 실무 규칙(길이·템플릿)에 맞게 검증·다듬은 **커밋 메시지**와 **Pull Request 제목/본문 초안**을 터미널에 출력하는 Python CLI 도구입니다.

> 원격 저장소 자동 반영(`git push`, GitHub PR 자동 생성)은 수행하지 않으며, 사용자가 초안을 검토한 뒤 직접 적용하는 안전한 흐름을 따릅니다.

---

## 1. 폴더 구조와 파일별 역할

미션 필수 요구사항만 담아 **핵심 Python 파일 4개**로 간결하게 구성했습니다.

```text
m3-2/
├── main.py         # CLI 진입점: commit/pr 명령어·옵션 파싱 및 전체 실행 흐름 제어
├── git_utils.py    # Git 프로젝트 루트 검증, git status/diff 수집, -safe-mode 마스킹·전송량 제한
├── ai_client.py    # AI_API_KEY 환경변수 로드, OpenAI 호환 REST API 호출·응답 파싱·예외 처리
├── formatter.py    # 커밋/PR 프롬프트 생성, 제목 길이(50/72/80자)·PR 필수 섹션 검증 및 후처리
├── README.md       # 폴더 구조, 설치·실행 방법, 출력 예시, 보안·비용 가이드
└── .gitignore      # .env, __pycache__ 등 Git 추적 제외 목록
```

### 전체 실행 흐름

```text
[프로젝트 루트에서 CLI 실행]
   ↓
1. 파라미터·환경변수(AI_API_KEY) 검증 (main.py, ai_client.py)
   ↓
2. git status / git diff 수집 (git_utils.py) ── 변경 없음 → 안내 후 종료
   ↓
3. (선택) -safe-mode 민감정보 마스킹 및 크기 제한 (git_utils.py)
   ↓
4. 커밋/PR 프롬프트 생성 (formatter.py)
   ↓
5. AI REST API 1회 호출 및 예외 처리 (ai_client.py)
   ↓
6. 제목 길이·PR 필수 섹션 검증 및 후처리 (formatter.py)
   ↓
[터미널에 구분선과 함께 초안 출력]
```

---

## 2. 설치 및 사전 요구사항

- **Python 3.10 이상**
- **Git** 설치 및 초기화된 Git 저장소(`.git` 폴더가 있는 프로젝트 루트)
- **외부 패키지 설치 불필요**: Python 표준 라이브러리(`urllib`, `subprocess`, `argparse`, `json`, `re`)만 사용하므로 별도 `pip install` 없이 바로 실행할 수 있습니다.

```bash
python3 --version
```

---

## 3. 환경변수(API Key) 설정 방법

API Key는 코드에 하드코딩하지 않고 환경변수로만 설정합니다.

### macOS / Linux (bash, zsh)

```bash
export AI_API_KEY="YOUR_API_KEY"
```

### Windows (PowerShell)

```powershell
$env:AI_API_KEY="YOUR_API_KEY"
```

### 다른 OpenAI 호환 API 사용하기 (선택)

기본 엔드포인트는 OpenAI Chat Completions(`https://api.openai.com/v1/chat/completions`)입니다. Gemini(OpenAI 호환) 등 다른 호환 엔드포인트를 쓰려면 `AI_API_BASE_URL`과 `--model`만 지정하면 됩니다.

```bash
export AI_API_KEY="YOUR_GEMINI_API_KEY"
export AI_API_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
python3 main.py commit --model gemini-2.5-flash
```

---

## 4. 실행 방법 및 주요 옵션

반드시 **Git이 초기화된 프로젝트 루트 디렉토리**에서 실행하세요.

### 기본 명령어

```bash
# 커밋 메시지 초안 생성
python3 main.py commit

# Pull Request 제목/본문 초안 생성
python3 main.py pr
```

### 주요 CLI 옵션

단일 대시(`-model`)와 표준 POSIX(`--model`) 표기를 모두 지원합니다.

| 옵션 | 기본값 | 설명 |
| --- | --- | --- |
| `--model` / `-model` | `gpt-4o-mini` | 호출할 AI 모델명 |
| `--temperature` / `-temperature` | `0.2` | 응답 다양성 제어 (`0.0`~`2.0`, 낮을수록 사실 기반·일관적) |
| `--max-tokens` / `-max-tokens` | `600` | AI 응답의 최대 토큰 수 제한 |
| `--safe-mode` / `-safe-mode` | 꺼짐 | 민감정보 마스킹 + diff 최대 10개 파일/200줄 제한 활성화 |
| `--context` | `""` | 변경 배경 등 AI에게 추가로 전달할 한 줄 맥락 |
| `--no-body` (`commit` 전용) | 꺼짐 | 커밋 본문 없이 제목 1줄만 생성 |

### 옵션 조합 예시

```bash
# 파라미터 조정 + 안전 모드 활성화
python3 main.py commit --model gpt-4o-mini --temperature 0.1 --max-tokens 400 --safe-mode

# PR 초안 생성 + 추가 변경 맥락 전달
python3 main.py pr --safe-mode --context "API 예외 처리 메시지 개선"

# 커밋 제목 1줄만 생성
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

- git_utils.py, ai_client.py, formatter.py 핵심 모듈 구현
- git status/diff 결과를 수집해 AI 프롬프트 컨텍스트로 전달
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
- 커밋 메시지와 PR 설명 작성 시 일관된 형식을 유지하고 리뷰 효율을 높이기 위해 자동화 도구를 추가했습니다.

## What
- git_utils.py: 프로젝트 루트 검증, git status/diff 수집 및 -safe-mode 마스킹·전송 제한 구현
- ai_client.py: OpenAI 호환 REST API 호출, 응답 파싱, 상태 코드별 예외 처리 구현
- formatter.py: 프롬프트 생성과 PR 제목(80자)·Why/What/How to Test 필수 섹션 검증 후처리 구현

## How to Test
- 환경변수 설정: export AI_API_KEY="YOUR_KEY"
- 커밋 초안 생성: python3 main.py commit --safe-mode
- PR 초안 생성: python3 main.py pr --safe-mode
----------------------
```

### 예외 및 종료 상황 예시

```text
# 1) AI_API_KEY 미설정 시
$ python3 main.py commit
[ERROR] AI_API_KEY 환경변수가 설정되지 않았습니다.
## 예) export AI_API_KEY="YOUR_KEY"

# 2) 변경 사항이 없는 경우
$ python3 main.py commit
[INFO] 변경 사항이 없습니다. 커밋 메시지를 생성하지 않고 종료합니다.
```

---

## 6. 보안 및 민감정보 대응 (`--safe-mode`)

`git diff`에 실수로 포함된 API Key, 토큰, 비밀번호, 개인 이메일·전화번호가 외부 AI 서버로 전송되는 것을 막기 위해 `--safe-mode`를 제공합니다.

1. **정규표현식 기반 민감정보 마스킹** (`git_utils.py`)
   - Private Key 블록 → `[MASKED_PRIVATE_KEY]`
   - OpenAI / Google / AWS / GitHub 토큰(`sk-...`, `AIza...`, `AKIA...`, `ghp_...`) → `[MASKED_API_KEY]` 등
   - `Bearer` 토큰 및 `api_key=...`, `password=...`, `secret=...` 할당 값 → `[MASKED_SECRET]`
   - 이메일 주소·휴대전화 번호 → `[MASKED_EMAIL]`, `[MASKED_PHONE]`
2. **diff 전송량 제한**
   - **최대 10개 파일, 최대 200줄**까지만 전송하고 초과분은 잘라내어 불필요한 코드 노출과 과도한 토큰 사용을 방지합니다.

---

## 7. 비용·요청 횟수 제한 및 파라미터 권장 사용법

- **1회 실행 = AI API 1회 호출**: `commit`과 `pr` 명령 모두 **1회 호출**만 수행하고 완료 로그에 호출 횟수를 출력합니다. 길이·템플릿 규칙 위반은 AI 재호출 대신 `formatter.py`에서 결정적 후처리로 보정해 추가 비용이 들지 않습니다.
- **파라미터 선택 가이드**:
  - `temperature` (권장 `0.1` ~ `0.3`): 값이 낮을수록 diff에 있는 사실만 정확히 요약하고 형식을 잘 지킵니다.
  - `max_tokens` (권장 `300` ~ `600`): 커밋 메시지에는 `300~400`, PR 본문에는 `500~600`이 적절합니다.
- **검토 원칙**: AI가 생성한 문구는 초안이므로 반드시 사람이 사실 관계와 보안 사항을 확인한 뒤 적용하세요.
