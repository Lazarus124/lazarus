"""Ciclo de vida del proceso: procesos hijos, cierre ordenado y cierre automático.

Problema que resuelve: al cerrar la pestaña del navegador, el servidor de Lazarus (python/pythonw)
y los `claude` que estaba ejecutando seguían vivos. Quedaban procesos huérfanos que bloqueaban
la reinstalación.

- Cada proceso que lanza Lazarus se registra y se termina (con todo su árbol) al cerrar.
- «Cerrar Lazarus» en el menú cierra todo de forma ordenada.
- Instalado con el lanzador, Lazarus se cierra solo cuando no queda ninguna pestaña abierta
  ni tareas en curso durante unos minutos.
"""
from __future__ import annotations

import atexit
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_children: set[subprocess.Popen] = set()
_busy_checks: list = []  # funciones que devuelven True si hay trabajo en curso
_closing = threading.Event()
_watchdog: threading.Thread | None = None
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


# ------------------------------------------------------------------ procesos hijos
def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            # /T: también los procesos que lanzó (claude.exe puede abrir otros).
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           **NO_WINDOW)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, AttributeError):
                proc.kill()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def popen(cmd, **kw) -> subprocess.Popen:
    """Popen registrado: el proceso (y sus hijos) se terminan cuando Lazarus se cierra."""
    if os.name != "nt":
        kw.setdefault("start_new_session", True)  # grupo propio: se puede terminar el árbol completo
    proc = subprocess.Popen(cmd, **kw)
    with _lock:
        _children.add(proc)
    return proc


def forget(proc: subprocess.Popen) -> None:
    with _lock:
        _children.discard(proc)


def run(cmd, input=None, capture_output=False, timeout=None, **kw) -> subprocess.CompletedProcess:
    """Igual que subprocess.run, pero el proceso queda registrado y, si vence el tiempo,
    se termina con todo su árbol (subprocess.run solo mata al proceso principal)."""
    if capture_output:
        kw["stdout"] = kw["stderr"] = subprocess.PIPE
    if input is not None:
        kw["stdin"] = subprocess.PIPE
    proc = popen(cmd, **kw)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, err = proc.communicate()
        raise subprocess.TimeoutExpired(cmd, timeout, out, err) from None
    except BaseException:
        _kill_tree(proc)
        raise
    finally:
        forget(proc)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def children() -> list[subprocess.Popen]:
    with _lock:
        return [p for p in _children if p.poll() is None]


def kill_children() -> int:
    """Termina todos los procesos registrados que sigan vivos. Devuelve cuántos había."""
    alive = children()
    for proc in alive:
        _kill_tree(proc)
    with _lock:
        _children.clear()
    return len(alive)


atexit.register(kill_children)


# ------------------------------------------------------------------ cierre
def register_busy(check) -> None:
    """Registra una función que indica si hay tareas en curso (no se cierra solo en ese caso)."""
    _busy_checks.append(check)


def busy() -> bool:
    for check in list(_busy_checks):
        try:
            if check():
                return True
        except Exception:  # noqa: BLE001
            continue
    return bool(children())


def port_file() -> Path:
    return Path(os.getenv("LAZARUS_DATA_DIR") or Path.home() / ".lazarus") / "launcher.port"


def shutdown(reason: str = "usuario", delay: float = 1.0, exit_fn=os._exit) -> None:
    """Cierra Lazarus: termina procesos hijos y el servidor. Se ejecuta en segundo plano
    para que la página alcance a mostrar el aviso de cierre."""
    if _closing.is_set():
        return
    _closing.set()

    def _go():
        time.sleep(delay)
        print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} cierre de Lazarus ({reason})", flush=True)
        kill_children()
        try:
            pf = port_file()
            if pf.exists() and pf.read_text().split()[1:2] == [str(os.getpid())]:
                pf.unlink()
        except (OSError, IndexError):
            pass
        exit_fn(0)

    threading.Thread(target=_go, name="lazarus-shutdown", daemon=True).start()


def closing() -> bool:
    return _closing.is_set()


def browser_sessions() -> int | None:
    """Pestañas conectadas al servidor de Streamlit (None si no se puede saber)."""
    try:
        from streamlit.runtime import Runtime
        if not Runtime.exists():
            return None
        return Runtime.instance()._session_mgr.num_active_sessions()
    except Exception:  # noqa: BLE001 - API interna de Streamlit: si cambia, no se cierra solo
        return None


def watchdog_running() -> bool:
    return _watchdog is not None and _watchdog.is_alive()


def start_watchdog(idle_minutes: float = 3, interval: float = 15, sessions_fn=browser_sessions,
                   shutdown_fn=shutdown) -> threading.Thread | None:
    """Cierra Lazarus cuando no hay pestañas abiertas ni tareas en curso durante idle_minutes."""
    global _watchdog
    if _watchdog is not None or idle_minutes <= 0:
        return _watchdog

    def _loop():
        idle_since = None
        while not _closing.is_set():
            time.sleep(interval)
            n = sessions_fn()
            if n is None or n > 0 or busy():
                idle_since = None
                continue
            idle_since = idle_since or time.monotonic()
            if time.monotonic() - idle_since >= idle_minutes * 60:
                shutdown_fn("sin pestañas abiertas", 0)
                return

    _watchdog = threading.Thread(target=_loop, name="lazarus-watchdog", daemon=True)
    _watchdog.start()
    return _watchdog


def install_signal_handlers() -> None:
    """Ctrl+C o una señal de cierre también terminan los procesos hijos."""
    def _handler(signum, frame):
        kill_children()
        sys.exit(0)

    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):  # solo se puede desde el hilo principal
                pass
