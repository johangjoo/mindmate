from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

# 직접 실행 시에도 루트 패키지 import가 되도록 프로젝트 루트를 경로에 추가한다.
if __package__ in {None, ""}:
    PROJECT_ROOT = Path(__file__).resolve().parents[2]
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))

from emotion_anal.llm_pipeline.schemas import DailyEmotionAnalysisResult, WeeklyReportResult
from emotion_anal.llm_pipeline.service import (
    analyze_daily_transcript,
    generate_monthly_reflection,
    generate_weekly_report,
)


def parse_args() -> argparse.Namespace:
    # 샘플 입력 위치와 결과 저장 위치를 바꿔가며 재실행할 수 있게 인자를 분리한다.
    parser = argparse.ArgumentParser(
        description="샘플 daily 입력으로 weekly/monthly 리포트까지 한 번에 생성한다."
    )
    parser.add_argument(
        "--samples-dir",
        default="emotion_anal/llm_pipeline/samples",
        help="주차별 daily 샘플 JSON이 들어 있는 폴더",
    )
    parser.add_argument(
        "--output-dir",
        default="emotion_anal/llm_pipeline/samples/generated",
        help="생성 결과 JSON을 저장할 폴더",
    )
    return parser.parse_args()


def load_weekly_daily_inputs(samples_dir: Path) -> list[tuple[str, list[dict]]]:
    # `week1_daily_inputs.json` 같은 파일을 정렬 순서대로 읽어 주차별 입력으로 묶는다.
    weekly_inputs: list[tuple[str, list[dict]]] = []
    for path in sorted(samples_dir.glob("week*_daily_inputs.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            raise ValueError(f"{path}는 JSON 객체 배열이어야 함.")
        weekly_inputs.append((path.stem.replace("_daily_inputs", ""), payload))
    if not weekly_inputs:
        raise ValueError(f"{samples_dir} 아래에 week*_daily_inputs.json 파일이 없음.")
    return weekly_inputs


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    samples_dir = Path(args.samples_dir)
    output_dir = Path(args.output_dir)

    weekly_inputs = load_weekly_daily_inputs(samples_dir)
    weekly_results: list[WeeklyReportResult] = []

    # 각 주차에 대해 7일치 daily 결과를 만든 뒤, 바로 weekly 리포트까지 생성한다.
    for week_name, entries in weekly_inputs:
        daily_results: list[DailyEmotionAnalysisResult] = []

        for entry in entries:
            record_date = str(entry.get("date", "")).strip()
            raw_text = str(entry.get("text", "")).strip()
            if not record_date or not raw_text:
                raise ValueError(f"{week_name} 입력에는 date와 text가 모두 필요함.")
            daily_results.append(analyze_daily_transcript(raw_text, record_date=record_date))

        week_dir = output_dir / week_name
        write_json(week_dir / "daily_results.json", [result.to_dict() for result in daily_results])

        weekly_result = generate_weekly_report(daily_results)
        weekly_results.append(weekly_result)
        write_json(week_dir / "weekly_result.json", weekly_result.to_dict())

    # 여러 주차 weekly 결과를 모아 월간 보고/회고를 생성한다.
    write_json(output_dir / "weekly_results.json", [result.to_dict() for result in weekly_results])

    monthly_month = weekly_results[-1].week_end[:7]
    monthly_result = generate_monthly_reflection(weekly_results, month=monthly_month)
    write_json(output_dir / "monthly_result.json", monthly_result.to_dict())


if __name__ == "__main__":
    main()
