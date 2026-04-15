from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

# 이 파일을 직접 실행할 때도 루트 패키지 import가 동작하도록 프로젝트 루트를 경로에 추가한다.
if __package__ in {None, ""}:
    PROJECT_ROOT = Path(__file__).resolve().parents[2]
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

from emotion_anal.llm_pipeline.schemas import DailyEmotionAnalysisResult, WeeklyReportResult
from emotion_anal.llm_pipeline.service import (
    analyze_daily_transcript,
    analyze_daily_transcript_from_server,
    generate_weekly_report,
    save_emotion_analysis_to_server,
)


def parse_args() -> argparse.Namespace:
    # 하나의 CLI에서 daily/weekly 두 모드를 모두 다룬다.
    parser = argparse.ArgumentParser(
        description="LLM API를 사용해 daily/weekly 감정 리포트를 생성한다."
    )
    parser.add_argument(
        "--mode",
        choices=["daily", "weekly"],
        default="daily",
        help="실행 모드. 저장 필드의 period_type은 각각 day, week로 변환됨",
    )
    parser.add_argument("--text", help="daily 모드에서 직접 입력할 전사문 텍스트")
    parser.add_argument("--input-path", help="입력 텍스트 또는 JSON 파일 경로")
    parser.add_argument("--output-path", help="분석 결과 JSON 저장 경로")
    parser.add_argument("--date", help="daily 모드에서 사용할 날짜")
    parser.add_argument("--from-server", action="store_true", help="daily 입력을 메모리 서버에서 조회")
    parser.add_argument("--post-to-server", action="store_true", help="생성 결과를 메모리 서버에 저장")
    parser.add_argument("--server-base-url", help="메모리 서버 base URL. 생략 시 MINDMATE_SERVER_URL 사용")
    parser.add_argument("--user-id", help="메모리 서버 user_id. 생략 시 MINDMATE_USER_ID 사용")
    parser.add_argument("--week-start", help="weekly 모드 시작일")
    parser.add_argument("--week-end", help="weekly 모드 종료일")
    return parser.parse_args()


def load_text_input(args: argparse.Namespace) -> str:
    # daily는 텍스트 직접 입력과 파일 입력 둘 다 허용한다.
    if args.text:
        return args.text
    if args.input_path:
        return Path(args.input_path).read_text(encoding="utf-8")
    raise ValueError("daily 모드에는 --text 또는 --input-path 중 하나가 필요함.")


def load_json_input(path: str) -> object:
    # weekly는 하위 단계 결과 JSON 파일을 다시 읽어 상위 단계 리포트를 만든다.
    return json.loads(Path(path).read_text(encoding="utf-8"))


def ensure_list_payload(payload: object, *, mode: str) -> list[dict]:
    if not isinstance(payload, list):
        raise ValueError(f"{mode} 모드 입력은 JSON 배열이어야 함.")
    if not all(isinstance(item, dict) for item in payload):
        raise ValueError(f"{mode} 모드 입력 배열의 각 항목은 JSON 객체여야 함.")
    return payload


def run_daily_mode(args: argparse.Namespace) -> dict:
    if args.from_server:
        if not args.date:
            raise ValueError("--from-server를 사용할 때는 --date가 필요함.")
        result = analyze_daily_transcript_from_server(
            interaction_date=args.date,
            server_base_url=args.server_base_url,
            user_id=args.user_id,
        )
        return result.to_dict()

    raw_text = load_text_input(args)
    result = analyze_daily_transcript(raw_text, record_date=args.date)
    return result.to_dict()


def run_weekly_mode(args: argparse.Namespace) -> dict:
    if not args.input_path:
        raise ValueError("weekly 모드에는 daily 결과 JSON 배열이 담긴 --input-path가 필요함.")
    payload = ensure_list_payload(load_json_input(args.input_path), mode="weekly")
    daily_results = [DailyEmotionAnalysisResult.from_dict(item) for item in payload]
    result = generate_weekly_report(
        daily_results,
        week_start=args.week_start,
        week_end=args.week_end,
    )
    return result.to_dict()


def main() -> None:
    # 모드별 실행 결과를 공통 JSON 출력 형식으로 마무리한다.
    args = parse_args()
    if args.mode == "daily":
        result_payload = run_daily_mode(args)
    else:
        result_payload = run_weekly_mode(args)

    if args.post_to_server:
        if args.mode == "daily":
            result_obj = DailyEmotionAnalysisResult.from_dict(result_payload)
        else:
            result_obj = WeeklyReportResult.from_dict(result_payload)
        save_emotion_analysis_to_server(
            result_obj,
            server_base_url=args.server_base_url,
            user_id=args.user_id,
        )

    output = json.dumps(result_payload, ensure_ascii=False, indent=2)
    if args.output_path:
        Path(args.output_path).write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
