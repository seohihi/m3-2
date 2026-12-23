"""Git 변경 맥락과 팀 컨벤션을 조합해 AI 프롬프트를 생성하는 모듈.

System 역할(출력 형식·제약 조건)과 User 역할(실제 git status/diff 데이터)을 분리해 일관된 품질을 유도한다.
"""

from config import ConventionConfig


def _format_git_context(
    status_text: str,
    diff_text: str,
    changed_files: list[str],
    extra_context: str = "",
) -> str:
    """AI가 변경 범위와 세부 코드를 정확히 파악할 수 있도록 입력 컨텍스트를 구조화한다."""
    files_summary = ", ".join(changed_files[:10]) if changed_files else "(없음)"
    diff_section = (
        diff_text.strip()
        if diff_text.strip()
        else "(추적되지 않은 신규 파일 등 diff 텍스트 없음 — git status를 참고해 작성하세요)"
    )

    sections = [
        f"[변경 파일 목록 ({len(changed_files)}개)]\n{files_summary}",
        f"[git status --short]\n{status_text or '(없음)'}",
        f"[git diff]\n{diff_section}",
    ]
    if extra_context.strip():
        sections.append(f"[개발자 추가 변경 맥락]\n{extra_context.strip()}")

    return "\n\n".join(sections)


def build_commit_messages(
    status_text: str,
    diff_text: str,
    changed_files: list[str],
    convention: ConventionConfig,
    extra_context: str = "",
) -> list[dict[str, str]]:
    """커밋 메시지 생성을 위한 System/User 프롬프트 메시지 목록을 구성한다."""
    prefixes = "/".join(convention.commit_prefixes)
    scope_rule = (
        "제목에 스코프를 포함하세요 (예: feat(auth): 로그인 검증 추가)."
        if convention.use_scope
        else "스코프 없이 간결하게 작성하세요 (예: feat: 로그인 검증 추가)."
    )
    body_rule = (
        "2. 제목 다음 한 줄을 비우고, 본문에 변경된 주요 파일/모듈 1~3개 언급과 "
        "핵심 변경 사항 2~3개를 '- ' 불릿으로 요약하세요."
        if convention.commit_body_required
        else "2. 본문은 생략하고 커밋 제목 1줄만 작성하세요."
    )

    # AI가 불필요한 마크다운 코드블록이나 서론을 붙이지 않도록 출력 형식을 엄격히 고정한다.
    system_prompt = f"""당신은 실무 개발팀의 Git 커밋 메시지 작성 전문가입니다.
주어진 git status와 git diff만을 근거로 사실에 기반한 커밋 메시지를 {convention.language}로 작성하세요.

[작성 규칙]
1. 첫 줄은 반드시 커밋 제목 1줄로 작성하며, prefix는 ({prefixes}) 중 하나를 사용합니다.
   - {scope_rule}
   - 제목 길이는 50자 이내를 권장하며 절대 72자를 넘기지 마세요.
{body_rule}
3. diff에 없는 내용을 추측해서 지어내지 마세요.
4. 코드블록(```), 인사말, 부가 설명 없이 최종 커밋 메시지만 출력하세요."""

    user_prompt = _format_git_context(
        status_text=status_text,
        diff_text=diff_text,
        changed_files=changed_files,
        extra_context=extra_context,
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def build_pr_messages(
    status_text: str,
    diff_text: str,
    changed_files: list[str],
    convention: ConventionConfig,
    extra_context: str = "",
) -> list[dict[str, str]]:
    """PR 제목과 본문 초안 생성을 위한 System/User 프롬프트 메시지 목록을 구성한다."""
    prefixes = "/".join(convention.commit_prefixes)
    checklist_guide = ""
    if convention.pr_checklist:
        items = "\n".join(f"- [ ] {item}" for item in convention.pr_checklist)
        checklist_guide = f"\n- 필요 시 How to Test 하단에 아래 체크리스트를 유지하세요:\n{items}"

    # 후처리 파서가 제목과 본문을 안정적으로 분리할 수 있도록 명확한 구분 태그를 지시한다.
    system_prompt = f"""당신은 실무 개발팀의 Pull Request 문서 작성 전문가입니다.
주어진 git status와 git diff만을 근거로 PR 제목과 PR 본문 초안을 {convention.language}로 작성하세요.

[작성 규칙]
1. 어조: {convention.pr_tone}
2. 반드시 아래 출력 형식을 정확히 따르세요:
TITLE: <PR 제목 1줄>
BODY:
## Why
- <변경 배경 및 목적 1~2개>

## What
- <핵심 변경 사항 및 수정된 주요 파일 2~4개>

## How to Test
- <실행 명령어 및 검증 방법 2~3개>{checklist_guide}

3. PR 제목은 ({prefixes}) prefix를 포함해 1줄로 작성하며 최대 80자를 넘기지 마세요.
4. Why, What, How to Test 3개 섹션 헤더와 각 섹션당 최소 1개 이상의 '- ' 불릿을 반드시 포함하세요.
5. 코드블록(```)으로 전체를 감싸거나 서론·결론 멘트를 붙이지 마세요."""

    user_prompt = _format_git_context(
        status_text=status_text,
        diff_text=diff_text,
        changed_files=changed_files,
        extra_context=extra_context,
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
