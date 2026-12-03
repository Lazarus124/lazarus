"""Idiomas: los que pide una vacante y los que maneja la persona.

Sirve para el filtro «Idioma que pide el puesto»: oculta vacantes que exigen un idioma
(o un nivel) que la persona no tiene.
"""
from __future__ import annotations

import re

from .normalize import norm_text

LEVELS = ["none", "basic", "intermediate", "advanced", "native"]
LEVEL_LABELS = {"none": "No lo manejo", "basic": "Básico", "intermediate": "Intermedio",
                "advanced": "Avanzado", "native": "Nativo"}
NAMES = {"es": "Español", "en": "Inglés", "pt": "Portugués", "fr": "Francés", "de": "Alemán", "it": "Italiano"}
ALIASES = {
    "es": ("es", "espanol", "spanish", "castellano"), "en": ("en", "ingles", "english"),
    "pt": ("pt", "portugues", "portuguese", "portugues brasileno"), "fr": ("fr", "frances", "french"),
    "de": ("de", "aleman", "german"), "it": ("it", "italiano", "italian"),
}
LEVEL_WORDS = [
    ("native", ("nativo", "nativa", "native", "lengua materna", "materno", "bilingue", "bilingual", "c2")),
    ("advanced", ("avanzado", "avanzada", "advanced", "fluido", "fluida", "fluent", "proficient", "c1")),
    ("intermediate", ("intermedio", "intermedia", "intermediate", "conversacional", "conversational", "b1", "b2",
                      "upper", "medio")),
    ("basic", ("basico", "basica", "basic", "elemental", "a1", "a2", "inicial", "principiante")),
]


def code_of(name: str | None) -> str | None:
    text = norm_text(name or "").strip()
    if not text:
        return None
    first = re.split(r"[\s(,:/\-]+", text)[0]
    for code, aliases in ALIASES.items():
        if first in aliases or text in aliases:
            return code
    return first[:2] if re.fullmatch(r"[a-z]{2}", first) else None


def level_of(text: str | None) -> str:
    t = f" {norm_text(text or '')} "
    for level, words in LEVEL_WORDS:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", t) for w in words):
            return level
    return "unknown"


def clean_required(items) -> list[dict]:
    """Normaliza la lista que devuelve Claude: códigos ISO, niveles válidos y sin repetidos."""
    out: dict[str, dict] = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        code = code_of(item.get("language"))
        if not code:
            continue
        level = item.get("level") if item.get("level") in LEVELS + ["unknown"] else "unknown"
        mandatory = bool(item.get("mandatory", True))
        prev = out.get(code)
        if prev is None or rank(level) > rank(prev["level"]) or (mandatory and not prev["mandatory"]):
            out[code] = {"language": code, "level": level, "mandatory": mandatory or bool(prev and prev["mandatory"])}
    return list(out.values())


def from_cv(languages: list[str] | None) -> dict[str, str]:
    """Idiomas del perfil del CV («Inglés B2», «English - fluent») → {código: nivel}.
    Un idioma sin nivel se toma como intermedio, salvo el español, que se asume nativo (igual que si no figura)."""
    mine: dict[str, str] = {}
    for item in languages or []:
        code = code_of(item)
        if code:
            level = level_of(item)
            mine[code] = level if level != "unknown" else "native" if code == "es" else "intermediate"
    mine.setdefault("es", "native")
    return mine


def rank(level: str | None) -> int:
    if level == "unknown":
        return LEVELS.index("intermediate")  # sin nivel indicado: se asume intermedio
    return LEVELS.index(level) if level in LEVELS else 0


def missing(required: list[dict] | None, mine: dict[str, str]) -> list[dict]:
    """Idiomas obligatorios que la persona no cubre (falta el idioma o el nivel)."""
    gaps = []
    for req in required or []:
        if not req.get("mandatory", True):
            continue
        if rank(mine.get(req["language"], "none")) < rank(req.get("level")):
            gaps.append(req)
    return gaps


def describe(req: dict) -> str:
    name = NAMES.get(req["language"], req["language"].upper())
    level = req.get("level")
    return f"{name} {LEVEL_LABELS[level].lower()}" if level in LEVEL_LABELS else name
