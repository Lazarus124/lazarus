"""Proveedor local: Ollama (https://ollama.com).

Habla con la API HTTP local de Ollama (por defecto http://localhost:11434). No necesita
suscripción ni inicio de sesión: corre modelos en la máquina del usuario. Pide salida
estructurada pasando el JSON Schema de la tarea en el campo `format` de /api/chat.

Misma interfaz que los otros clientes: `.run(task, data, run) -> dict`.
"""
from __future__ import annotations

import json

import httpx

from .claude_client import extract_json, load_prompt, load_schema, validate
from .llm import LLMError
from .runlog import Run

DEFAULT_HOST = "http://localhost:11434"
DEFAULT_MODEL = "llama3.1"


class OllamaError(LLMError):
    pass


def _client(http, timeout):
    return http or httpx.Client(timeout=timeout)


class OllamaClient:
    LONG_TASKS = {"interview_prep", "interview_stage", "tailor_cv", "company_research", "cover_letter",
                  "learning_plan", "learning_resources", "salary_guide"}
    ANALYSIS_TASKS = {"extract_job"}

    def __init__(self, host: str = DEFAULT_HOST, model: str = DEFAULT_MODEL, timeout: int = 180,
                 retries: int = 1, long_timeout: int = 600, analysis_model: str | None = None, http=None):
        self.host = (host or DEFAULT_HOST).rstrip("/")
        self.model = model or DEFAULT_MODEL
        self.analysis_model = analysis_model or None
        self.timeout = timeout
        self.long_timeout = long_timeout
        self.retries = retries
        self._http = http  # cliente httpx inyectable para pruebas

    def model_for(self, task: str | None) -> str:
        if task in self.ANALYSIS_TASKS and self.analysis_model:
            return self.analysis_model
        return self.model

    def _post(self, path: str, payload: dict, timeout: int) -> dict:
        client = _client(self._http, timeout)
        try:
            resp = client.post(f"{self.host}{path}", json=payload, timeout=timeout)
        except httpx.HTTPError as exc:
            raise OllamaError(f"No pude conectar con Ollama en {self.host}: {exc}. "
                              "¿Está corriendo? Probá 'ollama serve'.") from exc
        if resp.status_code != 200:
            raise OllamaError(f"Ollama respondió {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    def run(self, task: str, data: str, run: Run) -> dict:
        prompt = load_prompt(task)
        schema = load_schema(task)
        content = f"{prompt}\n\n{data}"
        long = task in self.LONG_TASKS
        timeout = max(self.timeout, self.long_timeout) if long else self.timeout
        model = self.model_for(task)
        payload = {"model": model, "stream": False, "format": schema,
                   "options": {"temperature": 0}, "messages": [{"role": "user", "content": content}]}
        last: Exception | None = None
        attempts = self.retries + 1
        for attempt in range(1, attempts + 1):
            try:
                with run.step(f"ollama.{task}", attempt=attempt, model=model, input_chars=len(content),
                              timeout_s=timeout) as st:
                    out = self._post("/api/chat", payload, timeout)
                    text = ((out.get("message") or {}).get("content") or "").strip()
                    st.set(output_chars=len(text))
                    result = extract_json(text)
                    if result is None:
                        raise OllamaError(f"respuesta de Ollama sin JSON válido para {task}")
                    problems = validate(result, schema)
                    if problems:
                        st.set(schema_errors=problems[:5])
                        raise OllamaError("la respuesta no cumple el schema: " + "; ".join(problems[:3]))
                    return result
            except (OllamaError, json.JSONDecodeError, httpx.HTTPError) as exc:
                last = exc
        raise OllamaError(f"{task} falló después de {attempts} intentos: {type(last).__name__}: {last}") from last


# ------------------------------------------------------------------ estado
def health(host: str = DEFAULT_HOST, http=None) -> dict:
    """Comprueba que Ollama responde y lista los modelos instalados."""
    host = (host or DEFAULT_HOST).rstrip("/")
    client = _client(http, 10)
    try:
        resp = client.get(f"{host}/api/tags", timeout=10)
    except Exception as exc:  # noqa: BLE001 - se muestra al usuario
        return {"ok": False, "path": host, "version": None, "models": [],
                "error": f"No encuentro Ollama en {host}. Instalalo de https://ollama.com y ejecutá 'ollama serve'. ({exc})"}
    if resp.status_code != 200:
        return {"ok": False, "path": host, "version": None, "models": [],
                "error": f"Ollama respondió {resp.status_code}."}
    try:
        models = [m.get("name", "") for m in (resp.json().get("models") or [])]
    except Exception:  # noqa: BLE001
        models = []
    return {"ok": True, "path": host, "version": "ollama", "models": models, "error": None, "warning": None}


def auth_status(host: str = DEFAULT_HOST, http=None) -> dict:
    """Ollama no requiere inicio de sesión: 'logged_in' = está corriendo."""
    h = health(host, http)
    return {"supported": True, "logged_in": bool(h["ok"]), "email": None,
            "method": "local", "detail": h.get("error") or ""}


def test_call(host: str = DEFAULT_HOST, model: str = DEFAULT_MODEL, http=None, timeout: int = 60) -> dict:
    host = (host or DEFAULT_HOST).rstrip("/")
    client = _client(http, timeout)
    try:
        resp = client.post(f"{host}/api/generate",
                           json={"model": model or DEFAULT_MODEL, "prompt": "Responde solo: ok", "stream": False},
                           timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"No pude conectar con Ollama: {exc}"}
    if resp.status_code != 200:
        return {"ok": False, "message": f"Ollama respondió {resp.status_code}: {resp.text[:200]}"}
    return {"ok": True, "message": f"Ollama responde correctamente (modelo {model or DEFAULT_MODEL})."}
