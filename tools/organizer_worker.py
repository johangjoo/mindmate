"""organize 잡 큐를 폴링해 OpenAI 분석 + diaries/tasks 저장을 처리하는 PC 측 워커.

라즈베리파이가 세션 종료 시 서버에 잡을 등록하면,
이 워커가 주기적으로 polling하여 가져와서 처리한다.

실행:
    python tools/organizer_worker.py

환경 변수:
    MINDMATE_SERVER_URL : 메모리 서버 base URL
    MINDMATE_USER_ID    : 처리할 사용자 ID
    MINDMATE_API_KEY    : 서버 인증 키
    OPENAI_API_KEY      : OpenAI 분석에 사용
    ORGANIZER_POLL_SECONDS : 폴링 주기 (기본 15초)
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from typing import Any

import requests
from dotenv import load_dotenv

# tools/ 디렉토리에서 같은 폴더 모듈을 import할 수 있게 한다.
sys.path.insert(0, os.path.dirname(__file__))

from openai_task_organizer import (  # noqa: E402  (sys.path 조정 후 import)
    analyze_with_openai,
    save_diaries,
    save_tasks,
)


load_dotenv()


SERVER_URL = os.getenv("MINDMATE_SERVER_URL", "https://mindmate.brewertranslator.cloud").rstrip("/")
USER_ID = os.getenv("MINDMATE_USER_ID", "johangjoo")
API_KEY = os.getenv("MINDMATE_API_KEY", "")
POLL_SECONDS = int(os.getenv("ORGANIZER_POLL_SECONDS", "15"))


def _headers() -> dict[str, str]:
    return {
        "X-API-Key": API_KEY,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def fetch_pending_jobs(limit: int = 5) -> list[dict[str, Any]]:
    url = f"{SERVER_URL}/users/{USER_ID}/organize-jobs"
    response = requests.get(
        url,
        params={"status": "pending", "limit": limit},
        headers=_headers(),
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def mark_job(job_id: str, status: str, error: str | None = None) -> None:
    url = f"{SERVER_URL}/users/{USER_ID}/organize-jobs/{job_id}"
    response = requests.patch(
        url,
        json={"status": status, "error": error},
        headers=_headers(),
        timeout=10,
    )
    response.raise_for_status()


def process_job(job: dict[str, Any]) -> None:
    job_id = job["job_id"]
    transcript = job.get("transcript", "")
    interaction_date = job.get("interaction_date") or None
    user_id = job.get("user_id", USER_ID)

    print(f"[worker] 처리 시작: job_id={job_id}, date={interaction_date}, len={len(transcript)}")

    try:
        if not transcript.strip():
            print("[worker] transcript 비어있음 → done 처리")
            mark_job(job_id, "done")
            return

        result = analyze_with_openai(transcript, interaction_date)
        diaries = result.get("diaries", []) or []
        tasks = result.get("tasks", []) or []

        if diaries:
            save_diaries(user_id, diaries, interaction_date)
        if tasks:
            save_tasks(user_id, tasks, interaction_date)

        mark_job(job_id, "done")
        print(f"[worker] 완료: diary {len(diaries)}건, task {len(tasks)}건")
    except Exception as exc:
        traceback.print_exc()
        try:
            mark_job(job_id, "failed", error=f"{type(exc).__name__}: {exc}")
        except Exception as inner:
            print(f"[worker] 상태 갱신 실패: {inner}")


def main() -> None:
    if not API_KEY:
        print("[worker] MINDMATE_API_KEY 환경 변수가 비어있습니다. .env를 확인하세요.")
        sys.exit(1)

    print(f"[worker] 시작 — server={SERVER_URL}, user={USER_ID}, poll={POLL_SECONDS}s")
    while True:
        try:
            jobs = fetch_pending_jobs()
            if jobs:
                print(f"[worker] pending {len(jobs)}건 가져옴")
                for job in jobs:
                    process_job(job)
            else:
                pass  # idle
        except KeyboardInterrupt:
            print("\n[worker] 종료")
            break
        except Exception as exc:
            print(f"[worker] 폴링 실패: {exc}")

        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
