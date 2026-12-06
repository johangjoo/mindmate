"""V3 기기와 관측 GUI가 공유하는 개입 적합도 정책. 장치나 저장소에는 접근하지 않는다."""
from dataclasses import dataclass
from typing import TypeGuard


THRESHOLDS = {'low': .85, 'medium': .70, 'high': .55}


def valid_score(value: object) -> TypeGuard[int | float]:
    # 비교식은 NaN, 무한대, 범위 밖의 큰 정수도 변환 없이 거부한다.
    return type(value) in (int, float) and 0 <= value <= 1


@dataclass(frozen=True, slots=True)
class ScoreVerdict:
    threshold: float
    passed: bool | None
    reason: str | None


def evaluate(score: object, attention: str | None, proactive_level: str = 'medium', *,
             block_reason: str | None = None) -> ScoreVerdict:
    threshold = THRESHOLDS[proactive_level]
    if not valid_score(score):
        return ScoreVerdict(threshold, None, '개입 적합도 점수 오류')
    passed = score >= threshold
    reason = block_reason
    if reason is None and attention != 'CASUAL':
        reason = '집중 중' if attention == 'FOCUSED' else '활동 식별 불가'
    if reason is None and not passed:
        reason = '점수 미달'
    return ScoreVerdict(threshold, passed, reason)
