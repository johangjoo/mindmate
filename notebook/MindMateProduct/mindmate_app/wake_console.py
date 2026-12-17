"""Display the product recognizer's live JSONL events in a private Windows console."""
import ctypes
import json
import sys
import time


def _clean(value):
    return "".join(c for c in value if c.isprintable()).strip()


def display(source, console):
    console.write("확인 중에는 불러도 대화가 시작되지 않습니다.\n"
                  "창을 닫으면 호출 대기로 돌아갑니다.\n"
                  "음성과 인식 결과는 저장하지 않습니다.\n")
    console.flush()
    last = ""
    clear = ""
    missing = 0
    peak, quiet = -96, 0
    for line in source:
        try:
            event = json.loads(line.decode("utf-8"))
        except (UnicodeError, ValueError):
            continue
        stamp = time.strftime("%H:%M:%S")
        if isinstance(event, dict) and isinstance(event.get("wake"), str):
            last = ""
            peak, quiet = -96, 0
            console.write(f"{clear}{stamp} 호출어  {_clean(event['wake'])}\n")
            console.flush()
            continue
        if not isinstance(event, list) or len(event) != 5:
            continue
        level, text, matched, endpoint, dropped = event
        if (type(level) is not int or type(dropped) is not int or dropped < 0
                or not isinstance(text, str) or type(endpoint) is not bool
                or (matched is not None and not isinstance(matched, str))):
            continue
        text = _clean(text)
        candidate = _clean(matched or "")
        peak, quiet = max(peak, level), min(quiet, level)
        if dropped:
            missing += dropped
            console.write(f"{clear}{stamp} 입력 누락 +{dropped} (누계 {missing})\n")
        if candidate:
            console.write(f"{clear}{stamp} 일치  {text} → 후보 {candidate}\n")
        elif endpoint and (text or last):
            console.write(f"{clear}{stamp} 끝까지 불일치  {text or last}\n")
        elif endpoint and peak >= -45 and peak - quiet >= 8:
            # Empty endpoints also occur in silence. Only annotate a level rise.
            console.write(f"{clear}{stamp} 소리 감지 · 인식 글자 없음  최대 {peak} dBFS\n")
        elif text and text != last:
            console.write(f"{clear}{stamp} 중간  {text}\n")
        if endpoint or candidate:
            peak, quiet = -96, 0
        last = "" if endpoint or candidate else text or last
        meter = f"{stamp} 입력 {level:4} dBFS  누락 {missing}"
        # The meter's four Korean characters occupy two cells each.
        clear = "\r" + " " * (len(meter) + 4) + "\r"
        console.write("\r" + meter)
        console.flush()


if __name__ == "__main__" and sys.platform == "win32":
    # The parent redirects stdout and stderr to NUL. CONOUT$ targets only
    # the new console and Python's Windows console writer handles Unicode.
    with open("CONOUT$", "w", encoding="utf-8", buffering=1) as output:
        ctypes.windll.kernel32.SetConsoleTitleW("MindMate 호출어 확인")
        display(sys.stdin.buffer, output)
