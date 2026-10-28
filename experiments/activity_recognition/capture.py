"""영상 전용 수집과 사람이 입력하는 두 종류 라벨. 오디오/모델 라벨은 사용하지 않는다."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time
import uuid

from .data import sha256
from .schema import STATES, SCENARIOS


def open_camera(index: int):
    import cv2
    return cv2.VideoCapture(index, cv2.CAP_DSHOW)


def save_manifest(path: Path, doc: dict) -> None:
    """프로세스 중단 때도 직전 저장본을 보존하는 원자적 교체."""
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)


def collect(output: Path, *, participant: str, duration_s: float = 120, interval_s: float = 2,
            camera_index: int = 0, preview: bool = True) -> Path:
    """W/R=실제 활동 자가보고, U=미확인, 1~8=상황, Q=종료. 미입력은 null이다."""
    import cv2
    if not participant.strip() or any(not math.isfinite(v) or v <= 0 for v in (duration_s,interval_s)):
        raise ValueError('participant and positive duration/interval required')
    output.mkdir(parents=True,exist_ok=False)
    camera = open_camera(camera_index)
    session = dict(participant_id=participant, session_id=uuid.uuid4().hex[:12],
                   recording_id=uuid.uuid4().hex, split='pilot', frames=[], events=[])
    doc = dict(schema_version=1, created_at=datetime.now(timezone.utc).isoformat(),
               capture_interval_s=interval_s, sessions=[session], collection='webcam_image_sequence')
    path = output/'manifest.json'
    actual, scenario = None, 'unspecified'
    try:
        if not camera.isOpened():
            raise RuntimeError('camera unavailable; no data collected')
        started, due = time.monotonic(), 0.0
        failures = 0
        while time.monotonic()-started < duration_s:
            ok, image = camera.read()
            t = time.monotonic()-started
            if not ok or image is None:
                failures += 1
                if failures >= 10:
                    raise RuntimeError('camera read failed repeatedly')
                time.sleep(.05)
                continue
            failures = 0
            if t >= due:
                name = f'frame_{len(session["frames"]):06d}.jpg'
                if not cv2.imwrite(str(output/name),image):
                    raise OSError('image write failed')
                session['frames'].append(dict(timestamp=round(t,6),path=name,sha256=sha256(output/name),
                    actual=actual, participant_confirmed=actual is not None,
                    visual_label=None, scenario=scenario))
                due += interval_s
                if due <= t:
                    due = t+interval_s
                save_manifest(path,doc)
            if preview:
                display = image.copy()
                cv2.putText(display,f'{t:.1f}s actual={actual or "UNLABELED"} scenario={scenario}',(12,30),
                            cv2.FONT_HERSHEY_SIMPLEX,.6,(0,255,255),2)
                cv2.putText(display,'W work / R rest / U unconfirmed / 1-8 scenario / Q quit',(12,60),
                            cv2.FONT_HERSHEY_SIMPLEX,.5,(0,255,255),1)
                cv2.imshow('MindMate research capture',display)
                key = cv2.waitKey(1) & 0xff
                if key in (ord('q'),27):
                    break
                if key in (ord('w'),ord('r'),ord('u')):
                    actual = {ord('w'):'WORKING',ord('r'):'RESTING',ord('u'):None}[key]
                    session['events'].append(dict(timestamp=t,actual=actual,source='participant_key'))
                if ord('1') <= key <= ord('8'):
                    scenario = SCENARIOS[key-ord('1')]
            else:
                time.sleep(.01)
    finally:
        camera.release()
        if preview:
            cv2.destroyAllWindows()
        if session['frames']:
            save_manifest(path,doc)
    return path


def annotate(doc: dict, session_id: str, start: float, end: float, *, actual: str | None = None,
             participant_confirmed: bool = False, visual_label: str | None = None,
             annotator: str | None = None, scenario: str | None = None) -> None:
    """[start,end) 구간 수정. 실제 활동 확인과 영상 판독 가능성은 독립이다."""
    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
        raise ValueError('invalid annotation interval')
    if actual is not None and (actual not in STATES[:2] or participant_confirmed is not True):
        raise ValueError('actual requires participant confirmation')
    if visual_label is not None and (visual_label not in STATES or not annotator or not annotator.strip()):
        raise ValueError('visual_label requires human annotator')
    if scenario is not None and scenario not in SCENARIOS:
        raise ValueError('invalid scenario')
    selected = [f for s in doc['sessions'] if s['session_id']==session_id
                for f in s['frames'] if start <= f['timestamp'] < end]
    if not selected or all(v is None for v in (actual,visual_label,scenario)):
        raise ValueError('no matching frames or no annotation supplied')
    for frame in selected:
        if actual is not None:
            frame.update(actual=actual,participant_confirmed=True,label_source='participant_review')
        if visual_label is not None:
            frame.update(visual_label=visual_label,visual_annotator=annotator)
        if scenario is not None:
            frame['scenario'] = scenario


def merge_manifests(paths: list[Path], output: Path) -> dict:
    """상위 data 폴더에서 세션을 합친 뒤 참가자별 분할할 수 있게 경로를 재배치한다."""
    from .data import load_manifest
    if output.exists():
        raise FileExistsError(output)
    combined=dict(schema_version=1,sessions=[])
    for path in paths:
        doc=load_manifest(path)
        for session in doc['sessions']:
            if session.get('video'):
                video=(path.parent/session['video']).resolve()
                if not video.is_relative_to(output.parent.resolve()) or not video.is_file():
                    raise ValueError('merged video path must exist inside dataset directory')
                session['video']=video.relative_to(output.parent.resolve()).as_posix()
            for frame in session['frames']:
                image=Path(frame.pop('_path'))
                if not image.is_relative_to(output.parent.resolve()):
                    raise ValueError('merged manifest must be above all image paths')
                frame['path']=image.relative_to(output.parent.resolve()).as_posix()
            combined['sessions'].append(session)
    # 유효하지 않은 병합 파일은 남기지 않는다.
    try:
        save_manifest(output,combined)
        load_manifest(output)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return combined


def review(path: Path, *, annotator: str) -> None:
    """실제 활동 정답/모델 출력을 숨기고 영상 판독 라벨만 별도로 검토한다."""
    import cv2
    from .data import load_manifest
    load_manifest(path)
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    frames = [f for s in doc['sessions'] for f in s['frames']]
    i = 0
    try:
        while i < len(frames):
            frame = frames[i]
            image = cv2.imread(str(path.parent/frame['path']))
            if image is None:
                raise OSError('cannot read image')
            cv2.putText(image,f'{i+1}/{len(frames)} W/R/U = visual label; N/P = navigate; Q = quit',
                        (10,25),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,255,255),1)
            cv2.imshow('Visual evidence review (truth hidden)',image)
            key = cv2.waitKey(0) & 0xff
            if key in (ord('q'),27):
                break
            if key in (ord('w'),ord('r'),ord('u')):
                frame.update(visual_label={ord('w'):'WORKING',ord('r'):'RESTING',ord('u'):'UNCERTAIN'}[key],
                             visual_annotator=annotator)
                save_manifest(path,doc)
                i += 1
            elif key == ord('n'):
                i += 1
            elif key == ord('p'):
                i = max(0,i-1)
    finally:
        cv2.destroyAllWindows()
