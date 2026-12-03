"""Verificación de Claude Code que corre el instalador."""
from lazarus import preflight


def h(path="C:/x/claude.exe", ok=True, version="2.1.60 (Claude Code)"):
    return lambda binary: {"ok": ok, "path": path, "version": version, "warning": None, "error": None if ok else "boom"}


def a(logged=True, supported=True):
    return lambda binary: {"supported": supported, "logged_in": logged, "email": "x@y.com" if logged else None,
                           "detail": ""}


def test_codes():
    assert preflight.check(health_fn=h(path=None), auth_fn=a())["code"] == preflight.MISSING
    assert preflight.check(health_fn=h(ok=False), auth_fn=a())["code"] == preflight.UNKNOWN
    assert preflight.check(health_fn=h(version="2.0.67"), auth_fn=a())["code"] == preflight.OLD
    assert preflight.check(health_fn=h(), auth_fn=a(logged=False))["code"] == preflight.NO_LOGIN
    assert preflight.check(health_fn=h(), auth_fn=a(supported=False))["code"] == preflight.UNKNOWN
    ready = preflight.check(health_fn=h(), auth_fn=a())
    assert ready["ok"] and "x@y.com" in ready["lines"][-1]


def test_main_prints_diagnosis_and_returns_code(monkeypatch, capsys):
    real = preflight.check
    monkeypatch.setattr(preflight, "check", lambda binary: real(binary, health_fn=h(path=None), auth_fn=a()))
    assert preflight.main([]) == preflight.MISSING
    out = capsys.readouterr().out
    assert "No se encontró Claude Code" in out and "install.ps1" in out
