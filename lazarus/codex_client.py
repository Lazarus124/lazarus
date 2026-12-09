"""Única puerta a `codex exec` (CLI de OpenAI, suscripción de ChatGPT).

Es el equivalente de ``claude_client`` para el proveedor Codex. Misma interfaz pública
(``CodexClient.run(task, data, run) -> dict``) y reutiliza los prompts y schemas compartidos.

Cómo corre Codex:

- ``codex exec`` en modo no interactivo (sin TUI). El prompt y los datos van por stdin.
- ``--sandbox read-only`` y ``-a never``: no escribe archivos ni pide aprobaciones. Lazarus
  solo necesita que el modelo genere JSON; no toca el disco ni usa herramientas.
- ``--output-schema``: la respuesta final cumple el JSON Schema de la tarea.
- ``-o <archivo>``: escribe el mensaje final en un archivo (más limpio de parsear que stdout,
  donde Codex también imprime progreso).
- ``--skip-git-repo-check``: corre en una carpeta temporal vacía, que no es un repo git.

Autenticación: ``codex login`` abre el navegador e inicia sesión con la cuenta de ChatGPT.
El uso lo cubre la suscripción (Plus/Pro), sin costo de API aparte.
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path

# Se reutilizan los ayudantes compartidos del cliente de Claude.
from .claude_client import extract_json, load_prompt, load_schema, validate, workdir, NO_WINDOW
from .llm import LLMAuthError, LLMError
from .runlog import Run


@functools.lru_cache(maxsize=8)
def _exec_help(exe: str) -> str:
    """Texto de ayuda de `codex exec`, cacheado por binario. Para tolerar cambios de flags entre
    versiones de Codex (p. ej. `-a`/`--ask-for-approval` no existe en todas)."""
    try:
        p = subprocess.run([exe, "exec", "--help"], capture_output=True, text=True, timeout=15, **NO_WINDOW)
        return (p.stdout or "") + (p.stderr or "")
    except Exception:  # noqa: BLE001
        return ""


def _safety_args(exe: str) -> list[str]:
    """Flags de seguridad soportados por esta versión: solo-lectura y sin aprobaciones. Se agregan
    si `codex exec --help` los lista; si no, se omiten (exec ya es no interactivo)."""
    help_text = _exec_help(exe)
    args: list[str] = []
    if "--sandbox" in help_text:
        args += ["--sandbox", "read-only"]
    if "--ask-for-approval" in help_text:
        args += ["--ask-for-approval", "never"]
    return args


class CodexError(LLMError):
    pass


class CodexAuthError(CodexError, LLMAuthError):
    """La sesión de ChatGPT en Codex no es válida. Reintentar no sirve."""


AUTH_HINT = ("La sesión de ChatGPT venció o no está iniciada. Usa el botón "
             "«Iniciar sesión en ChatGPT» y repite la acción.")
# Marcadores de problemas de inicio de sesión en la salida de Codex.
AUTH_MARKERS = ("not logged in", "logged out", "codex login", "sign in with chatgpt",
                "run `codex login`", "run codex login", "unauthorized", "401",
                "authentication failed", "token expired", "please authenticate",
                "no credentials", "needs to be authenticated")


def _npm_prefix_bin() -> list[Path]:
    """Carpeta bin del prefix global de npm (donde npm instala codex.cmd), si npm está disponible.

    Cubre el caso de un prefix de npm no estándar que no quedó en el PATH del proceso."""
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        return []
    try:
        proc = subprocess.run([npm, "config", "get", "prefix"], capture_output=True, text=True,
                              timeout=15, **NO_WINDOW)
    except Exception:  # noqa: BLE001
        return []
    prefix = (proc.stdout or "").strip()
    if not prefix:
        return []
    base = Path(prefix)
    return [base / "codex.cmd", base / "codex.exe", base / "codex", base / "bin" / "codex"]


def resolve_binary(binary: str = "codex") -> str | None:
    """Busca la CLI de Codex: ruta configurada, carpeta del instalador, PATH y ubicaciones típicas."""
    from .claude_client import bundled_cli_dir
    if binary and Path(binary).is_file():
        return str(Path(binary))
    # Carpeta del instalador primero (ubicación fija bajo $INSTDIR, no el perfil del admin).
    for c in (bundled_cli_dir() / n for n in ("codex.cmd", "codex.exe", "codex")):
        if c.is_file():
            return str(c)
    found = shutil.which(binary or "codex")
    if found:
        return found
    home = Path.home()
    appdata = Path(os.getenv("APPDATA", home / "AppData" / "Roaming"))
    localappdata = Path(os.getenv("LOCALAPPDATA", home / "AppData" / "Local"))
    candidates = [
        home / ".local" / "bin" / "codex.exe",
        home / ".local" / "bin" / "codex",
        appdata / "npm" / "codex.cmd",                                   # npm global (default)
        appdata / "npm" / "codex.exe",
        localappdata / "pnpm" / "codex.cmd",                             # pnpm
        localappdata / "pnpm" / "codex.exe",
        localappdata / "Microsoft" / "WindowsApps" / "codex.exe",        # winget / app alias
        localappdata / "Programs" / "codex" / "codex.exe",
        Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "nodejs" / "codex.cmd",
        home / ".codex" / "bin" / "codex.exe",
        home / ".codex" / "bin" / "codex",
    ]
    candidates += _npm_prefix_bin()
    for c in candidates:
        try:
            if c.is_file():
                return str(c)
        except OSError:
            continue
    return None


class CodexClient:
    # Mismas tareas largas que Claude: necesitan más tiempo y no se reintentan si se agotan.
    LONG_TASKS = {"interview_prep", "interview_stage", "tailor_cv", "company_research", "cover_letter",
                  "learning_plan", "learning_resources", "salary_guide"}
    # Tareas de alto volumen y bajo riesgo: pueden usar un modelo más económico para ahorrar.
    ANALYSIS_TASKS = {"extract_job"}

    def __init__(self, binary: str = "codex", timeout: int = 120, retries: int = 1, runner=subprocess.run,
                 long_timeout: int = 360, model: str | None = None, prompt_via: str = "stdin",
                 analysis_model: str | None = None):
        self.binary = binary
        self.timeout = timeout
        self.long_timeout = long_timeout
        self.retries = retries
        self.runner = runner
        self.model = model or None
        self.analysis_model = analysis_model or None
        # "stdin": el prompt va por stdin (recomendado; evita el límite de longitud de línea en Windows).
        # "arg":   el prompt va como argumento posicional (solo si stdin no funcionara en algún entorno).
        self.prompt_via = prompt_via if prompt_via in ("stdin", "arg") else "stdin"

    def model_for(self, task: str | None) -> str | None:
        if task in self.ANALYSIS_TASKS and self.analysis_model:
            return self.analysis_model
        return self.model

    def command(self, schema_path: Path, out_path: Path, prompt: str | None = None,
                task: str | None = None) -> list[str]:
        exe = resolve_binary(self.binary) or self.binary
        cmd = [
            exe, "exec",
            "--skip-git-repo-check",
            *_safety_args(exe),
            "--output-schema", str(schema_path),
            "-o", str(out_path),
        ]
        model = self.model_for(task)
        if model:
            cmd += ["-m", model]
        if self.prompt_via == "arg":
            cmd.append(prompt if prompt is not None else "")
        else:
            cmd.append("-")  # leer el prompt desde stdin
        return cmd

    def run(self, task: str, data: str, run: Run) -> dict:
        prompt = load_prompt(task)
        schema = load_schema(task)
        stdin = f"{prompt}\n\n{data}"
        long = task in self.LONG_TASKS
        timeout = max(self.timeout, self.long_timeout) if long else self.timeout
        last: Exception | None = None
        attempts = self.retries + 1
        for attempt in range(1, attempts + 1):
            try:
                with run.step(f"codex.{task}", attempt=attempt, input_chars=len(stdin), timeout_s=timeout) as st:
                    return self._call(stdin, schema, st, run, task, attempt, timeout)
            except CodexAuthError:
                raise
            except subprocess.TimeoutExpired as exc:
                last = exc
                if long:  # reintentar duplicaría la espera sin cambiar el resultado
                    raise CodexError(f"Codex tardó más de {timeout // 60} minutos en responder. "
                                     "Intenta de nuevo en unos minutos.") from exc
            except (CodexError, json.JSONDecodeError, OSError) as exc:
                last = exc
        if isinstance(last, subprocess.TimeoutExpired):
            raise CodexError(f"Codex tardó más de {timeout} segundos en responder ({attempts} intentos).") from last
        raise CodexError(f"{task} falló después de {attempts} intentos: {type(last).__name__}: {last}") from last

    def _call(self, stdin, schema, st, run, task, attempt, timeout=None) -> dict:
        wd = workdir()
        token = uuid.uuid4().hex[:8]
        schema_path = wd / f"{task}-{token}.schema.json"
        out_path = wd / f"{task}-{token}.out.json"
        schema_path.write_text(json.dumps(schema, separators=(",", ":")), encoding="utf-8")
        run.debug_dump(f"{task}-{attempt}-stdin.txt", stdin)
        cmd = self.command(schema_path, out_path, prompt=stdin, task=task)
        proc_input = stdin if self.prompt_via == "stdin" else None
        try:
            proc = self.runner(
                cmd, input=proc_input, capture_output=True, text=True, encoding="utf-8",
                timeout=timeout or self.timeout, cwd=str(wd), **NO_WINDOW,
            )
            run.debug_dump(f"{task}-{attempt}-stdout.txt", proc.stdout)
            run.debug_dump(f"{task}-{attempt}-stderr.txt", proc.stderr)
            # El mensaje final se escribe en out_path; stdout es respaldo.
            final = ""
            if out_path.exists():
                final = out_path.read_text(encoding="utf-8").strip()
            if not final:
                final = (proc.stdout or "").strip()
            st.set(exit_code=proc.returncode, output_chars=len(final))
            combined = f"{proc.stderr or ''}\n{proc.stdout or ''}".lower()
            if proc.returncode != 0 and not final:
                tail = (proc.stderr or proc.stdout or "")[-2000:]
                st.set(stderr_tail=tail)
                if any(m in combined for m in AUTH_MARKERS):
                    raise CodexAuthError(f"{AUTH_HINT} (Detalle: {tail.strip()[:300]})")
                raise CodexError(f"codex terminó con código {proc.returncode}: {tail.strip()[:300] or 'sin detalle'}")
            result = extract_json(final)
            if result is None:
                # Sin JSON: distinguir un problema de sesión de una respuesta mal formada.
                if any(m in combined for m in AUTH_MARKERS):
                    raise CodexAuthError(f"{AUTH_HINT} (Detalle: {(proc.stderr or '').strip()[:300]})")
                st.set(result_chars=len(final), stderr_tail=(proc.stderr or "")[-2000:])
                raise CodexError(f"respuesta de codex sin JSON válido para {task}")
            st.set(parsed_from="output_file" if out_path.exists() else "stdout")
            problems = validate(result, schema)
            if problems:
                st.set(schema_errors=problems[:5])
                raise CodexError("la respuesta no cumple el schema: " + "; ".join(problems[:3]))
            return result
        finally:
            for p in (schema_path, out_path):
                try:
                    p.unlink()
                except OSError:
                    pass


# ------------------------------------------------------------------ estado de la CLI
def health(binary: str = "codex", runner=subprocess.run) -> dict:
    """Comprueba que la CLI de Codex existe y responde a --version."""
    exe = resolve_binary(binary)
    if not exe:
        return {"ok": False, "path": None, "version": None,
                "error": "No encuentro 'codex' en el PATH. Instálalo con 'npm i -g @openai/codex' y abre una terminal nueva."}
    warning = None
    if exe.lower().endswith((".cmd", ".bat")):
        warning = ("'codex' es un script .cmd. Si hay problemas con argumentos, usa el binario nativo de Codex.")
    try:
        proc = runner([exe, "--version"], capture_output=True, text=True, timeout=30, **NO_WINDOW)
        return {"ok": proc.returncode == 0, "path": exe, "version": (proc.stdout or proc.stderr).strip(),
                "warning": warning, "error": None if proc.returncode == 0 else proc.stderr.strip()}
    except Exception as exc:  # noqa: BLE001 - se muestra al usuario
        return {"ok": False, "path": exe, "version": None, "warning": warning, "error": str(exc)}


def _auth_file() -> Path:
    return Path(os.getenv("CODEX_HOME") or (Path.home() / ".codex")) / "auth.json"


def auth_status(binary: str = "codex", runner=subprocess.run) -> dict:
    """Estado de la sesión de Codex, sin consumo.

    Primero intenta `codex login status` (trae la cuenta). Si no está disponible, se apoya en
    la existencia de ~/.codex/auth.json, que Codex crea al iniciar sesión.
    """
    exe = resolve_binary(binary)
    if not exe:
        return {"supported": False, "logged_in": False, "email": None, "detail": "No encuentro 'codex'."}
    email = None
    method = None
    logged = None
    try:
        proc = runner([exe, "login", "status"], capture_output=True, text=True, timeout=30, **NO_WINDOW)
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        low = text.lower()
        if proc.returncode == 0 and ("logged in" in low or "signed in" in low or "chatgpt" in low or "@" in text):
            logged = True
        elif "not logged in" in low or "logged out" in low or proc.returncode != 0:
            logged = False
        for tok in text.replace("<", " ").replace(">", " ").split():
            if "@" in tok and "." in tok:
                email = tok.strip(".,()<>")
                break
        if "api key" in low or "api_key" in low:
            method = "api_key"
        elif "chatgpt" in low:
            method = "chatgpt"
    except Exception:  # noqa: BLE001 - subcomando ausente o versión vieja: usamos el archivo
        logged = None
    if logged is None:
        # Respaldo: el archivo de credenciales existe tras iniciar sesión.
        af = _auth_file()
        if af.exists():
            try:
                data = json.loads(af.read_text(encoding="utf-8"))
                logged = bool(data.get("tokens") or data.get("OPENAI_API_KEY") or data)
                if data.get("OPENAI_API_KEY") and not method:
                    method = "api_key"
            except Exception:  # noqa: BLE001
                logged = True  # el archivo existe aunque no se pueda parsear
        else:
            logged = False
    return {"supported": True, "logged_in": bool(logged), "email": email, "method": method, "detail": ""}


class LoginProcess:
    """`codex login` en segundo plano: abre el navegador y espera la aprobación del usuario."""

    def __init__(self, binary: str = "codex", popen=subprocess.Popen):
        exe = resolve_binary(binary)
        if not exe:
            raise CodexError("No encuentro 'codex'. Instala Codex CLI con 'npm i -g @openai/codex'.")
        self.lines: list[str] = []
        self.proc = popen([exe, "login"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            self.lines.append(line.rstrip())

    @property
    def done(self) -> bool:
        return self.proc.poll() is not None

    @property
    def returncode(self) -> int | None:
        return self.proc.poll()

    def urls(self) -> list[str]:
        import re
        return [u for line in self.lines for u in re.findall(r"https://\S+", line)]

    def cancel(self) -> None:
        if not self.done:
            self.proc.kill()


def test_call(binary: str = "codex", runner=subprocess.run, timeout: int = 120) -> dict:
    """Llamada mínima real a `codex exec` para confirmar que la sesión funciona."""
    exe = resolve_binary(binary)
    if not exe:
        return {"ok": False, "message": "No encuentro 'codex'."}
    cmd = [exe, "exec", "--skip-git-repo-check", *_safety_args(exe), "-"]
    try:
        proc = runner(cmd, input="Responde solo con la palabra: ok", capture_output=True,
                      text=True, encoding="utf-8", timeout=timeout, cwd=str(workdir()), **NO_WINDOW)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
    combined = f"{proc.stderr or ''}\n{proc.stdout or ''}".lower()
    if proc.returncode != 0:
        if any(m in combined for m in AUTH_MARKERS):
            return {"ok": False, "message": AUTH_HINT}
        return {"ok": False, "message": (proc.stderr or proc.stdout or "error sin detalle").strip()[:300]}
    return {"ok": True, "message": "ChatGPT (Codex) responde correctamente."}
