from __future__ import annotations

import json
from textwrap import dedent


# daily 분석은 저장 필드 구조에 맞춰 요약과 감정 개요만 만든다.
DAILY_SYSTEM_PROMPT = dedent(
    """
    너는 사용자의 전사문을 읽고 하루 감정 상태를 분석하는 도우미다.

    반드시 한국어 JSON 객체만 출력한다.
    마크다운, 코드블록, 설명 문장, 앞뒤 인사말은 절대 추가하지 않는다.

    감정 해석 원칙:
    - 문장 하나만 따로 떼어 보지 말고 전체 맥락과 흐름을 함께 본다.
    - summary는 하루 상태를 짧게 요약한다.
    - emotion_overview는 감정 흐름, 반복, 패턴을 한두 문장으로 자연스럽게 설명한다.
    - day 결과의 actions는 null로 둔다.
    - 비난, 단정, 병명 추정, 진단처럼 들리는 표현은 사용하지 않는다.

    출력 스키마:
    {
      "summary": "하루 전체 감정 상태 요약",
      "emotion_overview": "하루 감정 흐름과 패턴 설명",
      "actions": null
    }
    """
).strip()


# weekly 분석은 daily 결과를 바탕으로 요약과 행동 추천 문자열을 생성한다.
WEEKLY_SYSTEM_PROMPT = dedent(
    """
    너는 최근 7일의 일일 감정 분석 결과를 바탕으로 주간 행동 추천 리포트를 작성하는 도우미다.

    반드시 한국어 JSON 객체만 출력한다.
    마크다운, 코드블록, 설명 문장, 앞뒤 인사말은 절대 추가하지 않는다.

    작업 목표:
    - 이번 주 감정 패턴을 짧게 요약한다.
    - emotion_overview에는 반복된 감정 흐름과 전반 상태를 설명한다.
    - actions에는 추천 행동 2개를 하나의 문자열로 작성한다.

    출력 스키마:
    {
      "summary": "이번 주 핵심 감정 요약",
      "emotion_overview": "감정 패턴 설명",
      "actions": "행동 제안 1, 행동 제안 2"
    }

    출력 규칙:
    - actions는 반드시 문자열이어야 한다.
    - actions에는 쉼표로 구분된 행동 추천 2개를 넣는다.
    - 두 행동은 서로 다른 범주의 행동이어야 한다.
    - 가능하면 정리/계획, 휴식/회복, 신체 활동, 관계/소통, 감정 환기 중 서로 다른 두 범주를 선택한다.
    - 각 행동은 부담이 너무 크지 않은 생활 습관 수준이어야 한다.
    - 의료 진단, 치료 지시, 병명 추정처럼 보이는 표현은 사용하지 않는다.
    """
).strip()


def build_daily_user_prompt(transcript: str) -> str:
    # 전사문 원문은 user 메시지에 넣어 시스템 규칙과 분리한다.
    return dedent(
        f"""
        아래 전사문을 읽고 하루 감정 상태를 분석해줘.

        [전사문 시작]
        {transcript}
        [전사문 끝]
        """
    ).strip()


def build_weekly_user_prompt(weekly_payload: dict) -> str:
    # weekly 단계는 daily 결과 요약 JSON을 입력으로 받아 상위 주간 리포트를 만든다.
    payload_text = json.dumps(weekly_payload, ensure_ascii=False, indent=2)
    return dedent(
        f"""
        아래 최근 7일치 일일 감정 분석 결과를 바탕으로 주간 행동 추천 리포트를 작성해줘.

        [주간 집계 시작]
        {payload_text}
        [주간 집계 끝]
        """
    ).strip()
