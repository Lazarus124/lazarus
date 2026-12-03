"""APIs y feeds públicos de empleo: solo consultas de vacantes, nunca datos del CV."""
from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import httpx

from ..db import DB, now
from ..models import RawJob, SourceError
from ..normalize import canonical_url, norm_text
from .brightdata_source import COUNTRY_EN


@dataclass(frozen=True)
class PublicSource:
    label: str
    url: str
    remote_only: bool = True
    technology: bool = False
    cache_hours: int = 1


SOURCES = {
    "getonbrd": PublicSource("Get on Board", "https://www.getonbrd.com/api/v0/search/jobs", False, True),
    "himalayas": PublicSource("Himalayas", "https://himalayas.app/jobs/api/search"),
    "remoteok": PublicSource("Remote OK", "https://remoteok.com/api"),
    "remotive": PublicSource("Remotive", "https://remotive.com/api/remote-jobs", cache_hours=6),
    "jobicy": PublicSource("Jobicy", "https://jobicy.com/api/jobs"),
    "wwr": PublicSource("We Work Remotely", "https://weworkremotely.com/remote-jobs.rss"),
    "wwr_programming": PublicSource("We Work Remotely · Programación", "https://weworkremotely.com/categories/remote-programming-jobs.rss", technology=True),
}
GETONBRD_FEED = "https://www.getonbrd.com/jobs/feed.xml"
LATAM = set(COUNTRY_EN) - {"US"}
COUNTRY_ALIASES = {cc: {norm_text(name), norm_text(cc)} for cc, name in COUNTRY_EN.items()}
for cc, aliases in {
    "MX": {"méxico"}, "PE": {"perú"}, "BR": {"brasil"}, "PA": {"panamá"},
    "DO": {"república dominicana"}, "US": {"usa", "united states of america", "estados unidos"},
    "CA": {"canada", "canadá"}, "GB": {"uk", "united kingdom", "great britain"},
    "DE": {"germany", "alemania"}, "ES": {"spain", "españa"}, "IN": {"india"},
    "PK": {"pakistan"}, "AU": {"australia"}, "FR": {"france", "francia"},
}.items():
    COUNTRY_ALIASES.setdefault(cc, set()).update(norm_text(a) for a in aliases)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"p", "br", "li", "div", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        if tag in {"p", "li", "div"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain(value) -> str:
    parser = _Text()
    parser.feed(html.unescape(str(value or "")))
    return re.sub(r"[ \t]+", " ", "".join(parser.parts)).strip()


def iso_date(value) -> str | None:
    if not value:
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
        text = str(value).strip()
        if re.match(r"\d{2}/\d{2}/\d{4}$", text):
            dt = datetime.strptime(text, "%d/%m/%Y").replace(tzinfo=timezone.utc)
        else:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" UTC", "+00:00"))
            except ValueError:
                dt = parsedate_to_datetime(text)
        return dt.replace(tzinfo=dt.tzinfo or timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def eligibility(country: str, location) -> str:
    """No supone que remoto significa mundial. Distingue datos ausentes de exclusiones."""
    text = norm_text(", ".join(map(str, location)) if isinstance(location, list) else str(location or ""))
    if not text:
        return "unknown"
    has = lambda phrase: f" {norm_text(phrase)} " in f" {text} "
    worldwide = (any(has(v) for v in ("worldwide", "todo el mundo", "sin restriccion", "anywhere in the world"))
                 or text in {"anywhere", "global", "remote anywhere"})
    if not country:
        return "worldwide" if worldwide else "unknown"
    # No amplía a toda LATAM una oferta que dice explícitamente «solo» otro país.
    mentioned = {cc for cc, aliases in COUNTRY_ALIASES.items() if any(has(alias) for alias in aliases)}
    if any(has(v) for v in ("except", "excluding", "excluyendo", "excepto")) and country in mentioned:
        return "excluded"
    if any(has(v) for v in ("only", "solo", "solamente")) and mentioned and country not in mentioned:
        return "excluded"
    if worldwide:
        return "worldwide"
    if country in mentioned:
        return "country"
    if any(has(v) for v in ("latam", "latin america", "latin-america", "latinoamerica")):
        return "region" if country in LATAM else "excluded"
    if any(has(v) for v in ("south america", "sudamerica")):
        return "region" if country in LATAM - {"MX", "CR", "GT", "PA", "DO"} else "excluded"
    if has("north america"):
        return "region" if country in {"MX", "US", "CA"} else "excluded"
    if has("americas"):
        return "region" if country in LATAM | {"US", "CA"} else "excluded"
    if mentioned or any(has(v) for v in ("europe", "europa", "emea", "asia", "apac", "oceania", "africa")):
        return "excluded"
    generic = {"remote", "remoto", "remote only", "multiple locations", "not specified", "location not specified",
               "ubicacion por confirmar", "flexible", "distributed", "international"}
    if text in generic or any(has(v) for v in ("utc", "gmt", "timezone", "timezones")):
        return "unknown"
    # Un nombre de ubicación explícito que no corresponde al país buscado no es elegibilidad confirmada.
    return "excluded"


def keyword_matches(keyword: str, text: str) -> bool:
    synonyms = {"desarrollador": ("developer",), "desarrolladora": ("developer",), "soporte": ("support",),
                "ingeniero": ("engineer",), "arquitecto": ("architect", "architecture"), "nube": ("cloud",),
                "datos": ("data",), "redes": ("networking", "network"), "ventas": ("sales",)}
    stop = {"de", "en", "y", "o", "a", "el", "la", "para", "of", "and", "the", "remote", "remoto"}
    def terms(value):
        value = value.lower()
        for key, replacement in {"c++": "cplusplus", "c#": "csharp", ".net": "dotnet", "node.js": "nodejs"}.items():
            value = value.replace(key, replacement)
        return norm_text(value)

    tokens = re.findall(r"[a-z0-9]+", terms(keyword))
    body = terms(text)
    return all(any(re.search(r"\b" + re.escape(v) + r"\b", body) for v in (token, *synonyms.get(token, ())))
               for token in tokens if token not in stop)


class PublicSources:
    def __init__(self, db: DB, client: httpx.Client | None = None):
        self.db = db
        self.client = client or httpx.Client(timeout=30, follow_redirects=True,
            headers={"User-Agent": "Lazarus (https://github.com/lazarus124/lazarus)", "Accept": "application/json, application/xml, application/rss+xml"})

    @staticmethod
    def compatible(source: str, modalities=None, sector="general") -> tuple[bool, str]:
        spec = SOURCES[source]
        if spec.remote_only and modalities and "remote" not in modalities:
            return False, "Esta fuente publica trabajo remoto. Incluye Remoto en tu búsqueda para usarla."
        if spec.technology and sector not in ("general", "technology"):
            return False, "Esta fuente está especializada en tecnología."
        return True, ""

    def _request(self, url: str, params: dict, hours: int, run) -> tuple[str, bool]:
        key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
        cached = self.db.one("SELECT payload, fetched_at FROM public_source_cache WHERE cache_key = ?", (key,))
        if cached and datetime.fromisoformat(cached["fetched_at"]) > datetime.now(timezone.utc) - timedelta(hours=hours):
            return cached["payload"], True
        with run.step("public_source.request", url=url, params=params) as st:
            try:
                with self.client.stream("GET", url, params=params) as response:
                    if response.status_code == 429:
                        raise SourceError("El portal pidió esperar antes de volver a consultar. Intenta más tarde.")
                    if not response.is_success:
                        raise SourceError(f"El portal respondió HTTP {response.status_code}.")
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > 8 * 1024 * 1024:
                            raise SourceError("La respuesta del portal supera el tamaño permitido.")
                        chunks.append(chunk)
                    payload = b"".join(chunks).decode("utf-8-sig", errors="replace")
            except httpx.HTTPError as exc:
                raise SourceError(f"No se pudo consultar el portal: {type(exc).__name__}.") from exc
            st.set(bytes=size)
        # No se guarda HTML de bloqueos como si fuera una respuesta válida.
        if payload.lstrip().startswith(("{", "[")):
            try:
                data = json.loads(payload)
                if isinstance(data, dict) and (data.get("success") is False or data.get("error")):
                    raise SourceError("El portal informó un error al preparar la respuesta.")
            except ValueError as exc:
                raise SourceError("El portal devolvió JSON inválido.") from exc
        else:
            self._xml(payload)
        self.db.execute("INSERT OR REPLACE INTO public_source_cache (cache_key, payload, fetched_at) VALUES (?,?,?)",
                        (key, payload, now()))
        return payload, False

    @staticmethod
    def _xml(payload: str):
        if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", payload, re.I):
            raise SourceError("El feed contiene declaraciones XML no admitidas.")
        try:
            root = ET.fromstring(payload)
            if root.tag not in {"rss", "source", "{http://www.w3.org/2005/Atom}feed"}:
                raise SourceError("El portal no devolvió un feed de empleo válido.")
            return root
        except ET.ParseError as exc:
            raise SourceError("El portal devolvió XML inválido.") from exc

    def _job(self, source, url, title, company, description, location=None, posted=None, modality="remote",
             countries=None, expires=None, employment=None, raw=None):
        host = (urlsplit(str(url or "")).hostname or "").lower()
        expected = (urlsplit(SOURCES[source].url).hostname or "").removeprefix("www.")
        if (urlsplit(str(url or "")).scheme != "https" or not (host == expected or host.endswith("." + expected))
                or not title or not description):
            return None
        cc = None
        names = countries if isinstance(countries, list) else [countries] if countries else []
        if len(names) == 1:
            cc = next((code for code, aliases in COUNTRY_ALIASES.items() if norm_text(names[0]) in aliases), None)
        if not names and location:
            geographic = re.sub(r"\b(remote|remoto|only|solo)\b", "", norm_text(str(location))).strip()
            cc = next((code for code, aliases in COUNTRY_ALIASES.items() if geographic in aliases), None)
            if cc:
                names = [COUNTRY_EN.get(cc, str(location))]
        meta = {"modality": modality, "countries": names, "expires_at": iso_date(expires), "employment_type": employment}
        record = {k: v for k, v in (raw or {}).items() if isinstance(v, (str, int, float, bool, type(None))) and len(str(v)) < 2000}
        return RawJob(f"api:{source}", canonical_url(url), plain(description), plain(title), plain(company) or None,
                      str(location or ", ".join(names) or "Ubicación por confirmar"), cc, iso_date(posted),
                      {"record": record, "_lazarus": meta})

    def _json_jobs(self, source, data):
        rows = data if isinstance(data, list) else data.get("jobs", [])
        jobs = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if source == "himalayas":
                job = self._job(source, row.get("guid") or row.get("applicationLink"), row.get("title"), row.get("companyName"),
                    row.get("description") or row.get("excerpt"), countries=row.get("locationRestrictions"), posted=row.get("pubDate"),
                    location="Worldwide" if row.get("locationRestrictions") == [] else None,
                    expires=row.get("expiryDate"), employment=row.get("employmentType"), raw=row)
            elif source == "remoteok":
                job = self._job(source, row.get("url"), row.get("position"), row.get("company"), row.get("description"),
                    location=row.get("location"), posted=row.get("date") or row.get("epoch"), raw=row)
            elif source == "remotive":
                job = self._job(source, row.get("url"), row.get("title"), row.get("company_name"), row.get("description"),
                    location=row.get("candidate_required_location"), posted=row.get("publication_date"), employment=row.get("job_type"), raw=row)
            else:
                job = self._job(source, row.get("url"), row.get("jobTitle"), row.get("companyName"),
                    row.get("jobDescription") or row.get("jobExcerpt"), location=row.get("jobGeo"), posted=row.get("pubDate"),
                    expires=row.get("expiryDate"), employment=", ".join(row.get("jobType", [])), raw=row)
            if job:
                jobs.append(job)
        return jobs

    def _rss_jobs(self, source, payload):
        jobs = []
        for node in self._xml(payload).findall(".//item"):
            fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in node}
            title = fields.get("title", "")
            description = fields.get("encoded") or fields.get("description", "")
            if source.startswith("wwr"):
                company, _, title = title.partition(": ")
                location = fields.get("region") or fields.get("country")
            else:
                title, _, company = title.rpartition(" at ") if " at " in title else (title, "", "")
                match = re.search(r"Location:\s*([^\n]+)", plain(description), re.I)
                location = re.split(r"\s*[·|]\s*Salary:", match[1], flags=re.I)[0].strip() if match else None
            job = self._job(source, fields.get("link"), title, company, description, location=location,
                posted=fields.get("pubDate"), expires=fields.get("expires_at"),
                employment=fields.get("type") or next((s.strip() for s in fields.get("category", "").split(",")
                    if norm_text(s) in {"full time", "part time", "contract", "internship"}), None), raw=fields)
            if job:
                jobs.append(job)
        return jobs

    def _getonbrd(self, data, feed):
        indexed = {node.findtext("referencenumber", "").strip(): node for node in self._xml(feed).findall("job")}
        jobs = []
        for row in data.get("data", []):
            a = row.get("attributes", {})
            node = indexed.get(str(row.get("id")))
            url = a.get("public_url") or (node.findtext("url", "").strip() if node is not None else None)
            city_records = a.get("location_cities", {}).get("data", [])
            cities = [r.get("attributes", {}).get("name", "") for r in city_records]
            company = a.get("company", {}).get("data", {}).get("attributes", {}).get("name")
            desc = "\n".join(str(a.get(k) or "") for k in ("projects", "functions", "description", "desirable", "benefits"))
            modality = a.get("remote_modality")
            if modality not in {"remote", "hybrid", "onsite"}:
                modality = "remote" if a.get("remote") is True else "onsite" if a.get("remote") is False else "unknown"
            job = self._job("getonbrd", url, a.get("title"), company, desc, countries=a.get("countries"),
                location=", ".join(filter(None, cities)) or None, posted=a.get("published_at"), modality=modality,
                expires=node.findtext("expire") if node is not None else None,
                employment=node.findtext("jobtype") if node is not None else None, raw=row)
            if job:
                jobs.append(job)
        return jobs

    def _params(self, source: str, keyword: str, location: str, country: str, modalities) -> dict:
        params = {}
        if source == "getonbrd":
            params = {"query": f"{keyword} {location}".strip(), "per_page": 120,
                      "expand": json.dumps(["company", "location_cities"])}
            if country:
                params["country_code"] = country.lower()
            # El buscador rechaza combinar country_code y remote: el resto se filtra localmente.
            if not country and modalities == ["remote"]:
                params["remote"] = "true"
        elif source == "himalayas":
            params = {"q": keyword, "page": 1, "sort": "recent"}
            if country:
                params["country"] = country
        elif source == "jobicy":
            geo = "usa" if country == "US" else COUNTRY_EN.get(country, "latam").lower().replace(" ", "-")
            params = {"geo": geo, "count": 100}
        return params

    def search(self, source: str, keyword: str, location: str, country: str, run, modalities=None, limit=25,
               related=None):
        spec = SOURCES[source]
        country = country.upper()
        phrases = [keyword] + list(related or [])
        # Get on Board y Himalayas buscan en el servidor: una consulta por puesto (sin costo, con caché).
        # El resto devuelve un feed completo que se filtra localmente con todos los puestos.
        queries = phrases[:4] if source in ("getonbrd", "himalayas") else [keyword]
        with run.step(f"public_source.{source}", keyword=keyword, country=country, related=len(phrases) - 1) as st:
            jobs, cached = [], True
            for query in queries:
                payload, was_cached = self._request(spec.url, self._params(source, query, location, country, modalities),
                                                    spec.cache_hours, run)
                cached = cached and was_cached
                try:
                    if source == "getonbrd":
                        feed, _ = self._request(GETONBRD_FEED, {}, 1, run)
                        jobs += self._getonbrd(json.loads(payload), feed)
                    elif source.startswith("wwr"):
                        jobs += self._rss_jobs(source, payload)
                    else:
                        jobs += self._json_jobs(source, json.loads(payload))
                except (ValueError, TypeError, AttributeError, KeyError) as exc:
                    raise SourceError("El formato del portal cambió y no se pudo leer.") from exc
            matched = []
            for job in jobs:
                meta = job.raw["_lazarus"]
                if meta["expires_at"] and datetime.fromisoformat(meta["expires_at"]) <= datetime.now(timezone.utc):
                    continue
                if modalities and meta["modality"] not in modalities and meta["modality"] != "unknown":
                    continue
                eligible = eligibility(country, meta["countries"] or job.location)
                if eligible == "excluded":
                    continue
                if not any(keyword_matches(p, f"{job.title} {job.description}") for p in phrases):
                    continue
                meta["eligibility"] = eligible
                matched.append(job)
            result = list({j.url: j for j in matched}.values())[:limit]
            diag = {"records": len(jobs), "matched": len(matched), "cached": cached, "mapped": len(result)}
            st.set(**diag)
            return result, 0, diag
