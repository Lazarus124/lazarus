"""Cierre de procesos: sin huérfanos al cerrar Lazarus."""
import subprocess
import sys
import time

import pytest

from lazarus import lifecycle

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
# Proceso que lanza un hijo y espera: el árbol completo debe terminar.
PARENT = [sys.executable, "-c",
          "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
          " time.sleep(60)"]


def alive(pid: int) -> bool:
    try:
        import os
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # zombi = ya terminó
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return True


def test_run_returns_output_like_subprocess_run():
    r = lifecycle.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], input="hola",
                      capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "HOLA" and not lifecycle.children()


@pytest.mark.skipif(sys.platform == "win32", reason="usa /proc")
def test_timeout_kills_the_whole_tree():
    with pytest.raises(subprocess.TimeoutExpired):
        lifecycle.run(PARENT + ["x"], capture_output=True, text=True, timeout=1.5)
    time.sleep(0.5)
    out = subprocess.run(["pgrep", "-f", "time.sleep\\(60\\)"], capture_output=True, text=True).stdout.split()
    assert not [p for p in out if alive(int(p))]


def test_kill_children_on_close():
    proc = lifecycle.popen(SLEEP)
    assert lifecycle.busy()
    assert lifecycle.kill_children() == 1
    proc.wait(timeout=5)
    assert proc.poll() is not None and not lifecycle.children()


def test_watchdog_closes_when_no_tabs_and_no_tasks(monkeypatch):
    monkeypatch.setattr(lifecycle, "_watchdog", None)
    closed = []
    sessions = iter([1, 0, 0, 0, 0, 0])
    lifecycle.register_busy(lambda: False)
    t = lifecycle.start_watchdog(idle_minutes=0.0005, interval=0.02, sessions_fn=lambda: next(sessions, 0),
                                 shutdown_fn=lambda reason, delay: closed.append(reason))
    t.join(timeout=3)
    assert closed == ["sin pestañas abiertas"]


def test_watchdog_waits_while_work_is_running(monkeypatch):
    monkeypatch.setattr(lifecycle, "_watchdog", None)
    monkeypatch.setattr(lifecycle, "_busy_checks", [lambda: True])
    closed = []
    t = lifecycle.start_watchdog(idle_minutes=0.0005, interval=0.02, sessions_fn=lambda: 0,
                                 shutdown_fn=lambda reason, delay: closed.append(reason))
    time.sleep(0.3)
    assert t.is_alive() and not closed
    monkeypatch.setattr(lifecycle, "_busy_checks", [])
    t.join(timeout=3)
    assert closed


def test_shutdown_kills_children_and_exits(monkeypatch, tmp_path):
    monkeypatch.setattr(lifecycle, "_closing", type(lifecycle._closing)())
    monkeypatch.setenv("LAZARUS_DATA_DIR", str(tmp_path))
    import os
    (tmp_path / "launcher.port").write_text(f"8501 {os.getpid()} 0.10.0")
    proc = lifecycle.popen(SLEEP)
    exited = []
    lifecycle.shutdown("prueba", delay=0, exit_fn=exited.append)
    for _ in range(100):
        if exited:
            break
        time.sleep(0.05)
    assert exited == [0] and proc.poll() is not None and not (tmp_path / "launcher.port").exists()
