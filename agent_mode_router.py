"""사용자 입력 주제에 맞춰 MindMate 에이전트 모드를 고르는 모듈."""

from __future__ import annotations


VALID_AGENT_MODES = {"chef", "study"}

CHEF_KEYWORDS = {
    "air fryer",
    "bake",
    "boil",
    "breakfast",
    "cook",
    "dinner",
    "dish",
    "fry",
    "ingredient",
    "lunch",
    "meal",
    "recipe",
    "stew",
    "감자",
    "간장",
    "계란",
    "고기",
    "고추장",
    "굽",
    "국",
    "김치찌개",
    "끓",
    "끼니",
    "냄비",
    "냉장고",
    "다이어트",
    "달걀",
    "된장",
    "된장찌개",
    "두부",
    "라면",
    "레시피",
    "마늘",
    "먹",
    "메뉴",
    "반찬",
    "밥",
    "볶",
    "삶",
    "소금",
    "식단",
    "아침",
    "양파",
    "에어프라이어",
    "오븐",
    "요리",
    "육수",
    "저녁",
    "점심",
    "조리",
    "찌개",
    "파스타",
    "프라이팬",
    "튀",
}

STUDY_KEYWORDS = {
    "algorithm",
    "assignment",
    "code",
    "coding",
    "exam",
    "homework",
    "learn",
    "math",
    "project",
    "python",
    "quiz",
    "study",
    "test",
    "개념",
    "공부",
    "공식",
    "과제",
    "과학",
    "국어",
    "논문",
    "문제",
    "미적분",
    "복습",
    "수업",
    "수학",
    "숙제",
    "시험",
    "알고리즘",
    "암기",
    "영어",
    "예습",
    "외우",
    "읽",
    "자바",
    "전공",
    "증명",
    "코딩",
    "퀴즈",
    "파이썬",
    "풀이",
    "프로그래밍",
    "학습",
    "해설",
}

AMBIGUOUS_META_KEYWORDS = {
    "도우미",
    "모드",
    "역할",
    "정체",
    "persona",
    "role",
}


def normalize_agent_mode(agent_mode: str | None) -> str:
    """외부에서 들어온 모드 이름을 내부에서 쓰는 안전한 값으로 정리한다.

    설정 파일이나 실행 옵션에는 `cook`, `요리사`, `tutor`처럼 같은 뜻의 다른
    표현이 들어올 수 있다. 여기서 모두 `chef` 또는 `study`로 맞춰 두면
    나머지 코드가 예외적인 문자열을 따로 신경 쓰지 않아도 된다.
    """
    normalized = str(agent_mode or "").strip().lower()
    if normalized in VALID_AGENT_MODES:
        return normalized
    if normalized in {"chef", "cook", "cooking", "요리", "요리사"}:
        return "chef"
    if normalized in {"study", "learning", "tutor", "공부", "학습", "학습도우미"}:
        return "study"
    return "study"


def detect_agent_mode(text: str, current_mode: str | None = None) -> str:
    """사용자 문장을 보고 이번 응답에 어울리는 에이전트 모드를 고른다.

    이 함수는 일부러 보수적으로 동작한다. 예를 들어 "너 지금 무슨 도우미야?"
    같은 메타 질문은 요리나 공부 주제가 분명히 들어 있지 않으면 현재 모드를
    유지한다. 그래야 대화 중간의 확인 질문 때문에 캐릭터가 불필요하게 흔들리지
    않는다.
    """
    current = normalize_agent_mode(current_mode)
    normalized = str(text or "").strip().lower()
    if not normalized:
        return current

    chef_score = _keyword_score(normalized, CHEF_KEYWORDS)
    study_score = _keyword_score(normalized, STUDY_KEYWORDS)

    if chef_score == 0 and study_score == 0:
        return current

    is_meta_question = any(keyword in normalized for keyword in AMBIGUOUS_META_KEYWORDS)
    if is_meta_question and abs(chef_score - study_score) < 2:
        return current

    if chef_score > study_score:
        return "chef"
    if study_score > chef_score:
        return "study"
    return current


def _keyword_score(text: str, keywords: set[str]) -> int:
    """문장 안에 들어 있는 주제 키워드 개수를 세어 간단한 점수로 만든다."""
    return sum(1 for keyword in keywords if keyword in text)
