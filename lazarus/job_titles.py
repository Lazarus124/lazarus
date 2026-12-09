"""Expansión de términos de búsqueda: puestos relacionados (mapa curado, sin IA).

Dado un término como "SOC", devuelve también puestos equivalentes o muy relacionados
("security analyst", "analista de seguridad", …) para no perder vacantes válidas que el
portal no indexa bajo la sigla exacta. Bilingüe (español/inglés), enfocado en IT, cloud,
seguridad y soporte, con algunos grupos generales.

Es deterministo y gratis. La expansión con IA (opcional) se suma a esto, no lo reemplaza.
"""
from __future__ import annotations

import re
import unicodedata

# Grupos de puestos relacionados. Cada miembro de un grupo expande a los demás.
# El ORDEN importa: los primeros de cada lista son los más representativos y se eligen primero.
# Escribir los términos en minúsculas y sin tildes (el emparejamiento normaliza ambos lados).
GROUPS: list[list[str]] = [
    ["security analyst", "analista de seguridad", "soc analyst", "analista soc", "soc",
     "security operations center", "analista de ciberseguridad", "blue team"],
    ["security engineer", "ingeniero de seguridad", "ciberseguridad", "cybersecurity",
     "cyber security", "seguridad informatica", "security specialist"],
    ["penetration tester", "pentester", "ethical hacker", "red team", "analista de vulnerabilidades",
     "offensive security"],
    ["devops engineer", "devops", "sre", "site reliability engineer", "ingeniero devops",
     "platform engineer", "ingeniero de plataforma"],
    ["cloud engineer", "ingeniero cloud", "ingeniero de nube", "cloud architect", "arquitecto cloud",
     "solutions architect", "arquitecto de soluciones", "aws engineer", "cloud specialist"],
    ["system administrator", "administrador de sistemas", "sysadmin", "infrastructure engineer",
     "ingeniero de infraestructura", "administrador de infraestructura"],
    ["it support", "soporte tecnico", "soporte it", "help desk", "helpdesk", "mesa de ayuda",
     "service desk", "technical support", "it technician", "tecnico de soporte"],
    ["network engineer", "ingeniero de redes", "administrador de redes", "networking",
     "network administrator", "especialista en redes"],
    ["data analyst", "analista de datos", "data engineer", "ingeniero de datos", "analista de bi",
     "business intelligence"],
    ["frontend developer", "desarrollador frontend", "frontend", "front end", "react developer",
     "desarrollador front end"],
    ["backend developer", "desarrollador backend", "backend", "back end", "desarrollador back end"],
    ["full stack developer", "full stack", "fullstack", "desarrollador full stack", "desarrollador fullstack"],
    ["quality assurance", "qa", "qa engineer", "tester", "automation tester", "analista de calidad",
     "qa automation"],
    ["database administrator", "dba", "administrador de base de datos", "administrador de bases de datos"],
    ["project manager", "jefe de proyecto", "gerente de proyecto", "pmo", "scrum master",
     "project coordinator"],
]


def _norm(text: str) -> str:
    """Minúsculas, sin tildes, espacios colapsados."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", text.lower()).strip()


def _matches(term_norm: str, member: str) -> bool:
    """El término coincide con un miembro si es igual, o si el miembro aparece como
    secuencia de palabras completa dentro del término (o viceversa). Evita falsos
    positivos como 'java' dentro de 'javascript'."""
    if term_norm == member:
        return True
    pat_member = r"\b" + re.escape(member) + r"\b"
    pat_term = r"\b" + re.escape(term_norm) + r"\b"
    return bool(re.search(pat_member, term_norm) or re.search(pat_term, member))


def related(keyword: str, max_extra: int = 2) -> list[str]:
    """Devuelve hasta `max_extra` puestos relacionados al término (sin incluirlo).

    Preserva la forma original de los términos del grupo (como están escritos arriba).
    """
    term_norm = _norm(keyword)
    if not term_norm:
        return []
    out: list[str] = []
    seen = {term_norm}
    for group in GROUPS:
        if any(_matches(term_norm, m) for m in group):
            for member in group:
                if member not in seen:
                    seen.add(member)
                    out.append(member)
    return out[:max_extra]


def expand(keyword: str, max_terms: int = 3, extra: list[str] | None = None,
           use_curated: bool = True) -> list[str]:
    """Lista de términos a buscar: el original primero, luego relacionados (curados y/o de IA),
    sin duplicados y acotada a `max_terms` en total.

    `extra` son términos adicionales (p. ej. sugeridos por IA) que se suman a los curados.
    `use_curated=False` omite el mapa curado (solo original + `extra`).
    """
    keyword = keyword.strip()
    if not keyword:
        return []
    terms = [keyword]
    seen = {_norm(keyword)}

    def add(items):
        for t in items:
            t = t.strip()
            n = _norm(t)
            if t and n and n not in seen:
                seen.add(n)
                terms.append(t)

    if use_curated:
        add(related(keyword, max_extra=max_terms - 1))
    if extra:
        add(extra)
    return terms[:max_terms]
