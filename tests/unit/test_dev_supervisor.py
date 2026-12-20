import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _children_of(pid: int) -> list[int]:
    result = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False)
    return [int(line) for line in result.stdout.split() if line.strip().isdigit()]


def test_supervise_terminates_all_children_on_sigterm() -> None:
    driver = """
import sys
sys.path.insert(0, 'scripts')
from dev import supervise
sys.exit(supervise([['sleep', '300'], ['sleep', '300']], ['a', 'b'], [None, None]))
"""
    process = subprocess.Popen([sys.executable, "-c", driver], cwd=ROOT)
    try:
        deadline = time.monotonic() + 5
        children: list[int] = []
        while time.monotonic() < deadline:
            children = _children_of(process.pid)
            if len(children) == 2:
                break
            time.sleep(0.05)
        assert len(children) == 2, "supervisor must spawn both children"

        process.send_signal(signal.SIGTERM)
        process.wait(timeout=5)

        survivors = []
        for child in children:
            probe = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(child)],
                capture_output=True,
                text=True,
                check=False,
            )
            state = probe.stdout.strip()
            if state and not state.startswith("Z"):
                survivors.append((child, state))
        assert survivors == [], f"children still alive after teardown: {survivors}"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        subprocess.run(["pkill", "-f", "sleep 300"], check=False)


def test_supervise_tears_down_siblings_when_one_child_exits() -> None:
    driver = """
import sys
sys.path.insert(0, 'scripts')
from dev import supervise
sys.exit(supervise([['sleep', '0.2'], ['sleep', '300']], ['short', 'long'], [None, None]))
"""
    process = subprocess.Popen([sys.executable, "-c", driver], cwd=ROOT)
    try:
        process.wait(timeout=10)
        assert process.returncode == 0
        orphans = subprocess.run(
            ["pgrep", "-f", "sleep 300"], capture_output=True, text=True, check=False
        )
        assert orphans.stdout.strip() == "", "long child must not survive its sibling"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        subprocess.run(["pkill", "-f", "sleep 300"], check=False)
