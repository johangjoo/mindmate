# Gemma

이 폴더는 Gemma 4 기반 리포트 생성 모델 실험 자료를 보관한다.

구성:

- `gemma_4_E4B_finetuning.ipynb`
  - `google/gemma-4-E4B-it`를 A100 Colab 기준 Unsloth `16-bit LoRA`로 학습하는 노트북
  - `weekly`, `monthly`, `both` 모드를 지원하고 현재 프로젝트 SFT 데이터를 바로 읽도록 구성함
  - 기본 Drive 작업 루트는 `/content/drive/MyDrive/대학교_4학년/캡스톤/gemma_llm` 기준으로 맞춰져 있음
  - 출력 경로는 `finetuning_result/gemma_4_E4B_finetuning/` 아래로 저장되도록 구성함
  - `messages` 데이터를 `prompt/completion`으로 변환해 assistant JSON 응답에만 loss가 걸리도록 구성함
  - `eval_loss` 기준 best checkpoint 유지, early stopping, merged 16-bit 저장까지 포함함

주의:

- 현재 E2B 학습 스크립트는 유지하지 않는다. Gemma 계열 SFT 실험은 E4B 기준으로 통일한다.
- 기본 설정은 `both`이며, 주간 리포트와 월간 회고 데이터를 함께 학습한다.
- 실제 Colab 환경에 맞춰 경로, 로그인, 출력 디렉터리는 사용자 환경에 맞게 조정해야 한다.
- A100 기준으로 작성했으므로 T4 기준으로는 그대로 사용하지 않는다.
- OOM이 발생하면 `per_device_train_batch_size=1`, `gradient_accumulation_steps`, `max_seq_length`를 먼저 조정한다.
- Gemma 4 추론 시에는 일반 tokenizer 호출 대신 `tokenizer(text=..., return_tensors=\"pt\")` 형태를 사용한다.
