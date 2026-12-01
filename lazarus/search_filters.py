"""Preferencias de portales y coincidencia de ubicaciones escritas por el usuario."""
import re

from .normalize import norm_text

SECTORS = {"general": "Cualquier área", "technology": "Tecnología", "administration": "Administración",
           "sales": "Ventas y atención al cliente", "industry": "Industria y logística",
           "health": "Salud", "education": "Educación"}
PORTAL_KINDS = {"general": "Portal general", "specialist": "Portal especializado",
                "agency": "Consultora", "government": "Portal gubernamental"}


def government_host(host: str) -> bool:
    parts = host.lower().split(".")
    return "gov" in parts or "gob" in parts


def location_matches(targets: list[str], city: str | None, location: str | None) -> bool:
    """Coincidencia por palabras completas. No infiere municipios ni distancias."""
    def normalize(value):
        text = norm_text(value)
        return re.sub(r"\b(caba|capital federal)\b", "ciudad autonoma de buenos aires", text)

    found = [normalize(value) for value in (city, location) if value]
    return any(f" {normalize(target)} " in f" {value} "
               for target in targets if normalize(target) for value in found)
