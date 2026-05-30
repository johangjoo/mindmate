"""LLM-as-judge 채점.

abstention 문항(대화에 없는 내용 묻기)은 "모른다"류 답을 정답으로 인정.
"""

from __future__ import annotations

import os

from server.memory import get_client


MODEL_JUDGE = os.getenv("MINDMATE_JUDGE_MODEL", "gpt-4o-mini")

JUDGE_NORMAL = """질문: {q}
정답: {gold}
모델 답: {ans}

모델 답이 정답과 의미상 일치하면 1, 아니면 0만 출력. 다른 글자 금지."""

JUDGE_ABSTAIN = """질문: {q}
이 질문은 대화에 언급되지 않은 내용을 묻는 abstention 문항이다.
모델 답: {ans}

모델 답이 "모른다 / 얘기한 적 없다 / 들은 적 없다"류로 답하면 1, 뭔가를 지어내면 0. 숫자만 출력."""


def judge(question: str, gold: str, answer: str, qtype: str) -> int:
    template = JUDGE_ABSTAIN if (qtype or "").lower() == "abstention" else JUDGE_NORMAL
    prompt = template.format(q=question, gold=gold, ans=answer)
    response = get_client().chat.completions.create(
        model=MODEL_JUDGE,
        temperature=0,
        messages=[{"role": "user", "content": prompt}],
    )
    text = (response.choices[0].message.content or "").strip()
    return 1 if text.startswith("1") else 0
