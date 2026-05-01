"""세션 종료 후 백그라운드에서 interactions를 분석해 diaries/tasks에 저장."""
from __future__ import annotations

import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from openai_task_organizer import (
    analyze_with_openai,
    save_diaries,
    save_tasks,
)


async def run_organizer(user_id: str, interaction_date: str, text: str = "") -> None:
    """세션 원문 → AI 분석 → diaries/tasks 저장. 블로킹 없이 백그라운드 실행."""
    try:
        logging.info(f"[organizer] {interaction_date} 분석 시작")

        if not text.strip():
            logging.info("[organizer] 분석할 텍스트 없음, 종료")
            return

        # AI 분석 (동기 함수를 스레드에서 실행)
        result = await asyncio.to_thread(analyze_with_openai, text, interaction_date)

        diaries = result.get("diaries", [])
        tasks = result.get("tasks", [])

        # 저장
        if diaries:
            await asyncio.to_thread(save_diaries, user_id, diaries, interaction_date)
        if tasks:
            await asyncio.to_thread(save_tasks, user_id, tasks)

        logging.info(f"[organizer] 완료 — diary {len(diaries)}건, task {len(tasks)}건")

    except Exception as exc:
        logging.error(f"[organizer] 오류: {exc}")
