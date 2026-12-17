"""MindMate for Windows. The test console and the Pi service remain independent."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The source tree is also the host on the development PC. A portable copy
# next to the existing laptop runtime can reuse its venv and local models.
if (ROOT.parent / '.venv/Scripts/python.exe').is_file() and not (ROOT / '.venv').is_dir():
    os.environ.setdefault('MINDMATE_HOST_ROOT', str(ROOT.parent))
HOST = Path(os.getenv('MINDMATE_HOST_ROOT') or ROOT).resolve()
STATE = Path(os.getenv('LOCALAPPDATA') or Path.home() / '.local/state') / 'MindMate' / 'Portable' / 'Product'
# Pi modules use absolute sibling imports, as in src/main.py.
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))
