"""Tipos de cambio para convertir sueldos entre monedas.

Fuente: ExchangeRate-API, acceso abierto sin clave (https://www.exchangerate-api.com/docs/free),
que actualiza las cotizaciones una vez por día. Se guarda en la base y se reutiliza 12 horas.
Las cotizaciones son de referencia (tipo oficial): en países con varios tipos de cambio, como
Argentina, el valor del mercado puede ser distinto.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx

from .db import DB, now

URL = "https://open.er-api.com/v6/latest/USD"
CACHE_KEY = "fx.usd_rates"
CACHE_HOURS = 12
CURRENCIES = {"USD": "Dólar estadounidense", "ARS": "Peso argentino", "MXN": "Peso mexicano",
              "CLP": "Peso chileno", "COP": "Peso colombiano", "PEN": "Sol peruano", "BRL": "Real brasileño",
              "UYU": "Peso uruguayo", "BOB": "Boliviano", "PYG": "Guaraní", "CRC": "Colón costarricense",
              "GTQ": "Quetzal", "DOP": "Peso dominicano", "EUR": "Euro"}
COUNTRY_CURRENCY = {"AR": "ARS", "MX": "MXN", "CL": "CLP", "CO": "COP", "PE": "PEN", "BR": "BRL", "UY": "UYU",
                    "BO": "BOB", "PY": "PYG", "CR": "CRC", "GT": "GTQ", "DO": "DOP", "EC": "USD", "PA": "USD",
                    "SV": "USD", "US": "USD", "ES": "EUR"}


class FxError(Exception):
    pass


def rates(db: DB, client: httpx.Client | None = None, max_age_hours: float = CACHE_HOURS) -> dict:
    """{"base": "USD", "rates": {...}, "updated": fecha de la fuente, "fetched_at": ...}."""
    row = db.one("SELECT value FROM setting WHERE key = ?", (CACHE_KEY,))
    cached = json.loads(row["value"]) if row else None
    if cached and datetime.fromisoformat(cached["fetched_at"]) > datetime.now(timezone.utc) - timedelta(hours=max_age_hours):
        return cached
    try:
        http = client or httpx.Client(timeout=15)
        resp = http.get(URL)
        resp.raise_for_status()
        data = resp.json()
        if data.get("result") != "success" or not isinstance(data.get("rates"), dict):
            raise FxError("respuesta inesperada del servicio de cotizaciones")
    except (httpx.HTTPError, ValueError, FxError) as exc:
        if cached:  # mejor una cotización de ayer que ninguna
            return {**cached, "stale": True}
        raise FxError(f"No pude obtener las cotizaciones: {exc}") from exc
    out = {"base": "USD", "rates": {k: float(v) for k, v in data["rates"].items()},
           "updated": data.get("time_last_update_utc"), "fetched_at": now()}
    db.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?,?)", (CACHE_KEY, json.dumps(out)))
    return out


def convert(amount: float | None, src: str, dst: str, table: dict) -> float | None:
    """Convierte con las cotizaciones contra USD. None si falta algún dato."""
    if amount is None:
        return None
    src, dst = (src or "").upper(), (dst or "").upper()
    if src == dst:
        return float(amount)
    r = table.get("rates", {})
    if src not in r or dst not in r or not r[src]:
        return None
    return float(amount) / r[src] * r[dst]


def fmt_money(amount: float | None, currency: str) -> str:
    if amount is None:
        return "—"
    decimals = 0 if abs(amount) >= 100 else 2
    text = f"{amount:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{currency} {text}"
