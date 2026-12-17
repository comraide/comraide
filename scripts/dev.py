"""Run bot, web API and frontend dev server in parallel for local development.

Ctrl+C stops all three; if any process exits, the rest are shut down too.
Requires: make setup, local PostgreSQL, configured .env.
"""

import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "bin" / "python"
VITE = ROOT / "frontend" / "node_modules" / ".bin" / "vite"


def terminate_all(children: list[subprocess.Popen[bytes]]) -> None:
    for child in children:
        if child.poll() is None:
            child.terminate()
    deadline = time.monotonic() + 5
    for child in children:
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
    for child in children:
        if child.poll() is None:
            child.kill()


def supervise(commands: list[list[str]], labels: list[str]) -> int:
    children: list[subprocess.Popen[bytes]] = []
    for command, label in zip(commands, labels, strict=True):
        children.append(
            subprocess.Popen(command, cwd=ROOT if label != "vite" else ROOT / "frontend")
        )

    stop_requested = False

    def handle_signal(signum: int, frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    exit_code = 0
    while not stop_requested:
        for child, label in zip(children, labels, strict=True):
            status = child.poll()
            if status is not None:
                print(f"{label} exited with status {status}; shutting down the rest")
                exit_code = status if status >= 0 else 1
                stop_requested = True
                break
        else:
            time.sleep(0.2)

    terminate_all(children)
    return exit_code


def main() -> int:
    if not PYTHON.is_file():
        print("error: virtualenv not found; run 'make setup' first", file=sys.stderr)
        return 1

    print("applying migrations...")
    alembic = ROOT / ".venv" / "bin" / "alembic"
    migration = subprocess.run([str(alembic), "upgrade", "head"], cwd=ROOT, check=False)
    if migration.returncode != 0:
        print("error: migrations failed", file=sys.stderr)
        return 1

    if not VITE.is_file():
        print("installing frontend dependencies...")
        install = subprocess.run(
            ["npm", "ci", "--ignore-scripts"], cwd=ROOT / "frontend", check=False
        )
        if install.returncode != 0:
            print("error: npm ci failed", file=sys.stderr)
            return 1

    commands = [
        [str(PYTHON), "-m", "journal_bot"],
        [str(PYTHON), "-m", "journal_bot.interfaces.web"],
        [str(VITE)],
    ]
    labels = ["bot", "web", "vite"]
    print("---")
    print("bot polling, web API on http://127.0.0.1:8000, frontend on http://localhost:5173")
    print("open http://localhost:5173 in the browser; Ctrl+C stops everything")
    return supervise(commands, labels)


if __name__ == "__main__":
    sys.exit(main())
