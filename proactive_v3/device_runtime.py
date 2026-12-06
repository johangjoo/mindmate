"""기존 기기 호스트에서 Qwen 점수 정책으로 실제 Task를 전달한다."""
if __package__.startswith('mindmate.'):
    from ..proactive_v2.device_runtime import main as run_device
else:
    from proactive_v2.device_runtime import main as run_device


def main(*, fixed_policy: str | None = None) -> None:
    run_device(score_v3=True, fixed_policy=fixed_policy)


if __name__ == '__main__':
    main()
