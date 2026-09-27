from __future__ import annotations

"""관찰과 판단 근거를 영상 위에 표시하는 개발용 디버그 UI."""

from pathlib import Path

from .models import Decision, Observation, Situation
from .state import TemporalState


POSTURE_KO = {
    "unknown": "확인 중",
    "standing": "서 있음",
    "sitting": "앉아 있음",
    "lying": "누워 있음",
}

ACTIVITY_KO = {
    "idle": "대기",
    "away": "자리 비움",
    "present": "공간에 있음",
    "desk_work": "책상 작업",
    "conversation": "대화 중",
    "musical_activity": "음악적 행동",
}

ACTION_KO = {
    "WAIT": "대기",
    "OBSERVE": "추가 관찰",
    "NONVERBAL": "비언어 반응",
    "ASK": "질문",
    "SPEAK": "말하기",
    "TOOL": "도구 실행",
    "ALERT": "안전 확인",
}

TRIGGER_KO = {
    "none": "없음",
    "arrival": "사용자 등장",
    "possible_desk_work": "작업 여부 확인",
    "long_work": "장시간 작업",
    "do_not_disturb": "방해 금지",
    "possible_fatigue": "피로 가능성",
    "musical_behavior": "음악적 행동",
    "loud_impact_check": "큰 충격음 안전 확인",
    "possible_accident": "안전 확인 필요",
    "schedule_imminent": "일정 임박",
}

OBJECT_KO = {
    "person": "사람", "bicycle": "자전거", "car": "자동차", "motorcycle": "오토바이",
    "airplane": "비행기", "bus": "버스", "train": "기차", "truck": "트럭", "boat": "보트",
    "traffic light": "신호등", "fire hydrant": "소화전", "stop sign": "정지 표지판",
    "parking meter": "주차 요금기", "bench": "벤치", "bird": "새", "cat": "고양이", "dog": "개",
    "horse": "말", "sheep": "양", "cow": "소", "elephant": "코끼리", "bear": "곰",
    "zebra": "얼룩말", "giraffe": "기린", "backpack": "배낭", "umbrella": "우산",
    "handbag": "가방", "tie": "넥타이", "suitcase": "여행 가방", "frisbee": "원반",
    "skis": "스키", "snowboard": "스노보드", "sports ball": "공", "kite": "연",
    "baseball bat": "야구 방망이", "baseball glove": "야구 글러브", "skateboard": "스케이트보드",
    "surfboard": "서핑보드", "tennis racket": "테니스 라켓", "bottle": "병", "wine glass": "와인잔",
    "cup": "컵", "fork": "포크", "knife": "칼", "spoon": "숟가락", "bowl": "그릇",
    "banana": "바나나", "apple": "사과", "sandwich": "샌드위치", "orange": "오렌지",
    "broccoli": "브로콜리", "carrot": "당근", "hot dog": "핫도그", "pizza": "피자",
    "donut": "도넛", "cake": "케이크", "chair": "의자", "couch": "소파",
    "potted plant": "화분", "bed": "침대", "dining table": "탁자", "toilet": "변기",
    "tv": "TV", "laptop": "노트북", "mouse": "마우스", "remote": "리모컨",
    "keyboard": "키보드", "cell phone": "휴대폰", "microwave": "전자레인지",
    "oven": "오븐", "toaster": "토스터", "sink": "싱크대", "refrigerator": "냉장고",
    "book": "책", "clock": "시계", "vase": "꽃병", "scissors": "가위",
    "teddy bear": "곰 인형", "hair drier": "헤어드라이어", "toothbrush": "칫솔",
}


def _font(size: int):
    """Windows와 Raspberry Pi OS에서 사용 가능한 한글 글꼴을 순서대로 찾습니다."""
    from PIL import ImageFont

    candidates = (
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("C:/Windows/Fonts/malgunsl.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    )
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    raise RuntimeError("한글 UI 글꼴(맑은 고딕 또는 Noto Sans CJK)을 찾을 수 없습니다.")


def _main_sound(observation: Observation) -> str:
    """화면에 보여 줄 가장 의미 있는 오디오 상태 하나를 선택합니다."""
    audio = observation.audio
    # 0.002 미만은 모델 점수를 보여 주기 전에 마이크 자체의 입력 상태를 확인해야 하는 수준이다.
    if audio.energy < 0.002:
        return "마이크 입력이 너무 작음"
    candidates = {
        "말소리": audio.voice,
        "대화": audio.conversation,
        "키보드": audio.keyboard,
        "문소리": audio.door,
        "발걸음": audio.footsteps,
        "충격음": audio.impact,
        "한숨": audio.sigh,
        "웃음": audio.laughter,
        "음악": audio.music,
        "흥얼거림": audio.humming,
        "반복 타격": audio.repetitive_tapping,
    }
    label, probability = max(candidates.items(), key=lambda item: item[1])
    # 아래 두 값은 화면 설명 강도만 바꾸며 Event/Trigger 발생 기준은 변경하지 않는다.
    # 0.03을 낮추면 미세한 후보까지 보이지만 조용한 환경의 잡음도 자주 표시된다.
    if probability < 0.03:
        return "분류 가능한 소리 없음"
    # 0.15를 낮추면 '약한 후보'가 일반 후보로 빨리 승격된다.
    if probability < 0.15:
        return f"{label} 약한 후보 ({probability:.2f})"
    return f"{label} ({probability:.2f})"


def draw_debug(frame, observation: Observation, state: TemporalState, situation: Situation, decision: Decision):
    """PIL 한글 글꼴로 현재 관찰부터 최종 행동까지 영상에 그립니다."""
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw

    posture = POSTURE_KO.get(observation.visual.posture, observation.visual.posture)
    if observation.visual.person_count > 0 and observation.visual.posture == "unknown":
        posture = "확인 중(전신이 보여야 구분 가능)"
    activity = ACTIVITY_KO.get(state.activity, state.activity)
    action = ACTION_KO.get(decision.action.value, decision.action.value)
    trigger = TRIGGER_KO.get(situation.trigger_kind, situation.trigger_kind)
    objects = ", ".join(OBJECT_KO.get(item, item) for item in observation.visual.objects) if observation.visual.objects else "없음"
    lines = [
        f"사람 수: {observation.visual.person_count}명   자세: {posture}   움직임: {observation.visual.motion:.2f}",
        f"현재 활동: {activity}   지속 시간: {state.duration(observation.timestamp):.0f}초   주변 물체: {objects}",
        f"음성 확률: {observation.audio.voice:.2f}   주요 소리: {_main_sound(observation)}   음량: {observation.audio.energy:.2f}",
        f"발생 조건: {trigger}   확신도: {situation.confidence:.2f}",
        f"상황 설명: {situation.description}",
        f"최종 행동: {action}   판단 이유: {decision.reason}",
    ]

    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).convert("RGBA")
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    panel_height = min(image.height, 224)
    draw.rectangle((0, 0, image.width, panel_height), fill=(0, 0, 0, 190))
    font = _font(20)
    for index, line in enumerate(lines):
        draw.text((14, 12 + index * 34), line, font=font, fill=(125, 255, 110, 255))
    rendered = Image.alpha_composite(image, overlay).convert("RGB")
    return cv2.cvtColor(np.asarray(rendered), cv2.COLOR_RGB2BGR)
