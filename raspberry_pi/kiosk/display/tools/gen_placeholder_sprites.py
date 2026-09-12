#!/usr/bin/env python3
"""플레이스홀더 캐릭터 스프라이트 생성기.

진짜 아트가 준비되기 전까지 쓸 임시 스프라이트(SVG)와 characters.js 설정을
자동 생성한다. 상태별로 파일을 따로 뽑아서 앱이 <img src>만 교체하는
"스프라이트 상태전환" 방식 그대로 동작하게 한다.

사용:
    python display/tools/gen_placeholder_sprites.py

나중에 진짜 아트로 교체할 때:
    display/assets/characters/<id>/{idle,blink,talk1,talk2}.svg 를 실제 PNG로 바꾸고
    display/characters.js 의 경로만 수정하면 된다.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DISPLAY_DIR = os.path.dirname(HERE)
ASSET_ROOT = os.path.join(DISPLAY_DIR, "assets", "characters")

# 캐릭터 정의: 프로젝트의 character_id(study/cooking)에 맞춘다.
# id는 서버와 동일해야 함(GET /users/{id}/characters/{character_id}/memory-pack).
# name/color는 화면 표시용이며 실제 아트/디자인은 나중에 교체.
CHARACTERS = [
    {"id": "study", "name": "공부 모드", "color": "#34d3aa"},
    {"id": "cooking", "name": "쿠킹 모드", "color": "#ff9a62"},
]

STATES = ["idle", "blink", "talk1", "talk2"]


def darken(hex_color: str, f: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"#{int(r*f):02x}{int(g*f):02x}{int(b*f):02x}"


def eye(cx: int, blink: bool) -> str:
    if blink:
        return (
            f'<path d="M{cx-16} 126 q16 15 32 0" fill="none" '
            f'stroke="#2b3a42" stroke-width="6" stroke-linecap="round"/>'
        )
    return (
        f'<circle cx="{cx}" cy="128" r="19" fill="#ffffff"/>'
        f'<circle cx="{cx}" cy="132" r="10" fill="#2b3a42"/>'
        f'<circle cx="{cx-5}" cy="125" r="4" fill="#ffffff"/>'
    )


def mouth(state: str, mouth_color: str) -> str:
    if state == "talk1":
        return f'<ellipse cx="120" cy="190" rx="15" ry="11" fill="{mouth_color}"/>'
    if state == "talk2":
        return (
            f'<ellipse cx="120" cy="192" rx="19" ry="24" fill="{mouth_color}"/>'
            f'<ellipse cx="120" cy="202" rx="10" ry="9" fill="#e8697a"/>'
        )
    # idle / blink: 잔잔한 미소
    return (
        f'<path d="M96 184 q24 22 48 0" fill="none" '
        f'stroke="{mouth_color}" stroke-width="6" stroke-linecap="round"/>'
    )


def build_svg(color: str, state: str) -> str:
    edge = darken(color, 0.78)
    mouth_color = darken(color, 0.45)
    blink = state == "blink"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 260" width="240" height="260">
  <ellipse cx="120" cy="236" rx="72" ry="14" fill="rgba(0,0,0,0.12)"/>
  <line x1="120" y1="30" x2="120" y2="48" stroke="{edge}" stroke-width="5" stroke-linecap="round"/>
  <circle cx="120" cy="24" r="9" fill="{edge}"/>
  <ellipse cx="120" cy="142" rx="95" ry="104" fill="{color}" stroke="{edge}" stroke-width="5"/>
  <circle cx="72" cy="166" r="12" fill="#ff9db0" opacity="0.55"/>
  <circle cx="168" cy="166" r="12" fill="#ff9db0" opacity="0.55"/>
  {eye(86, blink)}
  {eye(154, blink)}
  {mouth(state, mouth_color)}
</svg>
"""


def write_sprites() -> None:
    for ch in CHARACTERS:
        out_dir = os.path.join(ASSET_ROOT, ch["id"])
        os.makedirs(out_dir, exist_ok=True)
        for state in STATES:
            path = os.path.join(out_dir, f"{state}.svg")
            with open(path, "w", encoding="utf-8") as f:
                f.write(build_svg(ch["color"], state))
        print(f"[ok] {ch['id']}: {len(STATES)} sprites")


def write_characters_js() -> None:
    """앱이 fetch 없이 바로 읽는 전역 설정 파일. (file:// 에서도 동작)"""
    entries = []
    for ch in CHARACTERS:
        base = f"assets/characters/{ch['id']}"
        entries.append(
            "    {\n"
            f'      id: "{ch["id"]}",\n'
            f'      name: "{ch["name"]}",\n'
            f'      color: "{ch["color"]}",\n'
            "      sprites: {\n"
            f'        idle: "{base}/idle.svg",\n'
            f'        blink: "{base}/blink.svg",\n'
            f'        talk: ["{base}/talk1.svg", "{base}/talk2.svg"]\n'
            "      }\n"
            "    }"
        )
    body = ",\n".join(entries)
    content = (
        "// 자동 생성됨: display/tools/gen_placeholder_sprites.py\n"
        "// 캐릭터를 추가/교체하려면 이 파일을 직접 편집하거나 생성기를 다시 실행하세요.\n"
        "window.CHARACTERS = {\n"
        "  characters: [\n"
        f"{body}\n"
        "  ]\n"
        "};\n"
    )
    with open(os.path.join(DISPLAY_DIR, "characters.js"), "w", encoding="utf-8") as f:
        f.write(content)
    print("[ok] characters.js")


if __name__ == "__main__":
    write_sprites()
    write_characters_js()
    print("완료. display/index.html 을 브라우저로 열어 확인하세요.")
