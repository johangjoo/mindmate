"""카메라 영상 좌표 → 아바타 눈 기준의 미터 단위 목표. 고개 자세 복제는 하지 않는다."""

from math import radians, tan


def gaze_target(center: tuple[float, float], aspect: float, settings: dict) -> list[float]:
    x, y = center
    if settings["mirror_x"]:
        x = 1.0 - x
    distance = settings["default_distance_m"]
    half_width = distance * tan(radians(settings["horizontal_fov_degrees"] / 2))
    offset = settings["camera_offset_m"]
    limits = settings["target_limit_m"]
    return [
        max(-limits[0], min(limits[0], (x - .5) * 2 * half_width + offset[0])),
        max(-limits[1], min(limits[1], (.5 - y) * 2 * half_width / aspect + offset[1])),
        max(.25, distance + offset[2]),
    ]
