"""Casos de uso que llama la UI. Cada método público abre una corrida."""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import pandas as pd

from . import normalize, scoring, usage
from .llm import LLMAuthError, LLMError, make_client
from .config import load_domains_base
from .cv_parser import extract_text
from .db import DB, now
from .letters import to_text
from .models import RawJob, SourceError
from . import __version__
from .runlog import RunLogger
from .secrets import NAMES as KEY_NAMES, SecretStore
from .sources.brightdata_source import BrightDataSource, SourceFailedError, SourcePendingError
from .sources.firecrawl_source import FirecrawlSource
from .sources.youtube_source import YouTubeSource
from .sources.public_sources import PublicSources, SOURCES as PUBLIC_SOURCES
from .search_filters import PORTAL_KINDS, SECTORS, government_host, location_matches

BD_SOURCES = ["linkedin", "indeed", "glassdoor"]
WEB = "web"
ALL_SOURCES = BD_SOURCES + [WEB] + list(PUBLIC_SOURCES)
MODALITIES = ("remote", "hybrid", "onsite")
COUNTRY_NAMES = {"MX": "México", "AR": "Argentina", "CO": "Colombia", "CL": "Chile", "PE": "Perú", "BR": "Brasil",
                 "UY": "Uruguay", "EC": "Ecuador", "CR": "Costa Rica", "GT": "Guatemala", "PA": "Panamá",
                 "DO": "República Dominicana", "BO": "Bolivia", "PY": "Paraguay", "VE": "Venezuela",
                 "US": "Estados Unidos"}
SOURCE_LABELS = {"linkedin": "LinkedIn", "indeed": "Indeed", "glassdoor": "Glassdoor", WEB: "Portales de empleo de la región"}
SOURCE_LABELS.update({key: spec.label for key, spec in PUBLIC_SOURCES.items()})
SOURCE_LABELS.update({f"api:{key}": spec.label for key, spec in PUBLIC_SOURCES.items()})
MAX_DESC = 20_000
# Tope de combinaciones (término x ubicación) por fuente, para acotar el costo cuando se
# expande el término de búsqueda o se usan varias zonas.
MAX_COMBOS_PER_SOURCE = 8
# Mínimo de vacantes a analizar: si el pre-filtro dejaría pasar menos que esto, se relaja
# para no omitir casi todo (perfiles sin coincidencia de skills, p. ej. reconversión).
MIN_ANALYZE = 10

# Etapas típicas de un proceso de selección. El usuario elige cuáles tiene su proceso y cuáles preparar.
STAGE_CATALOG = [
    {"name": "Reclutador/a", "interviewer": "Reclutador/a o RR. HH.", "format": "Llamada de 20 a 30 min",
     "goal": "Filtrar candidatos y confirmar que el perfil encaja",
     "evaluates": ["motivación", "experiencia general", "expectativa salarial", "disponibilidad", "idiomas"]},
    {"name": "Prueba técnica en casa", "interviewer": "Equipo técnico (corrige después)", "format": "Ejercicio o test online",
     "goal": "Ver cómo resuelve un problema real del puesto",
     "evaluates": ["conocimientos técnicos", "calidad del trabajo", "documentación"]},
    {"name": "Hiring manager", "interviewer": "Tu futuro jefe o jefa", "format": "Entrevista de 45 a 60 min",
     "goal": "Validar experiencia y encaje con el equipo",
     "evaluates": ["experiencia concreta", "logros", "trabajo en equipo", "motivación por el puesto"]},
    {"name": "Entrevista técnica", "interviewer": "Ingenieros del equipo", "format": "Preguntas técnicas, en vivo",
     "goal": "Comprobar el nivel técnico",
     "evaluates": ["conocimientos", "resolución de problemas", "razonamiento en voz alta"]},
    {"name": "Caso práctico o diseño de sistemas", "interviewer": "Ingenieros sénior o arquitectos",
     "format": "Resolver un caso en pizarra o en vivo", "goal": "Ver cómo diseña y toma decisiones",
     "evaluates": ["diseño", "compromisos (trade-offs)", "comunicación técnica"]},
    {"name": "Cultura y valores", "interviewer": "Personas de otros equipos o RR. HH.",
     "format": "Preguntas de comportamiento (método STAR)", "goal": "Ver si comparte la forma de trabajar de la empresa",
     "evaluates": ["valores", "manejo de conflictos", "aprendizaje de errores"]},
    {"name": "Loop o panel", "interviewer": "Varias personas, una tras otra", "format": "3 a 5 entrevistas el mismo día",
     "goal": "Evaluación completa desde varios ángulos", "evaluates": ["todo lo anterior", "consistencia", "energía"]},
    {"name": "Dirección (CTO o VP)", "interviewer": "CTO, VP o director/a del área", "format": "Conversación de 30 a 45 min",
     "goal": "Aprobación final y visión de largo plazo",
     "evaluates": ["visión", "impacto en el negocio", "madurez profesional"]},
    {"name": "Oferta y negociación", "interviewer": "Reclutador/a o RR. HH.", "format": "Llamada o correo",
     "goal": "Acordar sueldo, beneficios y fecha de inicio", "evaluates": ["expectativas", "argumentos", "prioridades"]},
]
CATALOG_BY_NAME = {c["name"]: c for c in STAGE_CATALOG}
DEFAULT_STAGES = ["Reclutador/a", "Hiring manager", "Entrevista técnica"]


def safe_filename(name: str, max_len: int = 120) -> str:
    """Nombre de archivo válido en Windows: sin caracteres reservados ni espacios repetidos."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:max_len] or "posicion"


def _write_unique(path: Path, data: bytes) -> str:
    """Escribe sin pisar archivos existentes: agrega (2), (3)… si hace falta."""
    target, n = path, 2
    while target.exists():
        target = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    target.write_bytes(data)
    return str(target)


def run_id_of(exc: BaseException) -> str | None:
    return getattr(exc, "lazarus_run_id", None)


class Lazarus:
    def __init__(self, cfg: dict, claude=None, brightdata=None, firecrawl=None, public_sources=None, llm=None):
        self.cfg = cfg
        self.db = DB(cfg["paths"]["db"])
        self.log = RunLogger(self.db, cfg["paths"]["logs"], debug=cfg["logging"]["debug"],
                             retention_days=cfg["logging"]["retention_days"])
        self.log.cleanup()
        self.secrets = SecretStore(cfg["paths"]["data"])
        self._env_keys = dict(cfg["keys"])
        self._injected = {"brightdata": brightdata is not None, "firecrawl": firecrawl is not None}
        # Cliente del asistente de IA (Claude o Codex/ChatGPT). `claude=`/`llm=` permiten inyectar
        # uno falso en las pruebas; en ese caso no se reconstruye al aplicar ajustes.
        self._injected_llm = claude is not None or llm is not None
        self.llm = llm or claude or make_client(cfg)
        self.claude = self.llm  # alias histórico: services y tests usan self.claude
        self.brightdata = brightdata
        self.firecrawl = firecrawl
        self.youtube_http = None  # cliente httpx de YouTube; los tests lo reemplazan
        self.public_sources = public_sources or PublicSources(self.db)
        self.apply_settings()
        self._seed_domains()
        # Recalcula datos antiguos una vez para aplicar equivalencias nuevas sin otra llamada a IA.
        if self.get_setting("skills_alias_revision") != "1":
            for row in self.db.query("SELECT cv_id FROM cv_profile"):
                self._rescore(row["cv_id"])
            self.db.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('skills_alias_revision', '1')")

    # ------------------------------------------------------------- ajustes
    def get_setting(self, key: str) -> str | None:
        row = self.db.one("SELECT value FROM setting WHERE key = ?", (key,))
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self.log.run("settings", {"setting": key}):
            self.db.execute("INSERT INTO setting (key, value) VALUES (?,?)"
                            " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value.strip()))
            self.apply_settings()

    def _installer_provider(self) -> str | None:
        """Proveedor que el usuario eligió en el instalador de Windows (clis/provider.txt)."""
        try:
            from .claude_client import bundled_cli_dir
            f = bundled_cli_dir() / "provider.txt"
            if f.is_file():
                v = f.read_text(encoding="utf-8").strip().lower()
                return v if v in ("claude", "codex", "ollama") else None
        except Exception:  # noqa: BLE001
            return None
        return None

    def apply_settings(self) -> None:
        """Combina config.toml, .env y lo guardado en la interfaz. La interfaz tiene prioridad."""
        for name in KEY_NAMES:
            try:
                stored = self.secrets.get(name)
            except Exception:  # noqa: BLE001 - archivo dañado o de otro usuario de Windows
                stored = ""
            self.cfg["keys"][name] = stored or self._env_keys.get(name, "")
        for s in BD_SOURCES:
            v = self.get_setting(f"dataset.{s}")
            if v:  # vacío = usar el valor de config.toml
                self.cfg["brightdata"]["datasets"][s] = v
        # Asistente de IA: proveedor activo y rutas/modelo guardados en la interfaz.
        from . import llm
        prov = self.get_setting("llm.provider")
        if not prov:
            # Primer arranque: respetar lo que eligió el usuario en el instalador de Windows.
            prov = self._installer_provider()
            if prov:
                self.set_setting("llm.provider", prov)
        if prov in llm.PROVIDERS:
            self.cfg.setdefault("llm", {})["provider"] = prov
        binary = self.get_setting("claude.binary")
        if binary:
            self.cfg["claude"]["binary"] = binary
        claude_model = self.get_setting("claude.model")
        if claude_model is not None:
            self.cfg["claude"]["model"] = claude_model
        claude_analysis = self.get_setting("claude.analysis_model")
        if claude_analysis is not None:
            self.cfg["claude"]["analysis_model"] = claude_analysis
        codex_binary = self.get_setting("codex.binary")
        if codex_binary:
            self.cfg.setdefault("codex", {})["binary"] = codex_binary
        codex_model = self.get_setting("codex.model")
        if codex_model is not None:
            self.cfg.setdefault("codex", {})["model"] = codex_model
        codex_analysis = self.get_setting("codex.analysis_model")
        if codex_analysis is not None:
            self.cfg.setdefault("codex", {})["analysis_model"] = codex_analysis
        for key in ("host", "model", "analysis_model"):
            val = self.get_setting(f"ollama.{key}")
            if val is not None:
                self.cfg.setdefault("ollama", {})[key] = val
        if self._injected_llm:
            # Cliente inyectado por una prueba: solo refrescamos su binario si lo tiene.
            if hasattr(self.llm, "binary"):
                self.llm.binary = self.cfg["claude"]["binary"]
        else:
            self.llm = make_client(self.cfg)
        self.claude = self.llm
        if not self._injected["brightdata"]:
            self.brightdata = BrightDataSource(self.cfg["keys"]["brightdata"], self.cfg["brightdata"])
        if not self._injected["firecrawl"]:
            self.firecrawl = FirecrawlSource(self.cfg["keys"]["firecrawl"], self.db, self.cfg["firecrawl"])

    def key_source(self, name: str) -> str | None:
        if self.secrets.has(name):
            return "interfaz"
        if self._env_keys.get(name):
            return ".env"
        return None

    def save_key(self, name: str, value: str) -> None:
        with self.log.run("settings", {"key": name}):  # nunca se registra el valor
            self.secrets.set(name, value)
            self.apply_settings()

    def delete_key(self, name: str) -> None:
        with self.log.run("settings", {"key": name, "action": "delete"}):
            self.secrets.delete(name)
            self.apply_settings()

    def test_key(self, name: str) -> dict:
        """Prueba la key sin consumir créditos. Devuelve {ok, message}."""
        import httpx

        key = self.cfg["keys"].get(name)
        if not key:
            return {"ok": False, "message": "No hay key guardada"}
        with self.log.run("key_test", {"key": name}) as run:
            with run.step(f"key_test.{name}") as st:
                try:
                    if name == "firecrawl":
                        r = httpx.get("https://api.firecrawl.dev/v2/team/credit-usage",
                                      headers={"Authorization": f"Bearer {key}"}, timeout=20)
                    elif name == "youtube":
                        r = httpx.get("https://www.googleapis.com/youtube/v3/search",
                                      params={"part": "id", "q": "aws", "maxResults": 1, "type": "video", "key": key},
                                      timeout=20)
                        if r.status_code == 400:  # Google responde 400 con una clave inválida
                            return {"ok": False, "message": "La clave no es válida"}
                    else:
                        r = httpx.get("https://api.brightdata.com/zone/get_active_zones",
                                      headers={"Authorization": f"Bearer {key}"}, timeout=20)
                except httpx.HTTPError as exc:
                    st.set(result="network_error")
                    return {"ok": False, "message": f"Sin conexión: {exc}"}
                st.set(http_status=r.status_code)
                if r.status_code in (401, 403):
                    return {"ok": False, "message": "La key no es válida"}
                if r.status_code >= 400:
                    return {"ok": None, "message": f"No pude verificar la key (HTTP {r.status_code}). Pruébela con una búsqueda."}
                if name == "firecrawl":
                    data = r.json().get("data", {})
                    remaining = data.get("remainingCredits", data.get("remaining_credits"))
                    return {"ok": True, "message": f"Key válida. Créditos restantes: {remaining}"}
                return {"ok": True, "message": "Key válida"}

    # ------------------------------------------------------------------ CV
    def upload_cv(self, filename: str, data: bytes) -> dict:
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        with self.log.run("cv_upload", {"ext": ext, "bytes": len(data)}) as run:
            with run.step("cv.parse") as st:
                text = extract_text(filename, data)
                st.set(chars=len(text))
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            row = self.db.one("SELECT id FROM cv WHERE sha256 = ?", (sha,))
            cv_id = row["id"] if row else self.db.execute(
                "INSERT INTO cv (filename, text, file_blob, sha256, created_at) VALUES (?,?,?,?,?)",
                (filename, text, data, sha, now())).lastrowid
            if row:
                self.db.execute("UPDATE cv SET file_blob = COALESCE(file_blob, ?) WHERE id = ?", (data, cv_id))
            self.db.execute("UPDATE cv SET active = (id = ?)", (cv_id,))
            if not self.db.one("SELECT 1 FROM cv_profile WHERE cv_id = ?", (cv_id,)):
                profile = self.claude.run("cv_profile", f"<cv>\n{text}\n</cv>", run)
                profile["skills"] = normalize.canon_skills(profile.get("skills"))
                self.db.execute(
                    "INSERT INTO cv_profile (cv_id, skills_json, seniority, profile_json) VALUES (?,?,?,?)",
                    (cv_id, json.dumps(profile["skills"], ensure_ascii=False), profile.get("seniority"),
                     json.dumps(profile, ensure_ascii=False)))
            with run.step("scoring.rescore") as st:
                st.set(matches=self._rescore(cv_id))
            return {"cv_id": cv_id, "run_id": run.id}

    def active_cv(self) -> dict | None:
        row = self.db.one(
            "SELECT c.id, c.filename, c.text, c.created_at, p.profile_json FROM cv c"
            " LEFT JOIN cv_profile p ON p.cv_id = c.id WHERE c.active = 1")
        if row:
            row["profile"] = json.loads(row.pop("profile_json") or "{}")
            if row["profile"]:
                row["profile"]["skills"] = normalize.canon_skills(row["profile"].get("skills"))
        return row

    def list_cvs(self) -> list[dict]:
        return self.db.query("SELECT id, filename, active, created_at FROM cv ORDER BY id DESC")

    def activate_cv(self, cv_id: int) -> None:
        with self.log.run("cv_activate", {"cv_id": cv_id}) as run:
            self.db.execute("UPDATE cv SET active = (id = ?)", (cv_id,))
            with run.step("scoring.rescore") as st:
                st.set(matches=self._rescore(cv_id))

    def rename_cv(self, cv_id: int, name: str) -> None:
        name = (name or "").strip()
        if not name:
            raise ValueError("Elegí un nombre para el CV.")
        self.db.execute("UPDATE cv SET filename = ? WHERE id = ?", (name[:120], cv_id))

    def delete_cv(self, cv_id: int) -> None:
        """Borra un CV y sus datos derividos. Si era el activo, activa el más reciente que quede."""
        was_active = bool((self.db.one("SELECT active FROM cv WHERE id = ?", (cv_id,)) or {}).get("active"))
        with self.log.run("cv_delete", {"cv_id": cv_id}):
            for table in ("match", "tailored_cv", "cv_profile"):
                self.db.execute(f"DELETE FROM {table} WHERE cv_id = ?", (cv_id,))
            self.db.execute("DELETE FROM cv WHERE id = ?", (cv_id,))
            if was_active:
                other = self.db.one("SELECT id FROM cv ORDER BY id DESC LIMIT 1")
                if other:
                    self.db.execute("UPDATE cv SET active = (id = ?)", (other["id"],))
                    self._rescore(other["id"])

    def import_github_skills(self, username: str, http=None) -> dict:
        """Lee los repos públicos de un usuario de GitHub y suma sus lenguajes/temas como skills al CV."""
        username = (username or "").strip().lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", username or ""):
            raise ValueError("Usuario de GitHub inválido.")
        cv = self.active_cv()
        if not cv:
            raise ValueError("Subí tu CV primero para completarlo con GitHub.")
        import httpx
        client = http or httpx
        with self.log.run("github_import", {"user": username}) as run:
            try:
                r = client.get(f"https://api.github.com/users/{username}/repos",
                               params={"per_page": 100, "sort": "pushed", "type": "owner"},
                               headers={"Accept": "application/vnd.github+json"}, timeout=20)
            except Exception as exc:  # noqa: BLE001
                raise SourceError(f"No pude conectar con GitHub: {exc}") from exc
            if r.status_code == 404:
                raise ValueError(f"No existe el usuario de GitHub «{username}».")
            if r.status_code == 403:
                raise SourceError("GitHub limitó las consultas por ahora. Probá de nuevo en unos minutos.")
            if r.status_code != 200:
                raise SourceError(f"GitHub respondió {r.status_code}.")
            repos = r.json() if isinstance(r.json(), list) else []
            langs: dict[str, int] = {}
            topics: set[str] = set()
            for repo in repos:
                if repo.get("fork"):
                    continue
                if repo.get("language"):
                    langs[repo["language"]] = langs.get(repo["language"], 0) + 1
                for t in (repo.get("topics") or []):
                    topics.add(t)
            found = normalize.canon_skills(list(langs.keys()) + list(topics))
            profile = cv.get("profile") or {}
            current = list(profile.get("skills") or [])
            added = [s for s in found if s not in current]
            merged = current + added
            profile = {**profile, "skills": merged}
            self.db.execute("UPDATE cv_profile SET skills_json = ?, profile_json = ? WHERE cv_id = ?",
                            (json.dumps(merged, ensure_ascii=False), json.dumps(profile, ensure_ascii=False), cv["id"]))
            self.db.execute("UPDATE match SET reasons_json = NULL WHERE cv_id = ?", (cv["id"],))
            self._rescore(cv["id"])
            run.emit("github_import_done", repos=len(repos), added=len(added))
            return {"added": added, "languages": sorted(langs, key=langs.get, reverse=True)[:10],
                    "repos": len(repos)}

    def install_cli(self, runner=subprocess.run) -> dict:
        """Instala el CLI del asistente activo con npm, EN EL CONTEXTO DEL USUARIO ACTUAL (no como
        administrador). Que corra como el usuario es a propósito: así el binario queda en el PATH
        del usuario —donde la app lo encuentra— y no se ejecutan scripts de paquetes de terceros
        con privilegios elevados (ver SEC-011). Por eso la instalación se hace desde la app y no
        desde el instalador .exe, que corre elevado."""
        from . import llm
        prov = llm.provider(self.cfg)
        pkg = (llm.PROVIDERS.get(prov) or {}).get("npm")
        if not pkg:
            raise ValueError("Este asistente no se instala con npm. Descargalo desde su sitio oficial.")
        npm = shutil.which("npm") or shutil.which("npm.cmd")
        if not npm:
            raise ValueError("No encontré Node/npm. Instalá Node.js desde https://nodejs.org, "
                             "cerrá y volvé a abrir Lazarus, y probá de nuevo.")
        from .claude_client import NO_WINDOW
        with self.log.run("cli_install", {"pkg": pkg, "provider": prov}) as run:
            try:
                proc = runner([npm, "install", "-g", pkg], capture_output=True, text=True,
                              timeout=900, **NO_WINDOW)
            except subprocess.TimeoutExpired as exc:
                raise SourceError(f"La instalación de {pkg} tardó demasiado. Probá de nuevo o instalalo "
                                  f"a mano: npm install -g {pkg}") from exc
            run.emit("cli_install_done", code=proc.returncode)
            if proc.returncode != 0:
                tail = ((proc.stderr or "") + (proc.stdout or ""))[-600:]
                raise SourceError(f"npm no pudo instalar {pkg} (código {proc.returncode}). {tail}")
            return {"ok": True, "pkg": pkg, "provider": prov}

    def save_cv_profile(self, cv_id: int, profile: dict) -> dict:
        """Corrige el perfil interpretado; conserva el archivo y el texto originales del CV."""
        from .claude_client import load_schema, validate

        if validate(profile, load_schema("cv_profile")):
            raise ValueError("Revisa los campos del perfil antes de guardar.")
        years = profile.get("years_experience")
        if years is not None and (isinstance(years, bool) or not math.isfinite(years) or not 0 <= years <= 100):
            raise ValueError("Los años de experiencia deben estar entre 0 y 100.")
        if not self.db.one("SELECT cv_id FROM cv_profile WHERE cv_id = ?", (cv_id,)):
            raise ValueError("No encontré ese perfil de CV.")
        clean = {**profile, "skills": normalize.canon_skills(profile["skills"]),
                 "summary": profile["summary"].strip()}
        for field in ("languages", "roles"):
            clean[field] = list(dict.fromkeys(s.strip() for s in profile[field] if s.strip()))
        with self.log.run("cv_profile_edit", {"cv_id": cv_id}) as run:
            self.db.execute("UPDATE cv_profile SET skills_json = ?, seniority = ?, profile_json = ? WHERE cv_id = ?",
                            (json.dumps(clean["skills"], ensure_ascii=False), clean["seniority"],
                             json.dumps(clean, ensure_ascii=False), cv_id))
            self.db.execute("UPDATE match SET reasons_json = NULL WHERE cv_id = ?", (cv_id,))
            self.db.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?, '1')",
                            (f"cv_affinity_pending.{cv_id}",))
            return {"run_id": run.id}

    def recalculate_affinity(self, cv_id: int) -> dict:
        """Recalcula con el último perfil guardado, sin llamar a la IA ni buscar otra vez."""
        if not self.db.one("SELECT cv_id FROM cv_profile WHERE cv_id = ?", (cv_id,)):
            raise ValueError("No encontré ese perfil de CV.")
        with self.log.run("cv_recalculate", {"cv_id": cv_id}) as run:
            return {"matches": self._rescore(cv_id), "run_id": run.id}

    # ------------------------------------------------------------- dominios
    def _seed_domains(self) -> None:
        for d in load_domains_base(self.cfg["paths"]["domains_base"]):
            self.db.execute("INSERT INTO domain (host, country, enabled, is_base, kind, sector) VALUES (?,?,1,1,?,?)"
                            " ON CONFLICT(host) DO UPDATE SET kind = excluded.kind, sector = excluded.sector"
                            " WHERE domain.is_base = 1",
                            (d["host"].lower(), d.get("country", ""), d.get("kind", "general"), d.get("sector", "general")))

    def list_domains(self) -> list[dict]:
        return self.db.query("SELECT * FROM domain ORDER BY country, host")

    def set_domain_enabled(self, domain_id: int, enabled: bool) -> None:
        self.db.execute("UPDATE domain SET enabled = ? WHERE id = ?", (int(enabled), domain_id))

    def add_domain(self, host: str, country: str = "", kind: str = "general", sector: str = "general") -> None:
        host = normalize.host_of("https://" + host.strip().removeprefix("https://").removeprefix("http://"))
        if not host or "." not in host:
            raise ValueError("Dominio inválido")
        if kind not in PORTAL_KINDS or sector not in SECTORS:
            raise ValueError("Tipo de portal o área inválidos")
        kind = "government" if government_host(host) else kind
        self.db.execute("INSERT OR IGNORE INTO domain (host, country, enabled, is_base, kind, sector) VALUES (?,?,1,0,?,?)",
                        (host, country.upper(), kind, sector))

    def delete_domain(self, domain_id: int) -> None:
        self.db.execute("DELETE FROM domain WHERE id = ? AND is_base = 0", (domain_id,))

    def selected_domains(self, country: str, sector: str = "general", include_agencies: bool = True,
                         include_government: bool = False) -> list[dict]:
        return [d for d in self.list_domains() if d["enabled"]
                and (not country or not d["country"] or d["country"] == country.upper())
                and (sector == "general" or d["sector"] in ("general", sector))
                and (include_agencies or d["kind"] != "agency")
                and (include_government or (d["kind"] != "government" and not government_host(d["host"])))]

    def _hosts_for(self, country: str) -> list[str]:
        return [d["host"] for d in self.selected_domains(country)]

    # -------------------------------------------------------------- fuentes
    def source_status(self, modalities=None, sector="general") -> dict:
        st = usage.status(self.db, self.cfg)
        out = {}
        for s in BD_SOURCES:
            ok, why = self.brightdata.available(s)
            if ok and st["brightdata"]["blocked"]:
                ok, why = False, "Se agotó el plan del mes para LinkedIn, Indeed y Glassdoor"
            out[s] = {"ok": ok, "why": why}
        ok, why = self.firecrawl.available()
        if ok and st["firecrawl"]["blocked"]:
            ok, why = False, "Se agotó el plan del mes para portales de empleo"
        out[WEB] = {"ok": ok, "why": why}
        for source in PUBLIC_SOURCES:
            ok, why = PublicSources.compatible(source, modalities, sector)
            out[source] = {"ok": ok, "why": why}
        return out

    def estimate(self, sources: list[str], max_pages: int | None = None, locations: int = 1,
                 prefer_specialists: bool = False) -> dict:
        bd = sum(1 for s in sources if s in BD_SOURCES) * self.cfg["brightdata"]["limit_per_source"] * locations
        fc = 0
        if WEB in sources:
            pages = max_pages or self.cfg["firecrawl"]["max_scrapes"]
            limit = min(100, max(self.cfg["firecrawl"]["search_limit"], pages * 2))
            fc = (usage.firecrawl_search_credits(limit) * (2 if prefer_specialists else 1) + pages) * locations
        return {"brightdata": bd, "firecrawl": fc}

    # ------------------------------------------------------------- búsqueda
    def _expand_terms(self, keyword: str, run, expand_titles: bool, expand_ai: bool) -> list[str]:
        """Términos a buscar: el original más puestos relacionados (mapa curado y/o IA opcional),
        acotado por max_query_terms. Nunca corta la búsqueda si la expansión falla."""
        from . import job_titles
        keyword = keyword.strip()
        if not keyword or (not expand_titles and not expand_ai):
            return [keyword] if keyword else []
        max_terms = int((self.cfg.get("search") or {}).get("max_query_terms", 3) or 3)
        extra: list[str] = []
        if expand_ai:
            try:
                res = self.claude.run("expand_query", f"<termino>\n{keyword}\n</termino>", run)
                extra = [t for t in (res.get("terms") or []) if isinstance(t, str) and t.strip()]
            except LLMError as exc:  # la búsqueda sigue con el mapa curado (o solo el original)
                run.emit("expand_query_failed", level="WARNING", error=str(exc)[:200])
        return job_titles.expand(keyword, max_terms=max_terms, extra=extra, use_curated=expand_titles)

    def search(self, keyword: str, location: str, country: str, sources: list[str], force: bool = False,
               all_portals: bool = False, max_pages: int | None = None, remote: bool = False,
               level: str | None = None, freshness: str | None = None,
               modalities: list[str] | None = None, part_time: bool = False,
               zones: list[str] | None = None, include_location_in_query: bool = True,
               strict_location: bool = False, sector: str = "general", include_agencies: bool = True,
               include_government: bool = False, prefer_specialists: bool = True, public_limit: int = 25,
               expand_titles: bool = True, expand_ai: bool = False, languages: list[str] | None = None) -> dict:
        keyword, location, country = keyword.strip(), location.strip(), country.strip().upper()
        level = level if level in scoring.LEVELS else None
        freshness = freshness if freshness in normalize.FRESHNESS_DAYS else None
        if remote and not modalities:
            modalities = ["remote"]
        modalities = sorted({m for m in (modalities or []) if m in MODALITIES})
        if len(modalities) == len(MODALITIES):
            modalities = []  # las tres = cualquiera
        remote = modalities == ["remote"]
        zones = list(dict.fromkeys(z.strip() for z in (zones or []) if z.strip()))
        if sector not in SECTORS:
            raise ValueError("Elige un área de búsqueda válida.")
        if not keyword or not sources:
            raise ValueError("Escribe un puesto y elige al menos una fuente.")
        if not isinstance(public_limit, int) or not 1 <= public_limit <= 100:
            raise ValueError("Elige entre 1 y 100 vacantes por fuente directa.")
        if strict_location and not remote and not (location or zones):
            raise ValueError("Indica una ciudad o zona para buscar trabajo presencial o híbrido.")
        locations = [f"{z}, {location}" if location else z for z in zones] if zones else [location]
        if len(locations) > 10:
            raise ValueError("Busca hasta 10 zonas por vez.")
        domains = self.selected_domains("" if all_portals else country, sector, include_agencies, include_government)
        hosts = sorted(d["host"] for d in domains)
        preferred = sorted(d["host"] for d in domains if sector != "general" and d["sector"] == sector) if prefer_specialists else []
        options = {"zones": zones, "include_location_in_query": bool(include_location_in_query),
                   "strict_location": bool(strict_location), "sector": sector,
                   "include_agencies": bool(include_agencies), "include_government": bool(include_government),
                   "prefer_specialists": bool(prefer_specialists), "hosts": hosts if WEB in sources else [],
                   "all_portals": bool(all_portals), "max_pages": max_pages or self.cfg["firecrawl"]["max_scrapes"],
                   "public_limit": public_limit,
                   "expand_titles": bool(expand_titles), "expand_ai": bool(expand_ai),
                   "languages": sorted(lang for lang in (languages or []) if lang in ("es", "en", "pt"))}
        params = {"keyword": keyword, "location": location, "country": country, "sources": sorted(sources),
                  "remote": remote, "level": level, "freshness": freshness, "modalities": modalities,
                  "part_time": bool(part_time), "options_json": json.dumps(options, ensure_ascii=False, sort_keys=True)}
        log_params = {**params, "all_portals": all_portals, "max_pages": max_pages}
        with self.log.run("search", log_params) as run:
            if not force:
                reused = self._find_recent_search(params)
                if reused:
                    run.emit("search_reused", search_id=reused["id"])
                    pending = {s: {"status": "pending", "found": 0} for s in self.pending_sources(reused["id"])}
                    return {"search_id": reused["id"], "reused": True, "results": pending, "run_id": run.id,
                            "terms": [keyword]}
            search_id = self.db.execute(
                "INSERT INTO search (keyword, location, country, sources_json, remote, level, freshness, modalities,"
                " part_time, run_id, created_at, options_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (keyword, location, country, json.dumps(sorted(sources)), int(remote), level, freshness,
                 json.dumps(modalities) if modalities else None, int(bool(part_time)), run.id, now(), params["options_json"])).lastrowid
            status = self.source_status(modalities, sector)
            if not country:
                status["indeed"] = {"ok": False, "why": "Elige un país concreto para buscar en Indeed."}
            terms = self._expand_terms(keyword, run, expand_titles, expand_ai)
            if len(terms) > 1:
                run.emit("query_expanded", original=keyword, terms=terms)
            results: dict[str, dict] = {}
            futures = {}
            known = {r["url"] for r in self.db.query("SELECT url FROM job")}

            def collect(source):
                collected, units, diagnostics, warnings, pending = {}, 0, {}, [], []
                completed = 0
                targets = [""] if source in PUBLIC_SOURCES and source != "getonbrd" else locations
                # Acota término x ubicación por fuente para no disparar el costo (sobre todo en fuentes pagas).
                src_terms = terms[:max(1, MAX_COMBOS_PER_SOURCE // max(1, len(targets)))]
                for term in src_terms:
                    for target in targets:
                        try:
                            if source in BD_SOURCES:
                                query = f"{term} {target}" if include_location_in_query and target else term
                                out = self.brightdata.search(source, query, target, country, run, False, level,
                                                             freshness, modalities, bool(part_time))
                            elif source in PUBLIC_SOURCES:
                                out = self.public_sources.search(source, term, target if include_location_in_query else "",
                                    country, run, modalities=modalities, limit=public_limit)
                            else:
                                where = (target if include_location_in_query else "") or COUNTRY_NAMES.get(country, "")
                                query = term
                                if len(modalities) == 1 and modalities[0] in ("remote", "hybrid"):
                                    query += " remoto" if modalities[0] == "remote" else " híbrido"
                                if part_time:
                                    query += " part time"
                                out = self.firecrawl.search(query, where, hosts, known | set(collected), run, max_pages,
                                                            preferred_hosts=preferred)
                            jobs, used = out[:2]
                            if source not in PUBLIC_SOURCES:
                                usage.record(self.db, "firecrawl" if source == WEB else "brightdata", source, used, run.id)
                            units += used
                            completed += 1
                            collected.update((normalize.canonical_url(j.url), j) for j in jobs)
                            for key, value in (out[2] if len(out) > 2 else {}).items():
                                if isinstance(value, (int, float)):
                                    diagnostics[key] = diagnostics.get(key, 0) + value
                                else:
                                    diagnostics[key] = value
                        except SourcePendingError as exc:
                            pending.append(exc.snapshot_id)
                            self.db.execute("INSERT OR IGNORE INTO pending_source (search_id, source, snapshot_id, created_at)"
                                            " VALUES (?,?,?,?)", (search_id, source, exc.snapshot_id, now()))
                        except SourceError as exc:
                            warnings.append(f"{target or country}: {exc}")
                if not completed and not pending:
                    raise SourceError("; ".join(warnings))
                if pending:
                    diagnostics["pending_snapshots"] = pending
                if warnings:
                    diagnostics["warnings"] = warnings
                jobs = list(collected.values())
                return jobs[:public_limit] if source in PUBLIC_SOURCES else jobs, units, diagnostics

            with ThreadPoolExecutor(max_workers=4) as ex:
                for s in sources:
                    if not status.get(s, {}).get("ok"):
                        results[s] = {"status": "skipped", "message": status.get(s, {}).get("why", "Fuente desconocida")}
                        continue
                    futures[ex.submit(collect, s)] = s
                for fut in as_completed(futures):
                    s = futures[fut]
                    try:
                        out = fut.result()
                        jobs, units = out[0], out[1]
                        diag = out[2] if len(out) > 2 else {}
                        counts = normalize.insert_raw_jobs(self.db, jobs, search_id)
                        results[s] = {"status": "pending" if diag.get("pending_snapshots") else "ok",
                                      "found": len(jobs), "units": units, "diag": diag, **counts}
                    except SourceError as exc:
                        results[s] = {"status": "error", "message": str(exc)}
                    except Exception as exc:  # noqa: BLE001 - una fuente no corta las demás
                        results[s] = {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
                        run.emit("source_error", level="ERROR", source=s, error=str(exc)[:500])
            run.emit("search_summary", search_id=search_id, results=results)
            return {"search_id": search_id, "reused": False, "results": results, "run_id": run.id,
                    "terms": terms}

    def pending_sources(self, search_id: int) -> list[str]:
        return [r["source"] for r in self.db.query(
            "SELECT DISTINCT source FROM pending_source WHERE search_id = ? ORDER BY source", (search_id,))]

    def pending_searches(self, keep_last: int = 2) -> list[dict]:
        """Fuentes pendientes de las últimas `keep_last` búsquedas. Las más antiguas se descartan
        (sus snapshots en el proveedor ya expiraron) para mantener el panel acotado y funcional."""
        self.db.execute(
            "DELETE FROM pending_source WHERE search_id NOT IN"
            " (SELECT search_id FROM pending_source GROUP BY search_id ORDER BY search_id DESC LIMIT ?)",
            (keep_last,))
        return self.db.query(
            "SELECT s.id, s.keyword, s.location, s.country, p.source FROM search s"
            " JOIN pending_source p ON p.search_id = s.id ORDER BY s.id DESC, p.source")

    def resume_search_source(self, search_id: int, source: str) -> dict:
        if source not in BD_SOURCES:
            raise ValueError("Esa fuente no admite recuperar resultados.")
        with self.log.run("resume_source", {"search_id": search_id, "source": source}) as run:
            requests = self.db.query("SELECT snapshot_id FROM pending_source WHERE search_id = ? AND source = ?",
                                     (search_id, source))
            found = new = existing = units = 0
            warnings = []
            for request in requests:
                snapshot = request["snapshot_id"]
                try:
                    jobs, used, diag = self.brightdata.resume_snapshot(source, snapshot, run)
                    usage.record(self.db, "brightdata", source, used, run.id)
                    counts = normalize.insert_raw_jobs(self.db, jobs, search_id)
                    found += len(jobs)
                    new += counts["new"]
                    existing += counts["existing"]
                    units += used
                    self.db.execute("DELETE FROM pending_source WHERE search_id = ? AND source = ? AND snapshot_id = ?",
                                    (search_id, source, snapshot))
                except SourcePendingError:
                    pass
                except SourceFailedError as exc:
                    self.db.execute("DELETE FROM pending_source WHERE search_id = ? AND source = ? AND snapshot_id = ?",
                                    (search_id, source, snapshot))
                    warnings.append(str(exc))
                except (SourceError, OSError) as exc:
                    warnings.append(str(exc))
            pending = self.db.query("SELECT snapshot_id FROM pending_source WHERE search_id = ? AND source = ?",
                                    (search_id, source))
            status = "pending" if pending else "error" if warnings and not found else "ok"
            result = {"status": status, "found": found, "new": new, "existing": existing, "units": units,
                      "message": "; ".join(warnings),
                      "diag": {"pending_snapshots": [r["snapshot_id"] for r in pending], "warnings": warnings}}
            return {"search_id": search_id, "reused": False, "results": {source: result}, "run_id": run.id}

    def _find_recent_search(self, params: dict) -> dict | None:
        since = (datetime.now(timezone.utc) - timedelta(hours=self.cfg["search"]["reuse_hours"])).isoformat(timespec="seconds")
        return self.db.one(
            "SELECT id FROM search WHERE keyword = ? AND location = ? AND country = ? AND sources_json = ?"
            " AND COALESCE(level, '') = ? AND COALESCE(freshness, '') = ? AND COALESCE(modalities, '') = ?"
            " AND part_time = ? AND options_json = ? AND created_at >= ? ORDER BY id DESC LIMIT 1",
            (params["keyword"], params["location"], params["country"], json.dumps(params["sources"]),
             params["level"] or "", params["freshness"] or "",
             json.dumps(params["modalities"]) if params["modalities"] else "", int(params["part_time"]),
             params["options_json"], since))

    def searches(self, limit: int = 50) -> list[dict]:
        return self.db.query(
            "SELECT s.*, COUNT(sr.job_id) AS jobs FROM search s LEFT JOIN search_result sr ON sr.search_id = s.id"
            " GROUP BY s.id ORDER BY s.id DESC LIMIT ?", (limit,))

    # ----------------------------------------------------- plantillas de búsqueda
    def list_presets(self) -> dict:
        """Plantillas de filtros de búsqueda guardadas: {nombre: parámetros de search()}."""
        try:
            return json.loads(self.get_setting("search_presets") or "{}")
        except json.JSONDecodeError:
            return {}

    def save_preset(self, name: str, params: dict) -> None:
        name = (name or "").strip()
        if not name:
            raise ValueError("Elegí un nombre para la plantilla.")
        presets = self.list_presets()
        presets[name] = params
        self.set_setting("search_presets", json.dumps(presets, ensure_ascii=False))

    def delete_preset(self, name: str) -> None:
        presets = self.list_presets()
        if presets.pop(name, None) is not None:
            self.set_setting("search_presets", json.dumps(presets, ensure_ascii=False))
        self.set_monitored(name, False)

    def _monitors(self) -> dict:
        try:
            return json.loads(self.get_setting("search_monitors") or "{}")
        except json.JSONDecodeError:
            return {}

    def set_monitored(self, name: str, on: bool) -> None:
        mon = self._monitors()
        if on and name in self.list_presets():
            mon.setdefault(name, {})
        else:
            mon.pop(name, None)
        self.set_setting("search_monitors", json.dumps(mon, ensure_ascii=False))

    def is_monitored(self, name: str) -> bool:
        return name in self._monitors()

    def monitored_presets(self) -> list[dict]:
        """Presets marcados para monitorear, con su última revisión."""
        mon, presets = self._monitors(), self.list_presets()
        return [{"name": n, "params": presets[n], "last_checked": mon[n].get("last_checked")}
                for n in mon if n in presets]

    def mark_monitor_checked(self, name: str) -> None:
        mon = self._monitors()
        if name in mon:
            mon[name]["last_checked"] = now()
            self.set_setting("search_monitors", json.dumps(mon, ensure_ascii=False))

    # -------------------------------------------------------------- análisis
    def pending_count(self, search_id: int) -> int:
        row = self.db.one(
            "SELECT COUNT(*) AS n FROM job j JOIN search_result sr ON sr.job_id = j.id"
            " WHERE sr.search_id = ? AND j.duplicate_of IS NULL AND j.analysis_status IN ('pending', 'failed')",
            (search_id,))
        return row["n"]

    def _prefilter_and_cap(self, search_id: int, jobs: list[dict], max_analyze: int, prefilter: bool):
        """Decide qué vacantes analiza la IA. Devuelve (seleccionadas, diferidas).

        Pre-filtro: con un CV activo, descarta (difiere) las vacantes sin ninguna coincidencia de
        skills del CV ni del término de búsqueda en el texto. Tope: analiza las mejores `max_analyze`
        por una heurística barata; el resto queda diferido. Nada se pierde: las diferidas se marcan
        'skipped' y se pueden analizar después.
        """
        cv = self.active_cv()
        if not jobs or not cv:
            # Sin CV no hay heurística: solo se aplica el tope por orden de llegada.
            if jobs and max_analyze and max_analyze > 0 and len(jobs) > max_analyze:
                return jobs[:max_analyze], jobs[max_analyze:]
            return jobs, []
        cv_skills = {s for s in normalize.canon_skills((cv.get("profile") or {}).get("skills")) if s}
        srow = self.db.one("SELECT keyword FROM search WHERE id = ?", (search_id,)) or {}
        kw = normalize.norm_text(srow.get("keyword") or "")
        scores: dict[int, int] = {}
        for job in jobs:
            text = normalize.norm_text(f"{job.get('title') or ''} {job.get('description') or ''}")
            hits = sum(1 for s in cv_skills if s in text)
            if kw and len(kw) >= 3 and kw in text:
                hits += 1
            scores[job["id"]] = hits
        ranked = sorted(jobs, key=lambda j: scores[j["id"]], reverse=True)
        deferred: list[dict] = []
        if prefilter:
            keep = [j for j in ranked if scores[j["id"]] > 0]
            deferred = [j for j in ranked if scores[j["id"]] == 0]
            # Resguardo: si NADA coincide con el CV, no omitir todo; analizar al menos unas pocas.
            if not keep and jobs:
                n = min(MIN_ANALYZE, len(jobs))
                keep, deferred = ranked[:n], ranked[n:]
        else:
            keep = ranked
        if max_analyze and max_analyze > 0 and len(keep) > max_analyze:
            deferred = keep[max_analyze:] + deferred
            keep = keep[:max_analyze]
        return keep, deferred

    def analyze(self, search_id: int, progress=None, max_analyze: int | None = None,
                prefilter: bool | None = None) -> dict:
        cfg_search = self.cfg.get("search", {})
        if max_analyze is None:
            max_analyze = int(cfg_search.get("max_analyze", 60) or 0)
        if prefilter is None:
            prefilter = bool(cfg_search.get("prefilter", True))
        with self.log.run("analyze", {"search_id": search_id}) as run:
            jobs = self.db.query(
                "SELECT j.* FROM job j JOIN search_result sr ON sr.job_id = j.id"
                " WHERE sr.search_id = ? AND j.duplicate_of IS NULL AND j.analysis_status IN ('pending', 'failed')",
                (search_id,))
            counts = {"ok": 0, "not_job": 0, "failed": 0, "duplicates": 0, "skipped": 0}
            selected, deferred = self._prefilter_and_cap(search_id, jobs, max_analyze, prefilter)
            for job in deferred:
                self.db.execute("UPDATE job SET analysis_status = 'skipped' WHERE id = ?", (job["id"],))
            counts["skipped"] = len(deferred)
            if deferred:
                run.emit("analyze_prefiltered", skipped=len(deferred), analyzed=len(selected), max_analyze=max_analyze)

            def work(job):
                data = (f"<vacante>\nFecha de hoy: {now()[:10]}\nPublicada: {job['posted_at'] or 'sin dato'}\n"
                        f"Título: {job['title'] or ''}\nEmpresa: {job['company'] or ''}\n"
                        f"Ubicación: {job['location'] or ''}\nURL: {job['url']}\n\n"
                        f"{job['description'][:MAX_DESC]}\n</vacante>")
                return self.claude.run("extract_job", data, run)

            with ThreadPoolExecutor(max_workers=self.cfg["claude"]["concurrency"]) as ex:
                futs = {ex.submit(work, j): j for j in selected}
                for i, fut in enumerate(as_completed(futs), start=1):
                    job = futs[fut]
                    try:
                        result = self._save_analysis(job, fut.result())
                        counts[result] += 1
                    except LLMAuthError:
                        for f in futs:
                            f.cancel()
                        raise
                    except LLMError:
                        self.db.execute("UPDATE job SET analysis_status = 'failed' WHERE id = ?", (job["id"],))
                        counts["failed"] += 1
                    if progress:
                        progress(i, len(selected))
            cv = self.active_cv()
            if cv:
                with run.step("scoring.rescore") as st:
                    st.set(matches=self._rescore(cv["id"]))
            run.emit("analyze_summary", **counts)
            return {**counts, "total": len(jobs), "run_id": run.id}

    def skipped_count(self, search_id: int) -> int:
        """Vacantes de esta búsqueda que quedaron fuera del análisis (pre-filtro o tope)."""
        row = self.db.one(
            "SELECT COUNT(*) AS n FROM job j JOIN search_result sr ON sr.job_id = j.id"
            " WHERE sr.search_id = ? AND j.duplicate_of IS NULL AND j.analysis_status = 'skipped'",
            (search_id,))
        return row["n"]

    def analyze_skipped(self, search_id: int, progress=None) -> dict:
        """Analiza las vacantes omitidas de esta búsqueda, sin pre-filtro ni tope."""
        self.db.execute(
            "UPDATE job SET analysis_status = 'pending' WHERE analysis_status = 'skipped' AND id IN"
            " (SELECT job_id FROM search_result WHERE search_id = ?)", (search_id,))
        return self.analyze(search_id, progress=progress, max_analyze=0, prefilter=False)

    def _save_analysis(self, job: dict, a: dict) -> str:
        if job["source"].startswith("api:"):
            meta = json.loads(job.get("raw_json") or "{}").get("_lazarus", {})
            a = dict(a)
            if meta.get("modality") in MODALITIES:
                a["modality"] = meta["modality"]
            # La IA no puede convertir una región o una ubicación desconocida en un país confirmado.
            a["country"] = job.get("country")
            employment = normalize.norm_text(meta.get("employment_type"))
            types = {"full time": "full_time", "part time": "part_time", "contract": "contract", "internship": "internship"}
            if employment in types:
                a["employment_type"] = types[employment]
        sal = a.get("salary") or {}
        self.db.execute(
            "INSERT OR REPLACE INTO job_analysis (job_id, is_job_posting, skills_required_json, skills_nice_json,"
            " seniority, modality, country, city, language, years_min, salary_min, salary_max, salary_currency,"
            " salary_period, posted_on, employment_type, field, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job["id"], int(bool(a.get("is_job_posting"))),
             json.dumps(normalize.canon_skills(a.get("skills_required")), ensure_ascii=False),
             json.dumps(normalize.canon_skills(a.get("skills_nice")), ensure_ascii=False),
             a.get("seniority"), a.get("modality"), (a.get("country") or "").upper() or None, a.get("city"),
             a.get("language"), a.get("years_min"), sal.get("min"), sal.get("max"), sal.get("currency"),
             sal.get("period"), normalize.posted_on(job, a), a.get("employment_type"), a.get("field"), now()))
        if a.get("is_closed") or normalize.looks_closed(job["description"]):
            self.db.execute("UPDATE job SET closed = 1, closed_checked_at = ? WHERE id = ?", (now(), job["id"]))
        if not a.get("is_job_posting"):
            self.db.execute("UPDATE job SET analysis_status = 'not_job' WHERE id = ?", (job["id"],))
            return "not_job"
        title = job["title"] or a.get("title")
        company = job["company"] or a.get("company")
        country = job["country"] or (a.get("country") or "").upper() or None
        self.db.execute("UPDATE job SET analysis_status = 'ok', title = ?, company = ?, country = ? WHERE id = ?",
                        (title, company, country, job["id"]))
        if not job["dedup_key"] and normalize.assign_dedup(self.db, job["id"], title, company, country):
            return "duplicates"
        return "ok"

    def _rescore(self, cv_id: int) -> int:
        prof = self.db.one("SELECT skills_json, seniority FROM cv_profile WHERE cv_id = ?", (cv_id,))
        if not prof:
            return 0
        cv_skills = json.loads(prof["skills_json"])
        rows = self.db.query(
            "SELECT a.*, (SELECT s.country FROM search s JOIN search_result sr ON sr.search_id = s.id"
            "  WHERE sr.job_id = a.job_id ORDER BY s.id DESC LIMIT 1) AS search_country"
            " FROM job_analysis a JOIN job j ON j.id = a.job_id"
            " WHERE a.is_job_posting = 1 AND j.duplicate_of IS NULL")
        for r in rows:
            sc, bd = scoring.score(cv_skills, prof["seniority"], json.loads(r["skills_required_json"]),
                                   json.loads(r["skills_nice_json"]), r["seniority"], r["modality"],
                                   r["country"], r["search_country"])
            self.db.execute(
                "INSERT INTO match (cv_id, job_id, search_country, score, breakdown_json, created_at)"
                " VALUES (?,?,?,?,?,?) ON CONFLICT(cv_id, job_id) DO UPDATE SET"
                " reasons_json = CASE WHEN match.breakdown_json = excluded.breakdown_json"
                "   THEN match.reasons_json ELSE NULL END,"
                " score = excluded.score, breakdown_json = excluded.breakdown_json,"
                " search_country = excluded.search_country",
                (cv_id, r["job_id"], r["search_country"], sc, json.dumps(bd, ensure_ascii=False), now()))
        self.db.execute("DELETE FROM setting WHERE key = ?", (f"cv_affinity_pending.{cv_id}",))
        return len(rows)

    # --------------------------------------------------------------- ranking
    def search_counts(self, search_id: int) -> dict:
        """Resumen para presentar una búsqueda: cuántas se encontraron, analizaron y con qué afinidad.

        Bandas de afinidad sobre el CV activo: alta (>=60), media (40-59), baja (<40).
        'with_affinity' = media + alta (>=40)."""
        base = ("FROM job j JOIN search_result sr ON sr.job_id = j.id"
                " WHERE sr.search_id = ? AND j.duplicate_of IS NULL")

        def c(extra: str = "") -> int:
            return self.db.one(f"SELECT COUNT(*) AS n {base} {extra}", (search_id,))["n"]

        out = {"found": c(), "analyzed": c("AND j.analysis_status = 'ok'"),
               "not_job": c("AND j.analysis_status = 'not_job'"),
               "skipped": c("AND j.analysis_status = 'skipped'"),
               "failed": c("AND j.analysis_status = 'failed'"),
               "pending": c("AND j.analysis_status = 'pending'"),
               "affinity_high": 0, "affinity_mid": 0, "affinity_low": 0, "with_affinity": 0}
        cv = self.active_cv()
        if cv:
            for row in self.db.query(
                    "SELECT m.score FROM match m JOIN job j ON j.id = m.job_id"
                    " JOIN search_result sr ON sr.job_id = j.id"
                    " WHERE sr.search_id = ? AND m.cv_id = ? AND j.duplicate_of IS NULL",
                    (search_id, cv["id"])):
                s = row["score"]
                if s >= 60:
                    out["affinity_high"] += 1
                elif s >= 40:
                    out["affinity_mid"] += 1
                else:
                    out["affinity_low"] += 1
            out["with_affinity"] = out["affinity_high"] + out["affinity_mid"]
        return out

    def ranking(self, search_id: int | None = None, other_countries: bool = True,
                remote_only: bool | None = None, my_level_only: bool | None = None,
                max_age_days: int | None = None, include_undated: bool = True,
                include_closed: bool = False, include_hidden: bool = False,
                modalities: list[str] | None = None, part_time_only: bool | None = None,
                include_unknown_modality: bool = True, languages: list[str] | None = None,
                sector: str | None = None, include_other_fields: bool = False) -> list[dict]:
        """Ofertas ordenadas por afinidad. Con other_countries=False y una búsqueda con país,
        oculta las ofertas de otros países (las de país desconocido se muestran)."""
        cv = self.active_cv()
        if not cv:
            return []
        sql = ("SELECT m.id AS match_id, m.score, m.breakdown_json, m.reasons_json, j.id AS job_id, j.title,"
               " j.company, j.location, j.country, j.url, j.source, j.closed, a.modality, a.seniority, a.language,"
               " a.employment_type, a.city, a.country AS analysis_country, j.raw_json,"
               " a.posted_on, t.status AS tracking"
               " FROM match m JOIN job j ON j.id = m.job_id JOIN job_analysis a ON a.job_id = j.id"
               " LEFT JOIN job_tracking t ON t.job_id = j.id"
               " WHERE m.cv_id = ? AND j.duplicate_of IS NULL")
        params: list = [cv["id"]]
        if search_id:
            sql += " AND j.id IN (SELECT job_id FROM search_result WHERE search_id = ?)"
            params.append(search_id)
            srow = self.db.one("SELECT country, location, remote, level, modalities, part_time, options_json FROM search WHERE id = ?",
                               (search_id,)) or {}
            if modalities is None and remote_only is None:
                modalities = json.loads(srow.get("modalities") or "[]") or None
            if part_time_only is None:
                part_time_only = bool(srow.get("part_time"))
            level = srow.get("level")
            if my_level_only is None:
                my_level_only = bool(level)
            if my_level_only and level in scoring.LEVELS:
                # Oculta posiciones de un nivel superior al buscado o que piden más años de los que tiene el CV.
                above = scoring.LEVELS[scoring.LEVELS.index(level) + 1:]
                if above:
                    sql += f" AND COALESCE(a.seniority, 'unknown') NOT IN ({','.join('?' * len(above))})"
                    params.extend(above)
                years = (cv.get("profile") or {}).get("years_experience")
                if years is not None:
                    sql += " AND (a.years_min IS NULL OR a.years_min <= ?)"
                    params.append(float(years) + 1)
            opts = json.loads(srow.get("options_json") or "{}")
            if languages is None:
                languages = opts.get("languages") or None
            if sector is None:
                sector = opts.get("sector")
            country = srow.get("country")
            if country and not other_countries:
                sql += " AND (COALESCE(a.country, j.country) IS NULL OR COALESCE(a.country, j.country) = ?)"
                params.append(country)
        if not include_closed:
            sql += " AND j.closed = 0"
        if not include_hidden:
            sql += " AND COALESCE(t.status, '') NOT IN ('no_me_gusta', 'no_mostrar')"
        if remote_only:
            modalities = ["remote"]
        if modalities:
            ph = ",".join("?" * len(modalities))
            sql += (f" AND (a.modality IN ({ph}) OR COALESCE(a.modality, 'unknown') = 'unknown')"
                    if include_unknown_modality else f" AND a.modality IN ({ph})")
            params.extend(modalities)
        if part_time_only:
            sql += (" AND (a.employment_type = 'part_time' OR COALESCE(a.employment_type, 'unknown') = 'unknown')"
                    if include_unknown_modality else " AND a.employment_type = 'part_time'")
        languages = [lang for lang in (languages or []) if lang in ("es", "en", "pt")]
        if languages:
            # Incluye las de idioma desconocido para no ocultar vacantes sin ese dato.
            ph = ",".join("?" * len(languages))
            sql += f" AND (a.language IN ({ph}) OR a.language IS NULL)"
            params.extend(languages)
        if sector and sector != "general" and not include_other_fields:
            # Si se buscó en un área concreta, ocultar vacantes de otra área (p. ej. SOC administrativo
            # cuando se buscó en tecnología). Se incluyen las de área desconocida (datos viejos).
            sql += " AND (a.field = ? OR a.field IS NULL)"
            params.append(sector)
        if max_age_days:
            since_day = (datetime.now(timezone.utc).date() - timedelta(days=max_age_days)).isoformat()
            sql += " AND (a.posted_on >= ?" + (" OR a.posted_on IS NULL)" if include_undated else ")")
            params.append(since_day)
        rows = self.db.query(sql + " ORDER BY m.score DESC, j.id DESC", params)
        if search_id:
            options = json.loads(srow.get("options_json") or "{}")
            targets = options.get("zones") or [srow.get("location") or ""]
            if options.get("strict_location") and any(targets):
                rows = [r for r in rows if r["modality"] == "remote" or
                        (location_matches(targets, r["city"], r["location"])
                         and (not srow.get("country") or
                              (r["analysis_country"] or r["country"] or "").upper() == srow["country"]))]
        ranked = []
        for r in rows:
            raw = json.loads(r.pop("raw_json") or "{}") if r["source"].startswith("api:") else {}
            r.pop("raw_json", None)
            expires = raw.get("_lazarus", {}).get("expires_at")
            if expires and datetime.fromisoformat(expires) <= datetime.now(timezone.utc):
                r["closed"] = 1
                self.db.execute("UPDATE job SET closed = 1 WHERE id = ?", (r["job_id"],))
                if not include_closed:
                    continue
            r["location_unconfirmed"] = raw.get("_lazarus", {}).get("eligibility") == "unknown"
            r["breakdown"] = json.loads(r.pop("breakdown_json"))
            r["reasons"] = json.loads(r.pop("reasons_json")) if r["reasons_json"] else None
            ranked.append(r)
        return ranked

    def explain(self, match_ids: list[int], search_id: int | None = None) -> dict:
        cv = self.active_cv()
        with self.log.run("explain", {"matches": len(match_ids), "search_id": search_id}) as run:
            if not cv:
                raise ValueError("No hay un CV activo")
            perfil = json.dumps(cv["profile"], ensure_ascii=False)

            def work(mid):
                m = self.db.one(
                    "SELECT m.score, m.breakdown_json, j.title, j.company, a.* FROM match m"
                    " JOIN job j ON j.id = m.job_id JOIN job_analysis a ON a.job_id = j.id WHERE m.id = ?", (mid,))
                vac = {k: m[k] for k in ("title", "company", "seniority", "modality", "country", "city", "years_min")}
                vac["skills_required"] = json.loads(m["skills_required_json"])
                vac["skills_nice"] = json.loads(m["skills_nice_json"])
                data = (f"<perfil>\n{perfil}\n</perfil>\n<vacante>\n{json.dumps(vac, ensure_ascii=False)}\n</vacante>\n"
                        f"<score>\n{json.dumps({'score': m['score'], **json.loads(m['breakdown_json'])}, ensure_ascii=False)}\n</score>")
                return mid, self.claude.run("explain_match", data, run)

            done = failed = 0
            with ThreadPoolExecutor(max_workers=self.cfg["claude"]["concurrency"]) as ex:
                for fut in as_completed([ex.submit(work, mid) for mid in match_ids]):
                    try:
                        mid, res = fut.result()
                        self.db.execute("UPDATE match SET reasons_json = ? WHERE id = ?",
                                        (json.dumps(res, ensure_ascii=False), mid))
                        done += 1
                    except LLMAuthError:
                        raise
                    except LLMError:
                        failed += 1
            return {"done": done, "failed": failed, "run_id": run.id}

    def explain_top(self, search_id: int) -> dict:
        n = self.cfg["claude"]["explain_top_n"]
        ids = [r["match_id"] for r in self.ranking(search_id)[:n] if not r["reasons"]]
        return self.explain(ids, search_id) if ids else {"done": 0, "failed": 0, "run_id": None}

    # ----------------------------------------------------------------- cartas
    def generate_letter(self, match_id: int, language: str | None = None) -> dict:
        with self.log.run("cover_letter", {"match_id": match_id, "language": language}) as run:
            m = self.db.one(
                "SELECT m.cv_id, m.reasons_json, j.title, j.company, j.description, a.language AS job_language"
                " FROM match m JOIN job j ON j.id = m.job_id JOIN job_analysis a ON a.job_id = j.id WHERE m.id = ?",
                (match_id,))
            if not m:
                raise ValueError("No existe esa vacante en el ranking")
            cv = self.db.one("SELECT text FROM cv WHERE id = ?", (m["cv_id"],))
            lang = language or m["job_language"] or "es"
            reasons = json.loads(m["reasons_json"])["reasons"] if m["reasons_json"] else []
            data = (f"<cv>\n{cv['text']}\n</cv>\n<vacante>\nPuesto: {m['title'] or ''}\nEmpresa: {m['company'] or ''}\n\n"
                    f"{m['description'][:12000]}\n</vacante>\n<razones>\n{json.dumps(reasons, ensure_ascii=False)}\n</razones>\n"
                    f"<idioma>{lang}</idioma>")
            letter = self.claude.run("cover_letter", data, run)
            body = to_text(letter)
            letter_id = self.db.execute(
                "INSERT INTO cover_letter (match_id, language, body_md, created_at) VALUES (?,?,?,?)",
                (match_id, lang, body, now())).lastrowid
            return {"letter_id": letter_id, "body": body, "language": lang, "run_id": run.id}

    def save_letter(self, letter_id: int, body: str) -> None:
        self.db.execute("UPDATE cover_letter SET body_md = ? WHERE id = ?", (body, letter_id))

    def letters_for(self, match_id: int) -> list[dict]:
        return self.db.query("SELECT * FROM cover_letter WHERE match_id = ? ORDER BY id DESC", (match_id,))

    # ---------------------------------------------------- posición y empresa
    def job_detail(self, job_id: int) -> dict:
        job = self.db.one("SELECT j.*, a.skills_required_json, a.skills_nice_json, a.seniority, a.modality,"
                          " a.language, a.country AS a_country FROM job j LEFT JOIN job_analysis a ON a.job_id = j.id"
                          " WHERE j.id = ?", (job_id,))
        if not job:
            raise ValueError("No existe esa posición")
        job["skills_required"] = json.loads(job["skills_required_json"] or "[]")
        job["skills_nice"] = json.loads(job["skills_nice_json"] or "[]")
        return job

    def _position_block(self, job: dict, max_chars: int = 12000) -> str:
        return (f"<posicion>\nPuesto: {job['title'] or ''}\nEmpresa: {job['company'] or ''}\n"
                f"Ubicación: {job['location'] or job['a_country'] or ''}\n"
                f"Requisitos: {', '.join(job['skills_required'])}\nDeseables: {', '.join(job['skills_nice'])}\n\n"
                f"{job['description'][:max_chars]}\n</posicion>")

    def get_company_research(self, company: str | None) -> dict | None:
        if not company:
            return None
        row = self.db.one("SELECT result_json, created_at FROM company_research WHERE company_key = ?",
                          (normalize.norm_company(company),))
        if not row:
            return None
        return {**json.loads(row["result_json"]), "created_at": row["created_at"]}

    def research_company(self, job_id: int) -> dict:
        """Investiga la empresa de una posición con búsqueda web abierta y la resume con Claude.
        Solo información de la empresa; sin datos personales de empleados."""
        job = self.job_detail(job_id)
        company = job["company"]
        with self.log.run("company_research", {"job_id": job_id}) as run:
            if not company:
                raise ValueError("La posición no indica el nombre de la empresa")
            ok, why = self.firecrawl.available()
            if not ok:
                raise ValueError(why)
            country = COUNTRY_NAMES.get((job["country"] or job["a_country"] or "").upper(), "")
            queries = [f'"{company}" empresa {country}'.strip(), f'"{company}" opiniones empleados',
                       f'"{company}" noticias']
            sources, credits = self.firecrawl.research(queries, run)
            usage.record(self.db, "firecrawl", "research", credits, run.id)
            if not sources:
                raise ValueError(f"No encontré información pública sobre {company}")
            fuentes = "\n\n".join(f"[{i}] {s['title']}\nURL: {s['url']}\n{s['text']}" for i, s in enumerate(sources, 1))
            data = (f"<empresa>\nEmpresa: {company}\nPosición: {job['title'] or ''}\nPaís: {country}\n</empresa>\n"
                    f"<fuentes>\n{fuentes}\n</fuentes>")
            result = self.claude.run("company_research", data, run)
            known = {s["url"] for s in sources}
            result["sources"] = [s for s in result.get("sources", []) if s.get("url") in known]
            self.db.execute(
                "INSERT INTO company_research (company_key, company, result_json, created_at) VALUES (?,?,?,?)"
                " ON CONFLICT(company_key) DO UPDATE SET result_json = excluded.result_json,"
                " created_at = excluded.created_at",
                (normalize.norm_company(company), company, json.dumps(result, ensure_ascii=False), now()))
            return result

    def get_salary_guide(self, job_id: int) -> dict | None:
        raw = self.get_setting(f"salary_guide.{job_id}")
        try:
            return json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return None

    def salary_guide(self, job_id: int) -> dict:
        """Sugiere la remuneración bruta a pedir para una posición, con datos de mercado de los
        últimos ~6 meses (búsqueda web) en LATAM y conversión aproximada a USD."""
        job = self.job_detail(job_id)
        cv = self.active_cv()
        with self.log.run("salary_guide", {"job_id": job_id}) as run:
            ok, why = self.firecrawl.available()
            if not ok:
                raise ValueError(why)
            title = job["title"] or ""
            if not title:
                raise ValueError("La posición no tiene un título para estimar el salario.")
            country_code = (job["country"] or job.get("a_country") or "").upper()
            country = COUNTRY_NAMES.get(country_code, country_code)
            seniority = job.get("seniority") or ""
            remote = job.get("modality") == "remote"
            queries = [f"sueldo {title} {country}".strip(), f"salario {title} {seniority} {country}".strip()]
            queries.append(f"{title} salary LATAM remoto" if remote else f"salario {title} LATAM")
            sources, credits = self.firecrawl.research(queries, run)
            usage.record(self.db, "firecrawl", "research", credits, run.id)
            if not sources:
                raise ValueError("No encontré datos de mercado de salarios para esta posición.")
            fuentes = "\n\n".join(f"[{i}] {s['title']}\nURL: {s['url']}\n{s['text']}" for i, s in enumerate(sources, 1))
            prof = (cv or {}).get("profile") or {}
            data = (f"<posicion>\nPuesto: {title}\nPaís: {country or 'sin dato'}\n"
                    f"Seniority de la vacante: {seniority or 'sin dato'}\n"
                    f"Modalidad: {'remota' if remote else (job.get('modality') or 'sin dato')}\n"
                    f"Skills pedidas: {', '.join(job.get('skills_required', [])[:15])}\n"
                    f"Fecha de hoy: {now()[:10]}\n"
                    f"Tu seniority: {prof.get('seniority', 'sin dato')}\n"
                    f"Tus años de experiencia: {prof.get('years_experience', 'sin dato')}\n"
                    f"Tus skills: {', '.join((prof.get('skills') or [])[:15])}\n</posicion>\n"
                    f"<fuentes>\n{fuentes}\n</fuentes>")
            result = self.claude.run("salary_guide", data, run)
            known = {s["url"] for s in sources}
            result["sources"] = [s for s in result.get("sources", []) if s.get("url") in known]
            self.set_setting(f"salary_guide.{job_id}", json.dumps(result, ensure_ascii=False))
            return result

    def mock_questions(self, job_id: int) -> list[str]:
        """Genera preguntas de entrevista para un simulacro por texto."""
        job = self.job_detail(job_id)
        with self.log.run("mock_questions", {"job_id": job_id}) as run:
            result = self.claude.run("mock_questions", self._position_block(job), run)
            return [q for q in (result.get("questions") or []) if isinstance(q, str) and q.strip()]

    def mock_feedback(self, job_id: int, question: str, answer: str) -> dict:
        """Evalúa la respuesta del candidato a una pregunta del simulacro: puntaje y feedback."""
        job = self.job_detail(job_id)
        cv = self.active_cv()
        prof = (cv or {}).get("profile") or {}
        with self.log.run("mock_feedback", {"job_id": job_id}) as run:
            data = (f"{self._position_block(job)}\n<pregunta>\n{question}\n</pregunta>\n"
                    f"<respuesta>\n{(answer or '')[:4000]}\n</respuesta>\n"
                    f"<perfil>\nResumen: {prof.get('summary', '')}\n"
                    f"Skills: {', '.join((prof.get('skills') or [])[:15])}\n</perfil>")
            return self.claude.run("mock_feedback", data, run)

    def get_ats_check(self, job_id: int) -> dict | None:
        raw = self.get_setting(f"ats_check.{job_id}")
        try:
            return json.loads(raw) if raw else None
        except json.JSONDecodeError:
            return None

    def ats_check(self, job_id: int) -> dict:
        """Evalúa qué tan bien pasa el CV el filtro ATS de una posición: score, keywords presentes y
        faltantes, problemas de formato y sugerencias."""
        cv = self.active_cv()
        job = self.job_detail(job_id)
        with self.log.run("ats_check", {"job_id": job_id}) as run:
            if not cv:
                raise ValueError("No hay un CV cargado")
            data = f"<cv>\n{cv['text']}\n</cv>\n{self._position_block(job)}"
            result = self.claude.run("ats_check", data, run)
            self.set_setting(f"ats_check.{job_id}", json.dumps(result, ensure_ascii=False))
            return result

    def get_tailored_cv(self, job_id: int) -> dict | None:
        cv = self.active_cv()
        if not cv:
            return None
        row = self.db.one("SELECT result_json, created_at FROM tailored_cv WHERE cv_id = ? AND job_id = ?"
                          " ORDER BY id DESC LIMIT 1", (cv["id"], job_id))
        return {**json.loads(row["result_json"]), "created_at": row["created_at"]} if row else None

    def get_cv_extras(self, job_id: int) -> list[dict]:
        """Experiencia que el usuario confirmó tener (a partir de las sugerencias del ATS)."""
        raw = self.get_setting(f"cvm_extra.{job_id}")
        try:
            return json.loads(raw) if raw else []
        except json.JSONDecodeError:
            return []

    def set_cv_extras(self, job_id: int, items: list[dict]) -> None:
        """Guarda la experiencia confirmada por el usuario para esta posición. Cada item: {item, detail}."""
        clean = [{"item": str(i.get("item", "")).strip(), "detail": str(i.get("detail", "")).strip()}
                 for i in (items or []) if str(i.get("item", "")).strip()]
        self.set_setting(f"cvm_extra.{job_id}", json.dumps(clean, ensure_ascii=False))

    def tailor_cv(self, job_id: int) -> dict:
        """CV adaptado a la posición, solo con hechos del CV original (más la experiencia que el
        usuario haya confirmado explícitamente en 'experiencia confirmada')."""
        cv = self.active_cv()
        job = self.job_detail(job_id)
        with self.log.run("tailor_cv", {"job_id": job_id}) as run:
            if not cv:
                raise ValueError("No hay un CV cargado")
            m = self.db.one("SELECT breakdown_json FROM match WHERE cv_id = ? AND job_id = ?", (cv["id"], job_id))
            bd = json.loads(m["breakdown_json"]) if m else {}
            analisis = {"coinciden": bd.get("skills_matched", []), "faltan": bd.get("skills_missing_required", [])}
            data = (f"<cv>\n{cv['text']}\n</cv>\n{self._position_block(job)}\n"
                    f"<analisis>\n{json.dumps(analisis, ensure_ascii=False)}\n</analisis>")
            extras = self.get_cv_extras(job_id)
            if extras:
                lineas = "\n".join(f"- {e['item']}" + (f": {e['detail']}" if e.get("detail") else "") for e in extras)
                data += f"\n<experiencia_confirmada>\n{lineas}\n</experiencia_confirmada>"
            result = self.claude.run("tailor_cv", data, run)
            self.db.execute("INSERT INTO tailored_cv (cv_id, job_id, result_json, created_at) VALUES (?,?,?,?)",
                            (cv["id"], job_id, json.dumps(result, ensure_ascii=False), now()))
            return result

    def add_job_from_text(self, text: str, title: str | None = None, company: str | None = None) -> int:
        """Agrega una posición desde el texto que pega el usuario, la revisa y la puntúa. Devuelve job_id."""
        text = (text or "").strip()
        if len(text) < 50:
            raise ValueError("Pegá el texto de la vacante (al menos unas líneas).")
        with self.log.run("job_from_text", {"chars": len(text)}) as run:
            url = f"manual://{hashlib.sha1(text.encode('utf-8')).hexdigest()[:16]}"
            rj = RawJob(source="manual", url=url, description=text[:MAX_DESC],
                        title=(title or None), company=(company or None))
            job_id, is_new = normalize.insert_job(self.db, rj)
            if not is_new and self.db.one("SELECT 1 FROM job_analysis WHERE job_id = ?", (job_id,)):
                return job_id
            job = self.db.one("SELECT * FROM job WHERE id = ?", (job_id,))
            data = (f"<vacante>\nFecha de hoy: {now()[:10]}\n"
                    f"Título: {job['title'] or title or ''}\nEmpresa: {job['company'] or company or ''}\n"
                    f"URL: (texto pegado por el usuario)\n\n{job['description'][:MAX_DESC]}\n</vacante>")
            result = self._save_analysis(job, self.claude.run("extract_job", data, run))
            if result == "not_job":
                raise ValueError("El texto no parece una vacante de empleo. Pegá la descripción completa de la posición.")
            cv = self.active_cv()
            if cv:
                self._rescore(cv["id"])
            return job_id

    def add_job_from_url(self, url: str) -> int:
        """Agrega una posición desde un link que trae el usuario y la revisa. Devuelve job_id."""
        url = url.strip()
        if not url.startswith("http"):
            url = "https://" + url
        host = normalize.host_of(url)
        with self.log.run("job_from_url", {"host": host}) as run:
            if "linkedin.com" in host:
                m = re.search(r"currentJobId=(\d+)", url) or re.search(r"/jobs/view/(?:[^/?]*-)?(\d+)", url)
                if not m:
                    raise ValueError("No reconozco ese link de LinkedIn. Usa el link de la posición (…/jobs/view/…).")
                url = f"https://www.linkedin.com/jobs/view/{m.group(1)}"
            existing = self.db.one("SELECT id FROM job WHERE url = ?", (normalize.canonical_url(url),))
            if existing and self.db.one("SELECT 1 FROM job_analysis WHERE job_id = ?", (existing["id"],)):
                return existing["id"]
            if "linkedin.com" in host:
                ok, why = self.brightdata.available("linkedin")
                if not ok:
                    raise ValueError(why)
                rj = self.brightdata.collect_url("linkedin", url, run)
                usage.record(self.db, "brightdata", "url", 1, run.id)
                if not rj:
                    raise ValueError("Bright Data no pudo leer esa posición de LinkedIn")
            else:
                ok, why = self.firecrawl.available()
                if not ok:
                    raise ValueError(why)
                md, credits = self.firecrawl.scrape_one(url, run)
                usage.record(self.db, "firecrawl", "url", credits, run.id)
                if not md:
                    raise ValueError("La página no tiene texto que se pueda leer")
                rj = RawJob(source=f"web:{host}", url=url, description=md)
            job_id, _ = normalize.insert_job(self.db, rj)
            job = self.db.one("SELECT * FROM job WHERE id = ?", (job_id,))
            data = (f"<vacante>\nFecha de hoy: {now()[:10]}\nPublicada: {job['posted_at'] or 'sin dato'}\n"
                    f"Título: {job['title'] or ''}\nEmpresa: {job['company'] or ''}\n"
                    f"Ubicación: {job['location'] or ''}\nURL: {job['url']}\n\n{job['description'][:MAX_DESC]}\n</vacante>")
            result = self._save_analysis(job, self.claude.run("extract_job", data, run))
            if result == "not_job":
                raise ValueError("Esa página no parece una posición de empleo")
            cv = self.active_cv()
            if cv:
                self._rescore(cv["id"])
            return job_id

    def positions_for_interview(self, only_tracked: bool = False) -> list[dict]:
        """Favoritas y aplicadas primero; después las recomendadas y las agregadas por link, sin repetir."""
        tracked = [{**r, "score": r.get("score")} for r in self.tracked(["favorito", "aplicado"])]
        if only_tracked:
            return tracked
        rows = [r for r in self.ranking() if r["job_id"] not in {t["job_id"] for t in tracked}]
        rows = tracked + rows
        seen = {r["job_id"] for r in rows}
        extra = self.db.query(
            "SELECT j.id AS job_id, j.title, j.company, j.url FROM job j JOIN job_analysis a ON a.job_id = j.id"
            " WHERE a.is_job_posting = 1 AND j.id NOT IN (SELECT job_id FROM search_result) ORDER BY j.id DESC")
        return [r for r in extra if r["job_id"] not in seen] + rows

    def get_interview_prep(self, job_id: int) -> dict | None:
        cv = self.active_cv()
        if not cv:
            return None
        row = self.db.one("SELECT result_json, created_at FROM interview_prep WHERE cv_id = ? AND job_id = ?"
                          " ORDER BY id DESC LIMIT 1", (cv["id"], job_id))
        return {**json.loads(row["result_json"]), "created_at": row["created_at"]} if row else None

    def interview_prep(self, job_id: int) -> dict:
        cv = self.active_cv()
        job = self.job_detail(job_id)
        with self.log.run("interview_prep", {"job_id": job_id}) as run:
            if not cv:
                raise ValueError("No hay un CV cargado")
            research = self.get_company_research(job["company"])
            empresa = json.dumps({k: v for k, v in (research or {}).items() if k not in ("sources", "created_at")},
                                 ensure_ascii=False)
            data = f"<cv>\n{cv['text']}\n</cv>\n{self._position_block(job)}\n<empresa>\n{empresa}\n</empresa>"
            result = self.claude.run("interview_prep", data, run)
            self.db.execute("INSERT INTO interview_prep (cv_id, job_id, result_json, created_at) VALUES (?,?,?,?)",
                            (cv["id"], job_id, json.dumps(result, ensure_ascii=False), now()))
            for i, stage in enumerate(result.get("stages", [])):
                self.db.execute(
                    "INSERT INTO interview_stage (cv_id, job_id, name, position, updated_at) VALUES (?,?,?,?,?)"
                    " ON CONFLICT(cv_id, job_id, name) DO UPDATE SET position = excluded.position",
                    (cv["id"], job_id, stage["name"], i, now()))
            return result

    # ------------------------------------------------- etapas del proceso
    def interview_stages(self, job_id: int) -> list[dict]:
        """Etapas del proceso (del plan generado y las que agregó el usuario), en orden, con notas y estado."""
        cv = self.active_cv()
        if not cv:
            return []
        prep = self.get_interview_prep(job_id) or {}
        plan = {s["name"]: s for s in prep.get("stages", [])}
        rows = self.db.query("SELECT * FROM interview_stage WHERE cv_id = ? AND job_id = ? ORDER BY position, rowid",
                             (cv["id"], job_id))
        out = []
        for r in rows:
            out.append({"name": r["name"], "status": r["status"], "notes": r["notes"],
                        "plan": plan.get(r["name"]) or CATALOG_BY_NAME.get(r["name"]),
                        "deep": json.loads(r["result_json"]) if r["result_json"] else None})
        return out

    def set_stages(self, job_id: int, names: list[str]) -> list[str]:
        """Deja en el proceso las etapas elegidas, en el orden típico; las propias van al final.
        Una etapa quitada que ya tiene notas o preparación se conserva para no perder trabajo. Devuelve las conservadas."""
        cv = self.active_cv()
        if not cv:
            raise ValueError("No hay un CV cargado")
        order = {c["name"]: i for i, c in enumerate(STAGE_CATALOG)}
        names = [n.strip() for n in names if n.strip()]
        for n in names:
            pos = order.get(n, 50 + names.index(n))
            self.db.execute("INSERT INTO interview_stage (cv_id, job_id, name, position, updated_at) VALUES (?,?,?,?,?)"
                            " ON CONFLICT(cv_id, job_id, name) DO UPDATE SET position = excluded.position",
                            (cv["id"], job_id, n, pos, now()))
        kept = []
        for r in self.db.query("SELECT name, notes, result_json, status FROM interview_stage WHERE cv_id = ? AND job_id = ?",
                               (cv["id"], job_id)):
            if r["name"] in names:
                continue
            if r["notes"].strip() or r["result_json"] or r["status"] == "hecha":
                kept.append(r["name"])
            else:
                self.db.execute("DELETE FROM interview_stage WHERE cv_id = ? AND job_id = ? AND name = ?",
                                (cv["id"], job_id, r["name"]))
        return kept

    def add_stage(self, job_id: int, name: str) -> None:
        cv = self.active_cv()
        name = name.strip()
        if not cv or not name:
            raise ValueError("Escribe el nombre de la etapa")
        self.db.execute("INSERT OR IGNORE INTO interview_stage (cv_id, job_id, name, position, updated_at)"
                        " VALUES (?,?,?,99,?)", (cv["id"], job_id, name, now()))

    def save_stage(self, job_id: int, name: str, status: str, notes: str) -> None:
        cv = self.active_cv()
        self.db.execute("UPDATE interview_stage SET status = ?, notes = ?, updated_at = ? WHERE cv_id = ? AND job_id = ?"
                        " AND name = ?", (status, notes, now(), cv["id"], job_id, name))

    def prepare_stage(self, job_id: int, name: str) -> dict:
        """Preparación a fondo de una etapa, usando las notas de las etapas que el usuario ya tuvo."""
        cv = self.active_cv()
        job = self.job_detail(job_id)
        with self.log.run("interview_stage", {"job_id": job_id}) as run:
            if not cv:
                raise ValueError("No hay un CV cargado")
            stages = self.interview_stages(job_id)
            current = next((s for s in stages if s["name"] == name), {"name": name, "plan": None})
            previous = [{"etapa": s["name"], "notas": s["notes"]} for s in stages
                        if s["name"] != name and (s["status"] == "hecha" or s["notes"].strip())]
            research = self.get_company_research(job["company"]) or {}
            empresa = json.dumps({k: v for k, v in research.items() if k not in ("sources", "created_at")},
                                 ensure_ascii=False)
            etapa = {"nombre": name, **({k: current["plan"][k] for k in ("interviewer", "goal", "format", "evaluates")}
                                        if current.get("plan") else {})}
            data = (f"<cv>\n{cv['text']}\n</cv>\n{self._position_block(job)}\n<empresa>\n{empresa}\n</empresa>\n"
                    f"<etapa>\n{json.dumps(etapa, ensure_ascii=False)}\n</etapa>\n"
                    f"<etapas_anteriores>\n{json.dumps(previous, ensure_ascii=False)}\n</etapas_anteriores>")
            result = self.claude.run("interview_stage", data, run)
            self.db.execute("UPDATE interview_stage SET result_json = ?, updated_at = ? WHERE cv_id = ? AND job_id = ?"
                            " AND name = ?", (json.dumps(result, ensure_ascii=False), now(), cv["id"], job_id, name))
            return result

    def interview_feedback(self, job_id: int, question: str, answer: str, stage: str | None = None) -> dict:
        cv = self.active_cv()
        job = self.job_detail(job_id)
        with self.log.run("interview_feedback", {"job_id": job_id}) as run:
            if not cv:
                raise ValueError("No hay un CV cargado")
            data = (f"{self._position_block(job, 4000)}\n<cv>\n{cv['text']}\n</cv>\n"
                    f"<etapa>{stage or ''}</etapa>\n"
                    f"<pregunta>\n{question}\n</pregunta>\n<respuesta>\n{answer}\n</respuesta>")
            return self.claude.run("interview_feedback", data, run)

    # --------------------------------------------------------- tutor Lazarus
    TUTOR_MAX_SEARCHES = 14
    RESOURCE_TYPES = ("video", "curso", "documentacion")

    @property
    def youtube(self) -> YouTubeSource:
        return YouTubeSource(self.cfg["keys"]["youtube"], self.firecrawl, self.youtube_http)

    def market_gaps(self) -> list[dict]:
        """Habilidades obligatorias que piden las ofertas revisadas y el CV activo no muestra, de más a menos pedidas."""
        from . import metrics
        cv = self.active_cv()
        df = metrics.load_frame(self.db)
        if df.empty:
            return []
        g = metrics.gap(df, (cv["profile"].get("skills", []) if cv else []), threshold=0)
        return g.head(40).to_dict("records")

    def position_gaps(self, job_id: int) -> list[str]:
        """Habilidades obligatorias de una posición que el CV no muestra."""
        cv = self.active_cv()
        if cv:
            m = self.db.one("SELECT breakdown_json FROM match WHERE cv_id = ? AND job_id = ?", (cv["id"], job_id))
            if m:
                return json.loads(m["breakdown_json"]).get("skills_missing_required", [])
        job = self.job_detail(job_id)
        have = set(cv["profile"].get("skills", [])) if cv else set()
        return [s for s in job["skills_required"] if s not in have]

    def _find_videos(self, query: str, lang: str, run) -> list[dict]:
        videos, credits = self.youtube.search(query, run, lang=lang)
        if credits:
            usage.record(self.db, "firecrawl", "tutor", credits, run.id)
        return videos

    def _resolve_resources(self, tasks: list[dict], run) -> dict:
        """Busca recursos reales para las tareas y deja que Claude elija solo entre lo encontrado."""
        yt_mode = self.youtube.mode
        fc_ok = self.firecrawl.available()[0] and not usage.status(self.db, self.cfg)["firecrawl"]["blocked"]
        candidates: list[dict] = []
        seen: dict[str, int] = {}
        searches = 0
        wanted = [t for t in tasks if t.get("type") in self.RESOURCE_TYPES and t.get("search_query")]
        for t in wanted:
            if searches >= self.TUTOR_MAX_SEARCHES:
                break
            try:
                if t["type"] == "video" and yt_mode != "none":
                    found = self._find_videos(t["search_query"], t.get("language", "es"), run)
                    kind = "video"
                elif t["type"] != "video" and fc_ok:
                    found, credits = self.firecrawl.find(t["search_query"], run)
                    usage.record(self.db, "firecrawl", "tutor", credits, run.id)
                    kind = "web"
                else:
                    continue
            except SourceError as exc:
                run.emit("tutor.search_failed", level="WARNING", query=t["search_query"], error=str(exc)[:200])
                continue
            searches += 1
            for f in found:
                if f["url"] not in seen:
                    seen[f["url"]] = len(candidates) + 1
                    candidates.append({"n": len(candidates) + 1, "kind": kind, **f})
        if not candidates:
            return {}
        brief = [{k: t.get(k) for k in ("id", "title", "type", "skill", "language")} for t in wanted]
        cands = [{k: c.get(k) for k in ("n", "title", "url", "channel", "duration", "views", "published", "text")}
                 for c in candidates]
        data = (f"<tareas>\n{json.dumps(brief, ensure_ascii=False)}\n</tareas>\n"
                f"<candidatos>\n{json.dumps(cands, ensure_ascii=False)}\n</candidatos>")
        picks = self.claude.run("learning_resources", data, run)
        by_n = {c["n"]: c for c in candidates}
        ids = {t["id"] for t in wanted}
        out: dict[str, list] = {}
        for t in picks.get("tasks", []):
            if t.get("id") not in ids:
                continue
            chosen = [{**by_n[p["n"]], "why": p.get("why", "")} for p in t.get("picks", []) if p.get("n") in by_n]
            if chosen:  # solo recursos que la app encontró: nunca links escritos por el modelo
                out[t["id"]] = [{k: v for k, v in c.items() if k not in ("n", "text")} for c in chosen]
        return out

    def create_learning_plan(self, inputs: dict) -> int:
        """inputs: skills [{skill, level}], hours, target_date, styles, origin {kind, label, job_id}. Devuelve plan_id."""
        cv = self.active_cv()
        with self.log.run("learning_plan", {"skills": len(inputs.get("skills", [])),
                                            "origin": inputs.get("origin", {}).get("kind")}) as run:
            if not inputs.get("skills"):
                raise ValueError("Elige al menos una habilidad")
            p = cv["profile"] if cv else {}
            perfil = {"roles": p.get("roles", []), "nivel": p.get("seniority"),
                      "anios_experiencia": p.get("years_experience"), "habilidades": p.get("skills", [])}
            prefs = {"horas_por_semana": inputs.get("hours"), "fecha_objetivo": inputs.get("target_date"),
                     "hoy": datetime.now().date().isoformat(), "aprende_mejor_con": inputs.get("styles", [])}
            data = (f"<perfil>\n{json.dumps(perfil, ensure_ascii=False)}\n</perfil>\n"
                    f"<habilidades>\n{json.dumps(inputs['skills'], ensure_ascii=False)}\n</habilidades>\n"
                    f"<preferencias>\n{json.dumps(prefs, ensure_ascii=False)}\n</preferencias>\n"
                    f"<contexto>\n{inputs.get('origin', {}).get('label', '')}\n</contexto>")
            plan = self.claude.run("learning_plan", data, run)
            tasks = [t for w in plan["weeks"] for t in w["tasks"]]
            try:
                resources = self._resolve_resources(tasks, run)
            except (LLMError, SourceError) as exc:  # el plan sirve aunque falten los recursos
                run.emit("tutor.resources_failed", level="WARNING", error=str(exc)[:200])
                resources = {}
            cur = self.db.execute(
                "INSERT INTO learning_plan (cv_id, inputs_json, plan_json, resources_json, created_at)"
                " VALUES (?,?,?,?,?)", (cv["id"] if cv else None, json.dumps(inputs, ensure_ascii=False),
                                        json.dumps(plan, ensure_ascii=False),
                                        json.dumps(resources, ensure_ascii=False), now()))
            run.emit("tutor.plan_saved", resources=sum(len(v) for v in resources.values()))
            return cur.lastrowid

    def learning_plans(self) -> list[dict]:
        rows = self.db.query("SELECT id, inputs_json, created_at FROM learning_plan ORDER BY id DESC")
        for r in rows:
            r["inputs"] = json.loads(r.pop("inputs_json"))
        return rows

    def get_learning_plan(self, plan_id: int) -> dict | None:
        row = self.db.one("SELECT * FROM learning_plan WHERE id = ?", (plan_id,))
        if not row:
            return None
        done = {r["task_id"] for r in self.db.query(
            "SELECT task_id FROM learning_progress WHERE plan_id = ? AND done = 1", (plan_id,))}
        return {"id": row["id"], "created_at": row["created_at"], "inputs": json.loads(row["inputs_json"]),
                "plan": json.loads(row["plan_json"]), "resources": json.loads(row["resources_json"]), "done": done}

    def set_task_done(self, plan_id: int, task_id: str, done: bool) -> None:
        self.db.execute("INSERT INTO learning_progress (plan_id, task_id, done, updated_at) VALUES (?,?,?,?)"
                        " ON CONFLICT(plan_id, task_id) DO UPDATE SET done = excluded.done,"
                        " updated_at = excluded.updated_at", (plan_id, task_id, int(done), now()))

    def tutor_messages(self, plan_id: int) -> list[dict]:
        rows = self.db.query("SELECT * FROM tutor_message WHERE plan_id = ? ORDER BY id", (plan_id,))
        for r in rows:
            r["videos"] = json.loads(r.pop("videos_json"))
        return rows

    def tutor_chat(self, plan_id: int, message: str) -> dict:
        """Responde como Lazarus y agrega videos reales si la respuesta los pide."""
        lp = self.get_learning_plan(plan_id)
        if not lp:
            raise ValueError("No encontré ese plan")
        self.db.execute("INSERT INTO tutor_message (plan_id, role, content, created_at) VALUES (?,?,?,?)",
                        (plan_id, "user", message, now()))
        with self.log.run("tutor_chat", {"plan_id": plan_id}) as run:
            resumen = {"habilidades": [s["skill"] for s in lp["inputs"]["skills"]],
                       "horas_por_semana": lp["inputs"].get("hours"),
                       "semanas": [{"semana": w["week"], "titulo": w["title"],
                                    "tareas": [{"tarea": t["title"], "hecha": t["id"] in lp["done"]}
                                               for t in w["tasks"]]} for w in lp["plan"]["weeks"]]}
            history = [{"rol": m["role"], "texto": m["content"][:1500]} for m in self.tutor_messages(plan_id)[-9:-1]]
            data = (f"<plan>\n{json.dumps(resumen, ensure_ascii=False)}\n</plan>\n"
                    f"<conversacion>\n{json.dumps(history, ensure_ascii=False)}\n</conversacion>\n"
                    f"<mensaje>\n{message}\n</mensaje>")
            result = self.claude.run("tutor_chat", data, run)
            videos: list[dict] = []
            if self.youtube.mode != "none":
                for q in result.get("search_queries", [])[:2]:
                    try:
                        videos.extend(self._find_videos(q, "es", run)[:3])
                    except SourceError as exc:
                        run.emit("tutor.search_failed", level="WARNING", query=q, error=str(exc)[:200])
            self.db.execute("INSERT INTO tutor_message (plan_id, role, content, videos_json, created_at)"
                            " VALUES (?,?,?,?,?)", (plan_id, "lazarus", result["reply"],
                                                    json.dumps(videos, ensure_ascii=False), now()))
            return {"reply": result["reply"], "videos": videos}

    # -------------------------------------------------- posición cerrada
    def verify_open(self, job_id: int) -> dict:
        """Vuelve a leer la posición en su sitio para saber si sigue abierta."""
        job = self.job_detail(job_id)
        host = normalize.host_of(job["url"])
        with self.log.run("verify_open", {"job_id": job_id, "host": host}) as run:
            closed, reason = False, ""
            if "linkedin.com" in host and self.brightdata.available("linkedin")[0]:
                rj = self.brightdata.collect_url("linkedin", job["url"], run)
                usage.record(self.db, "brightdata", "verify", 1, run.id)
                raw = rj.raw if rj else {}
                flags = [k for k, v in raw.items() if "closed" in k.lower() and v not in (None, False, "", 0, "false")]
                if not rj:
                    closed, reason = True, "LinkedIn ya no muestra la posición"
                elif flags or normalize.looks_closed(rj.description):
                    closed, reason = True, "LinkedIn indica que ya no recibe postulaciones"
            elif self.firecrawl.available()[0]:
                md, status = self.firecrawl.fetch_fresh(job["url"], run)
                usage.record(self.db, "firecrawl", "verify", 1, run.id)
                if md is None or (status and status >= 400):
                    closed, reason = True, f"La página ya no existe (código {status})" if status else "La página ya no existe"
                elif normalize.looks_closed(md):
                    closed, reason = True, "La página dice que ya no recibe postulaciones"
            else:
                raise ValueError("Falta conectar una fuente para verificar la posición")
            self.db.execute("UPDATE job SET closed = ?, closed_checked_at = ? WHERE id = ?", (int(closed), now(), job_id))
            run.emit("verify_result", closed=closed, reason=reason)
            return {"closed": closed, "reason": reason or "Sigue abierta"}

    # -------------------------------------------------------- seguimiento
    TRACK_STATUSES = ("favorito", "aplicado", "no_me_gusta", "no_mostrar")

    def applications_dir(self) -> Path:
        custom = self.get_setting("applications_dir")
        if custom:
            return Path(custom)
        docs = Path.home() / "Documents"
        return (docs if docs.is_dir() else Path.home()) / "Lazarus" / "aplicaciones"

    def set_status(self, job_id: int, status: str | None, notes: str | None = None) -> dict:
        """Guarda el estado de seguimiento. Al marcar "aplicado", copia el CV (y la carta, si existe)
        a la carpeta de aplicaciones con el nombre de la empresa y la posición."""
        if status is not None and status not in self.TRACK_STATUSES:
            raise ValueError("Estado desconocido")
        with self.log.run("tracking", {"job_id": job_id, "status": status}):
            if status is None:
                self.db.execute("DELETE FROM job_tracking WHERE job_id = ?", (job_id,))
                return {}
            prev = self.db.one("SELECT * FROM job_tracking WHERE job_id = ?", (job_id,)) or {}
            files = json.loads(prev.get("files_json") or "[]")
            applied_at = prev.get("applied_at")
            if status == "aplicado" and not applied_at:
                applied_at = now()
                files = self.save_application_files(job_id)
            self.db.execute(
                "INSERT INTO job_tracking (job_id, status, notes, applied_at, files_json, updated_at) VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(job_id) DO UPDATE SET status = excluded.status, notes = excluded.notes,"
                " applied_at = excluded.applied_at, files_json = excluded.files_json, updated_at = excluded.updated_at",
                (job_id, status, notes if notes is not None else prev.get("notes", ""), applied_at,
                 json.dumps(files, ensure_ascii=False), now()))
            return {"status": status, "files": files}

    def hide_jobs(self, job_ids: list[int]) -> int:
        """Oculta varias vacantes a la vez ('no_mostrar'). Quedan excluidas del ranking en TODAS las
        búsquedas (presentes y futuras), porque el seguimiento es por vacante. Reversible desde el
        filtro «Mostrar las ocultas» y los botones de seguimiento."""
        ids = [int(j) for j in job_ids]
        if not ids:
            return 0
        with self.log.run("hide_jobs", {"n": len(ids)}):
            for jid in ids:
                self.db.execute(
                    "INSERT INTO job_tracking (job_id, status, notes, files_json, updated_at)"
                    " VALUES (?, 'no_mostrar', '', '[]', ?)"
                    " ON CONFLICT(job_id) DO UPDATE SET status = 'no_mostrar', updated_at = excluded.updated_at",
                    (jid, now()))
        return len(ids)

    def save_application_files(self, job_id: int) -> list[str]:
        """Copia en la carpeta de aplicaciones: el CV a medida (si existe) o el CV original, y la carta."""
        from .documents import cv_to_docx
        from .letters import to_docx_bytes

        job = self.job_detail(job_id)
        cv = self.active_cv()
        if not cv:
            return []
        folder = self.applications_dir()
        folder.mkdir(parents=True, exist_ok=True)
        base = safe_filename(f"{job['company'] or 'Empresa'} - {job['title'] or 'Posición'}")
        saved = []
        tailored = self.get_tailored_cv(job_id)
        row = self.db.one("SELECT filename, file_blob, text FROM cv WHERE id = ?", (cv["id"],))
        if tailored:
            saved.append(_write_unique(folder / f"CV - {base}.docx", cv_to_docx(tailored)))
        elif row and row["file_blob"]:
            ext = Path(row["filename"]).suffix.lower() or ".pdf"
            saved.append(_write_unique(folder / f"CV - {base}{ext}", row["file_blob"]))
        else:
            saved.append(_write_unique(folder / f"CV - {base}.docx", to_docx_bytes(row["text"] if row else "")))
        m = self.db.one("SELECT id FROM match WHERE cv_id = ? AND job_id = ?", (cv["id"], job_id))
        letter = self.db.one("SELECT body_md FROM cover_letter WHERE match_id = ? ORDER BY id DESC LIMIT 1",
                             (m["id"],)) if m else None
        if letter:
            saved.append(_write_unique(folder / f"Carta - {base}.docx", to_docx_bytes(letter["body_md"])))
        return saved

    def tracked(self, statuses: list[str] | None = None) -> list[dict]:
        cv = self.active_cv()
        sql = ("SELECT t.*, j.id AS job_id, j.title, j.company, j.url, j.location, j.country, j.closed,"
               " m.id AS match_id, m.score FROM job_tracking t JOIN job j ON j.id = t.job_id"
               " LEFT JOIN match m ON m.job_id = j.id AND m.cv_id = ?")
        params: list = [cv["id"] if cv else -1]
        if statuses:
            sql += f" WHERE t.status IN ({','.join('?' * len(statuses))})"
            params.extend(statuses)
        rows = self.db.query(sql + " ORDER BY t.updated_at DESC", params)
        for r in rows:
            r["files"] = json.loads(r.pop("files_json") or "[]")
        return rows

    def save_notes(self, job_id: int, notes: str) -> None:
        self.db.execute("UPDATE job_tracking SET notes = ?, updated_at = ? WHERE job_id = ?", (notes, now(), job_id))

    # --------------------------------------------------------------- corridas
    def runs(self, limit: int = 200, kind: str | None = None, status: str | None = None) -> list[dict]:
        sql, params = "SELECT * FROM run WHERE 1 = 1", []
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if status:
            sql += " AND status = ?"
            params.append(status)
        return self.db.query(sql + " ORDER BY started_at DESC LIMIT ?", params + [limit])

    def run_steps(self, run_id: str) -> list[dict]:
        rows = self.db.query("SELECT * FROM run_step WHERE run_id = ? ORDER BY id", (run_id,))
        for r in rows:
            r["data"] = json.loads(r.pop("data_json") or "{}")
        return rows

    def performance(self, days: int = 7) -> pd.DataFrame:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        df = pd.DataFrame(self.db.query("SELECT name, status, duration_ms FROM run_step WHERE started_at >= ?", (since,)))
        if df.empty:
            return df
        g = df.groupby("name")
        return pd.DataFrame({
            "pasos": g.size(),
            "p50_ms": g["duration_ms"].quantile(0.5).round(0),
            "p95_ms": g["duration_ms"].quantile(0.95).round(0),
            "error_%": (g["status"].apply(lambda s: (s == "error").mean() * 100)).round(1),
        }).sort_values("p95_ms", ascending=False)

    def cache_stats(self, days: int = 7) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.db.query("SELECT data_json FROM run_step WHERE name = 'firecrawl.scrape' AND started_at >= ?", (since,))
        hits = scraped = 0
        for r in rows:
            d = json.loads(r["data_json"] or "{}")
            hits += d.get("cache_hits", 0)
            scraped += d.get("scraped", 0)
        total = hits + scraped
        return {"hits": hits, "scraped": scraped, "ratio": (hits / total) if total else None}

    def search_runs(self, search_id: int) -> list[dict]:
        """Corridas de una búsqueda: la búsqueda y las revisiones y explicaciones que la usaron."""
        row = self.db.one("SELECT run_id FROM search WHERE id = ?", (search_id,))
        runs = self.db.query("SELECT * FROM run WHERE run_id = ? OR params_json LIKE ? ORDER BY started_at",
                             (row["run_id"] if row else "", f'%"search_id": {search_id}%'))
        return [r for r in runs if r["run_id"] == (row or {}).get("run_id")
                or json.loads(r["params_json"] or "{}").get("search_id") == search_id]

    def export_search(self, search_id: int) -> bytes:
        """ZIP para soporte con todo lo de una búsqueda. Sin el texto del CV ni claves
        (salvo archivos de diagnóstico detallado, si estaba activo)."""
        search = self.db.one("SELECT * FROM search WHERE id = ?", (search_id,))
        if not search:
            raise ValueError("No existe esa búsqueda")
        runs = self.search_runs(search_id)
        jobs = self.db.query(
            "SELECT j.id, j.source, j.url, j.title, j.company, j.location, j.country, j.analysis_status,"
            " j.duplicate_of, a.country AS analysis_country, a.modality, a.seniority, a.is_job_posting"
            " FROM job j JOIN search_result sr ON sr.job_id = j.id LEFT JOIN job_analysis a ON a.job_id = j.id"
            " WHERE sr.search_id = ? ORDER BY j.id", (search_id,))
        summary = {
            "lazarus_version": __version__,
            "exported_at": now(),
            "search": {k: search[k] for k in ("id", "keyword", "location", "country", "modalities", "part_time", "level", "freshness",
                                               "sources_json", "created_at", "options_json")},
            "runs": [{**{k: r[k] for k in ("run_id", "kind", "status", "started_at", "duration_ms", "error")},
                      "params": json.loads(r["params_json"] or "{}"), "steps": self.run_steps(r["run_id"])}
                     for r in runs],
            "jobs": jobs,
            "pending_sources": self.db.query("SELECT source, snapshot_id FROM pending_source WHERE search_id = ?", (search_id,)),
            "jobs_by_source": pd.Series([j["source"] for j in jobs], dtype="object").value_counts().to_dict(),
        }
        readme = (
            "Informe de una búsqueda de Lazarus\n\n"
            "resumen.json: parámetros, corridas con sus pasos (incluye la consulta enviada a cada fuente,\n"
            "  resultados, errores y tiempos) y las ofertas encontradas.\n"
            "eventos.jsonl: registro completo de eventos de esas corridas.\n"
            "debug/: solo si el diagnóstico detallado estaba activo. Puede incluir tu perfil.\n\n"
            "No incluye el texto de tu CV ni tus claves.\n")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("LEEME.txt", readme)
            z.writestr("resumen.json", json.dumps(summary, ensure_ascii=False, indent=2, default=str))
            z.writestr("eventos.jsonl", "".join(line for r in runs for line in self.log.events_for(r["run_id"])))
            for r in runs:
                debug = self.log.log_dir / "debug" / r["run_id"]
                if debug.exists():
                    for f in debug.iterdir():
                        z.write(f, f"debug/{r['run_id'][:8]}/{f.name}")
        return buf.getvalue()

    def export_run(self, run_id: str) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{run_id}.jsonl", "".join(self.log.events_for(run_id)))
            debug = self.log.log_dir / "debug" / run_id
            if debug.exists():
                for f in debug.iterdir():
                    z.write(f, f"debug/{f.name}")
        return buf.getvalue()
