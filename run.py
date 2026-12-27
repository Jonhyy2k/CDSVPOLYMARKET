"""Run this, type a Polymarket market, get the full report:  python run.py

Also works in one go:  python run.py <market address, ID or slug>
To confirm the markets waiting in registry.yaml, which the daily log needs:  python run.py confirm
Any Python can start it. It switches to the project's own Python, which has the packages.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OWN = HERE / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

if Path(sys.prefix).resolve() != HERE / ".venv":
    if not OWN.exists():
        sys.exit(f"The project's Python is missing. Set it up once, in {HERE}:\n  python -m venv .venv\n  {OWN} -m pip install -e .")
    try:
        sys.exit(subprocess.run([OWN, __file__, *sys.argv[1:]]).returncode)
    except KeyboardInterrupt:
        sys.exit(0)

from cdspoly.ask import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
