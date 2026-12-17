"""Build the notebook ZIP from a fixed source list, never from a working tree glob."""
from __future__ import annotations

import ast
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "outputs" / "t137" / "MindMate-Notebook.zip"
FOLDER = "MindMateProduct"
STUDIO_FOLDER = "MindMateStudio"
STUDIO_FILES = tuple("mindmate_app/" + name for name in (
    "studio.py", "rehearsal.py", "rehearsal_schedule.py", "Studio.cmd",
    "web/studio.html", "web/studio.js", "web/studio.css"))
PROFILE = "settings/assistant_profile.pi.json"
# Reviewed factory preset only. A changed local preset may contain personal data.
PROFILE_SHA256 = "7ca9417cd264e0e4d9b11bf46d44fd845164521f73681838bb0d57332353a2b5"
FILES = (
    *(f"mindmate_app/{name}" for name in (
        "__init__.py", "app.py", "camera.py", "configuration.py", "conversation.py",
        "launch.py", "setup_demo.py", "wake_console.py", "Start.cmd", "Setup.cmd", "README.md",
        "web/index.html", "web/app.js", "web/style.css", "web/lake.svg", "web/icon.svg",
    )),
    *(f"src/{module}.py" for module in (
        "__init__", "audio/__init__", "audio/contracts", "audio/device_resolver",
        "audio/sounddevice_io", "audio/voice_ending", "avatar_client", "config", "console_input",
        "console_session", "document_numbers", "document_search", "gesture_input", "korean_numbers", "memory_server_client",
        "pi_scene", "pi_settings", "realtime_client", "reply_language", "session_prompt",
        "spoken_response", "tools", "tts_client", "ui_bridge", "usage_recorder", "web_query",
        "wakeword/__init__", "wakeword/factory", "wakeword/sherpa_detector", "wakeword/phrases",
    )),
    *(f"gesture/{module}.py" for module in (
        "__init__", "gestures/__init__", "gestures/stop_sign", "landmark_processor",
        "scene_presence", "stability", "worker",
    )),
    *(f"proactive/{module}.py" for module in (
        "__init__", "client", "intent_protocol", "opener", "pi_judgement", "pi_runtime",
        "playback", "policy", "runtime", "ysi_intent", "ysi_score",
    )),
    *(f"raspberry_pi/kiosk/display/assets/characters/study/{frame}.svg"
      for frame in ("idle", "blink", "talk1", "talk2")),
    PROFILE,
)


def _public_prompt(source: str) -> str:
    """Drop the private owner's script and its guard in the ZIP copy only."""
    marker = "_OWNER_PRESENTATION_INSTRUCTIONS"
    if marker not in source:
        return source
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    for node in ast.walk(tree):
        declaration = isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == marker for t in node.targets
        )
        guard = (isinstance(node, ast.If) and not node.orelse and len(node.body) == 1
                 and ast.unparse(node.body[0]) == f"sections.append({marker})")
        if not (declaration or guard):
            continue
        for index in range(node.lineno - 1, node.end_lineno):
            lines[index] = "\n"
    result = "".join(lines)
    if marker in result:
        raise ValueError("Check the owner-specific branch in src/session_prompt.py")
    return result


def _source(root: Path, name: str) -> bytes:
    path = root / name
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected a regular source file: {name}")
    source = path.read_text(encoding="utf-8-sig")
    if name == PROFILE and hashlib.sha256(source.encode()).hexdigest() != PROFILE_SHA256:
        raise ValueError("Check the factory profile before packaging it")
    if name == "src/session_prompt.py":
        source = _public_prompt(source)
    elif name == "gesture/scene_presence.py":
        # The webcam worker is a standalone child process. Resolve its person
        # counter weights from the existing laptop install, without bundling them.
        default = "root=Path(__file__).parent / 'models'"
        if source.count(default) != 1 or source.count("from pathlib import Path") != 1:
            raise ValueError("Check the person counter's model directory")
        source = source.replace("from pathlib import Path", "import os\nfrom pathlib import Path")
        source = source.replace(default, "root=Path(os.environ.get('MINDMATE_HOST_ROOT') or "
                                "Path(__file__).resolve().parents[1]) / 'gesture/models'")
    if re.search(r"sk-[\w-]{24,}|-----BEGIN [\w ]*PRIVATE KEY-----|"
                 r"(?i:[A-Z]:[\\/]Users[\\/][^\\/\s]+[\\/])", source):
        raise ValueError(f"Check private data before packaging {name}")
    if name.endswith(".py"):
        compile(source, name, "exec")
    if name.endswith(".cmd"):
        source = source.replace("\n", "\r\n")
    return source.encode()


def _smoke_test(data: bytes, folder: str = FOLDER) -> None:
    """Check the extracted modules in a fresh interpreter without host secrets."""
    with tempfile.TemporaryDirectory() as directory:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(directory)
        runtime_env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
                       if k in os.environ}
        runtime_env.update(HOME=directory, USERPROFILE=directory, LOCALAPPDATA=directory,
                           MINDMATE_HOST_ROOT=directory)
        subprocess.run([sys.executable, "-I", "-B", "-c", """
import importlib
import sys
from pathlib import Path

def no_connection(event, args):
    if event == 'socket.connect':
        raise RuntimeError('Unexpected network request on import')

sys.addaudithook(no_connection)
root = Path.cwd().resolve()
sys.path.insert(0, str(root))
for name in ('mindmate_app.app', 'mindmate_app.camera', 'mindmate_app.configuration',
             'mindmate_app.conversation', 'mindmate_app.launch', 'mindmate_app.setup_demo',
             'gesture.worker', 'proactive.pi_runtime',
             'console_session', 'tools', 'web_query', 'audio.voice_ending', 'wakeword.sherpa_detector'):
    module = importlib.import_module(name)
    if not Path(module.__file__).resolve().is_relative_to(root):
        raise ImportError('Expected the bundled copy of ' + name)
from mindmate_app.app import WEB, TYPES
if (WEB / 'studio.html').exists():
    from mindmate_app.studio import StudioWindow, studio_page
    assert b'studio.js' in studio_page() and StudioWindow().studio
for filename in TYPES:
    if not (WEB / filename).read_bytes().strip():
        raise ValueError('Empty product resource: ' + filename)
"""], cwd=Path(directory) / folder, env=runtime_env, timeout=30, check=True,
            stdin=subprocess.DEVNULL)


def build(root: Path = ROOT, output: Path = OUTPUT, *, check_imports: bool = False,
          studio: bool = False) -> str:
    """Return the SHA-256 of a complete archive. Never replace it on partial failure."""
    root = root.resolve(strict=True)
    folder = STUDIO_FOLDER if studio else FOLDER
    if studio and output == OUTPUT:
        raise ValueError("Choose a separate studio ZIP destination")
    if output.suffix.lower() != ".zip":
        raise ValueError("Expected a ZIP destination")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        def add(name: str, content: bytes) -> None:
            # Use a fixed timestamp so two builds with identical input are identical.
            entry = zipfile.ZipInfo(f"{folder}/{name}")
            archive.writestr(entry, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

        for name in FILES + (STUDIO_FILES if studio else ()):
            add(name, _source(root, name))
        for name in (("Studio.cmd", "Setup.cmd") if studio else ("Start.cmd", "Setup.cmd")):
            add(name, f'@echo off\r\n"%~dp0mindmate_app\\{name}"\r\n'.encode("ascii"))

    archive_bytes = stream.getvalue()
    if check_imports:
        _smoke_test(archive_bytes, folder)
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(archive_bytes)
        temp_path.replace(output)
    finally:
        temp_path.unlink(missing_ok=True)
    return hashlib.sha256(archive_bytes).hexdigest()


if __name__ == "__main__":
    digest = build(check_imports=True)
    print(f"{OUTPUT} ({OUTPUT.stat().st_size} bytes)\nSHA-256 {digest}")
