# SFT Data

이 폴더는 Gemma 4 SFT에 사용하는 학습 데이터 예시를 보관한다.

구성:

- `weekly_report_sft.jsonl`
  - 주간 리포트 생성용 SFT 데이터
- `monthly_summary_sft.jsonl`
  - 월간 요약/회고 생성용 SFT 데이터
- `weekly_report_sft_readable.json`
  - 주간 리포트 생성용 SFT 데이터의 읽기용 pretty JSON 버전
- `monthly_summary_sft_readable.json`
  - 월간 요약/회고 생성용 SFT 데이터의 읽기용 pretty JSON 버전

형식:

- 각 줄은 하나의 JSON 객체다.
- 각 객체는 `messages` 배열을 가진다.
- `messages`는 `system`, `user`, `assistant`의 표준 chat role을 사용한다.
- `assistant`는 반드시 JSON 문자열만 출력하도록 작성한다.

읽기용 파일:

- `*_readable.json` 파일은 사람이 검토하기 쉽게 같은 데이터를 JSON 배열 형태로 정리한 버전이다.
- 실제 학습에는 `*.jsonl` 파일을 사용한다.

주의:

- 현재 데이터는 프로젝트 맞춤형 초기 예시 데이터다.
- 실제 서비스 품질을 높이려면 이후 사용자 흐름과 더 비슷한 집계 예시를 추가해야 한다.
