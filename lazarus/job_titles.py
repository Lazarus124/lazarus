"""Puestos relacionados: amplía el término de búsqueda y decide si un título es pertinente.

Ejemplo: «SOC» también busca «Security Analyst», «Analista SOC» y «Analista de Ciberseguridad».
Hay un diccionario local (sin consumo) y, opcionalmente, una sugerencia de Claude que se guarda.
"""
from __future__ import annotations

import re

from .normalize import norm_text

# Grupos de puestos equivalentes o muy cercanos. Cada término activa todo su grupo.
# Se escriben en minúsculas; se comparan sin acentos.
GROUPS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    # (disparadores, puestos relacionados)
    (("soc", "soc analyst", "analista soc", "security analyst", "analista de seguridad",
      "analista de ciberseguridad", "cybersecurity analyst", "blue team"),
     ("SOC Analyst", "Security Analyst", "Cybersecurity Analyst", "Analista SOC",
      "Analista de Ciberseguridad", "Analista de Seguridad Informática", "Information Security Analyst",
      "Security Operations Center")),
    (("ciberseguridad", "cybersecurity", "seguridad informatica", "infosec", "information security"),
     ("Cybersecurity Analyst", "Security Analyst", "Analista de Ciberseguridad", "Information Security",
      "Seguridad de la Información", "Security Engineer")),
    (("pentester", "pentesting", "ethical hacker", "red team", "penetration tester"),
     ("Penetration Tester", "Pentester", "Ethical Hacker", "Offensive Security", "Red Team")),
    (("devops", "sre", "site reliability", "platform engineer"),
     ("DevOps Engineer", "Site Reliability Engineer", "SRE", "Platform Engineer", "Ingeniero DevOps",
      "Cloud Engineer")),
    (("cloud", "nube", "aws", "azure", "gcp"),
     ("Cloud Engineer", "Cloud Support", "Ingeniero Cloud", "AWS Engineer", "Cloud Administrator",
      "Cloud Architect", "DevOps Engineer")),
    (("soporte", "support", "help desk", "helpdesk", "mesa de ayuda", "service desk"),
     ("Soporte Técnico", "Technical Support", "IT Support", "Help Desk", "Mesa de Ayuda", "Service Desk",
      "Analista de Soporte", "Desktop Support")),
    (("infraestructura", "infrastructure", "sysadmin", "administrador de sistemas", "system administrator"),
     ("Infrastructure Engineer", "System Administrator", "Administrador de Sistemas", "Sysadmin",
      "Analista de Infraestructura", "Ingeniero de Infraestructura")),
    (("redes", "networking", "network", "noc"),
     ("Network Engineer", "Ingeniero de Redes", "Analista de Redes", "NOC Analyst", "Network Administrator")),
    (("data analyst", "analista de datos", "bi", "business intelligence"),
     ("Data Analyst", "Analista de Datos", "BI Analyst", "Business Intelligence Analyst", "Analista BI")),
    (("data engineer", "ingeniero de datos"),
     ("Data Engineer", "Ingeniero de Datos", "ETL Developer", "Analytics Engineer")),
    (("qa", "tester", "quality assurance", "testing"),
     ("QA Analyst", "QA Engineer", "Tester", "Analista QA", "Quality Assurance", "Test Automation")),
    (("frontend", "front end", "front-end"),
     ("Frontend Developer", "Desarrollador Frontend", "React Developer", "Web Developer")),
    (("backend", "back end", "back-end"),
     ("Backend Developer", "Desarrollador Backend", "Software Engineer", "API Developer")),
    (("fullstack", "full stack", "full-stack"),
     ("Full Stack Developer", "Desarrollador Full Stack", "Software Engineer", "Web Developer")),
    (("project manager", "jefe de proyecto", "pm", "scrum master"),
     ("Project Manager", "Jefe de Proyecto", "Scrum Master", "Project Coordinator", "Delivery Manager")),
]

# Palabras que no definen el puesto: nivel, modalidad y conectores.
IGNORED = {"de", "del", "en", "y", "o", "a", "el", "la", "los", "las", "para", "con", "of", "and", "the", "for",
           "remote", "remoto", "hibrido", "presencial", "junior", "jr", "semi", "semisenior", "ssr", "senior", "sr",
           "mid", "lead", "trainee", "intern", "pasante", "practicante", "nivel", "level", "i", "ii", "iii",
           "part", "time", "full"}
# Traducciones de palabras sueltas para comparar títulos en español e inglés.
EQUIVALENT = {
    "analista": "analyst", "ingeniero": "engineer", "ingeniera": "engineer", "desarrollador": "developer",
    "desarrolladora": "developer", "soporte": "support", "seguridad": "security", "ciberseguridad": "cybersecurity",
    "redes": "network", "networking": "network", "nube": "cloud", "datos": "data",
    "administrador": "administrator", "administradora": "administrator", "arquitecto": "architect",
    "tecnico": "technical", "informatica": "it", "sistemas": "systems", "infraestructura": "infrastructure",
    "pruebas": "testing", "proyecto": "project", "gerente": "manager", "jefe": "manager", "especialista": "specialist",
}
MAX_RELATED = 8

# Siglas que significan cosas distintas según el área. Con el área «Tecnología», la sigla sola no se
# usa en la consulta: se buscan los puestos que la contienen («SOC Analyst», «Analista SOC»).
AMBIGUOUS = {"soc", "qa", "bi", "pm", "noc", "sre", "erp", "crm", "ux", "ui", "it", "ti", "hr"}
# Palabras de títulos que, sin ninguna palabra técnica, indican un puesto de otra área.
NON_TECH = {"contable", "contador", "contadora", "contabilidad", "accounting", "accountant", "payroll", "nomina",
            "nominas", "administrativo", "administrativa", "recepcionista", "receptionist", "vendedor", "vendedora",
            "ventas", "sales", "cajero", "cajera", "cashier", "bookkeeper", "impuestos", "tax", "tesoreria",
            "treasury", "cobranzas", "facturacion", "billing", "compras", "purchasing", "auditor", "auditoria",
            "audit", "compliance", "legal", "abogado", "lawyer", "enfermero", "enfermera", "nurse", "docente",
            "teacher", "chofer", "driver", "operario", "almacen", "warehouse", "cocinero", "mozo"}
TECH = {"it", "ti", "sistemas", "systems", "software", "security", "cybersecurity", "cyber", "cloud", "devops",
        "network", "data", "developer", "programador", "support", "helpdesk", "help", "desk", "sre", "infrastructure",
        "technical", "informatica", "soc", "noc", "siem", "aws", "azure", "linux", "windows", "sysadmin",
        "administrator", "engineer", "qa", "tester", "web", "frontend", "backend", "fullstack", "platform",
        "digital", "erp", "sap", "bi", "analytics", "pentester", "telecomunicaciones"}


def tokens(text: str | None) -> list[str]:
    value = (text or "").lower()
    for key, replacement in {"c++": "cplusplus", "c#": "csharp", ".net": "dotnet", "node.js": "nodejs"}.items():
        value = value.replace(key, replacement)
    out = []
    for t in re.findall(r"[a-z0-9]+", norm_text(value)):
        if t in IGNORED:
            continue
        out.append(EQUIVALENT.get(t, t))
    return out


def static_related(keyword: str) -> list[str]:
    """Puestos relacionados del diccionario local (sin consumo de IA)."""
    key = " ".join(tokens(keyword))
    words = set(key.split())
    found: list[str] = []
    for triggers, related in GROUPS:
        for trig in triggers:
            t = " ".join(tokens(trig))
            if t and (t == key or (" " not in t and t in words) or (" " in t and f" {t} " in f" {key} ")):
                found.extend(related)
                break
    return clean(found, keyword)


def clean(titles, keyword: str = "", limit: int = MAX_RELATED) -> list[str]:
    """Quita repetidos (sin importar acentos o mayúsculas) y el propio término buscado."""
    seen = {" ".join(tokens(keyword))} if keyword else set()
    out = []
    for title in titles or []:
        title = re.sub(r"\s+", " ", str(title or "")).strip()[:60]
        key = " ".join(tokens(title))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(title)
    return out[:limit]


def title_matches(title: str | None, phrases: list[str]) -> bool:
    """True si el título contiene todas las palabras importantes de alguno de los puestos.

    Un título vacío se acepta (todavía no se sabe qué es). Un término sin palabras importantes
    (por ejemplo, solo «junior») también acepta todo.
    """
    if not title:
        return True
    body = set(tokens(title))
    for phrase in phrases:
        need = tokens(phrase)
        if not need or all(t in body for t in need):
            return True
    return False


def relevant(title: str | None, description: str | None, keyword: str, phrases: list[str]) -> bool:
    """Decide si vale la pena revisar una vacante con Claude.

    Se acepta si el título coincide con el puesto o un puesto similar, o si el comienzo de la
    descripción menciona el término original (por ejemplo, «Python» en una vacante de Backend).
    """
    if title_matches(title, phrases):
        return True
    need = tokens(keyword)
    body = set(tokens((description or "")[:3000]))
    return bool(need) and all(t in body for t in need)


def is_ambiguous(keyword: str) -> bool:
    return " ".join(tokens(keyword)) in AMBIGUOUS


def query_phrases(keyword: str, related: list[str], sector: str) -> list[str]:
    """Términos para la consulta. En Tecnología, una sigla ambigua sola («SOC») trae vacantes de otras
    áreas (en EE. UU., SOC 2 es auditoría): se reemplaza por los puestos que la contienen."""
    phrases = [keyword] + list(related)
    if sector == "technology" and is_ambiguous(keyword):
        key = " ".join(tokens(keyword))
        with_key = [r for r in related if key in tokens(r)]
        if with_key:
            return with_key + [r for r in related if r not in with_key]
    return phrases


def other_area(title: str | None, sector: str) -> bool:
    """True si el título es claramente de otra área (solo se evalúa para Tecnología)."""
    if sector != "technology" or not title:
        return False
    words = set(tokens(title))
    return bool(words & NON_TECH) and not (words & TECH)


def or_query(phrases: list[str], max_terms: int = 4) -> str:
    """Consulta booleana para buscadores que aceptan OR (LinkedIn, Indeed, motores web)."""
    terms = [p for p in clean(phrases, limit=max_terms)]
    if len(terms) <= 1:
        return terms[0] if terms else ""
    return " OR ".join(f'"{t}"' if " " in t else t for t in terms)
