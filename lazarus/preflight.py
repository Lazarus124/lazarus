"""Verifica que el equipo tiene lo necesario para usar Claude desde Lazarus.

Lo usa el instalador al terminar (y se puede correr a mano):
    python -m lazarus.preflight

Códigos de salida: 0 listo · 10 falta Claude Code · 11 versión antigua · 12 sin sesión · 13 no se pudo verificar.
No consume el plan de Claude: solo usa `claude --version` y `claude auth status`.
"""
from __future__ import annotations

import re
import sys

from .claude_client import auth_status, health

# `claude auth status --json` (que Lazarus usa para la sesión) existe desde Claude Code 2.1.41.
MIN_VERSION = (2, 1, 41)
INSTALL_HELP = ("Instala Claude Code desde PowerShell con: irm https://claude.ai/install.ps1 | iex  "
                "(más información: https://code.claude.com/docs/en/setup)")
READY, MISSING, OLD, NO_LOGIN, UNKNOWN = 0, 10, 11, 12, 13


def parse_version(text: str | None) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def check(binary: str = "claude", health_fn=health, auth_fn=auth_status) -> dict:
    """Devuelve {code, ok, lines}: un diagnóstico en palabras simples."""
    h = health_fn(binary)
    if not h.get("path"):
        return {"code": MISSING, "ok": False,
                "lines": ["No se encontró Claude Code en este equipo.", INSTALL_HELP]}
    lines = [f"Claude Code encontrado en {h['path']}."]
    if not h.get("ok"):
        return {"code": UNKNOWN, "ok": False,
                "lines": lines + [f"No respondió al pedir la versión: {h.get('error') or 'sin detalle'}."]}
    version = parse_version(h.get("version"))
    lines.append(f"Versión: {h.get('version') or 'desconocida'}.")
    if h.get("warning"):
        lines.append(h["warning"])
    if version and version < MIN_VERSION:
        need = ".".join(map(str, MIN_VERSION))
        return {"code": OLD, "ok": False,
                "lines": lines + [f"Lazarus necesita la versión {need} o posterior. Actualiza con: claude update"]}
    a = auth_fn(binary)
    if not a.get("supported", True):
        return {"code": UNKNOWN, "ok": False, "lines": lines + [a.get("detail") or "No se pudo leer la sesión."]}
    if not a.get("logged_in"):
        return {"code": NO_LOGIN, "ok": False,
                "lines": lines + ["Claude Code está instalado, pero no hay una sesión iniciada. "
                                  "Al abrir Lazarus usa «Iniciar sesión en Claude» (necesitas un plan Pro, Max, "
                                  "Team o Enterprise)."]}
    who = f" como {a['email']}" if a.get("email") else ""
    return {"code": READY, "ok": True, "lines": lines + [f"Sesión de Claude iniciada{who}. Todo listo."]}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    result = check(argv[0] if argv else "claude")
    print("\n".join(result["lines"]), flush=True)
    return result["code"]


if __name__ == "__main__":
    sys.exit(main())
