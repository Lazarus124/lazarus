"""Capa de proveedor de IA.

Lazarus puede usar dos asistentes, elegibles en Configuración:

- **claude**: la CLI `claude -p` con la suscripción local de Claude Code (proveedor histórico).
- **codex**: la CLI `codex exec` de OpenAI, autenticada con la suscripción de ChatGPT
  (Plus/Pro). Incluido en el plan de ChatGPT, sin costo de API aparte.

Ambos clientes exponen la misma interfaz `.run(task, data, run) -> dict`, así que el código
de negocio (``services.py``) no distingue cuál está activo. Este módulo define las excepciones
base compartidas y despacha las operaciones auxiliares (estado, inicio de sesión, prueba de
conexión) al proveedor elegido.

Los clientes concretos se importan de forma perezosa dentro de cada función para evitar
importaciones circulares: ``claude_client`` y ``codex_client`` importan las excepciones base
de este módulo.
"""
from __future__ import annotations


# ------------------------------------------------------------------ excepciones base
class LLMError(Exception):
    """Error de cualquier proveedor de IA."""


class LLMAuthError(LLMError):
    """La sesión del proveedor no es válida. Reintentar no sirve; hay que iniciar sesión."""


# ------------------------------------------------------------------ metadatos de proveedor
# Textos para la interfaz: así el panel de sesión sirve para los dos sin ramificar en la UI.
PROVIDERS = {
    "claude": {
        "label": "Claude",
        "account": "tu cuenta de Claude",
        "subscription": "la suscripción de Claude Code",
        "install_name": "Claude Code",
        "install_url": "https://claude.com/download",
        "npm": "@anthropic-ai/claude-code",
    },
    "codex": {
        "label": "ChatGPT (Codex)",
        "account": "tu cuenta de ChatGPT",
        "subscription": "tu suscripción de ChatGPT (Plus o Pro)",
        "install_name": "Codex CLI",
        "install_url": "https://developers.openai.com/codex/cli/",
        "npm": "@openai/codex",
    },
    "ollama": {
        "label": "Ollama (local)",
        "account": "Ollama en tu equipo",
        "subscription": "modelos locales (sin costo de suscripción)",
        "install_name": "Ollama",
        "install_url": "https://ollama.com/download",
    },
}
DEFAULT_PROVIDER = "claude"


def provider(cfg: dict) -> str:
    """Proveedor activo, normalizado. Por defecto 'claude'."""
    name = str((cfg.get("llm") or {}).get("provider") or DEFAULT_PROVIDER).strip().lower()
    return name if name in PROVIDERS else DEFAULT_PROVIDER


def label(cfg: dict) -> str:
    return PROVIDERS[provider(cfg)]["label"]


def meta(cfg: dict) -> dict:
    return PROVIDERS[provider(cfg)]


def binary(cfg: dict) -> str:
    """Ruta/comando configurado del proveedor activo."""
    prov = provider(cfg)
    if prov == "ollama":
        return ollama_host(cfg)
    return str(cfg.get(prov, {}).get("binary") or ("codex" if prov == "codex" else "claude"))


def ollama_host(cfg: dict) -> str:
    return str((cfg.get("ollama") or {}).get("host") or "http://localhost:11434")


# ------------------------------------------------------------------ fábrica del cliente
def make_client(cfg: dict):
    """Construye el cliente del proveedor activo con los parámetros de config."""
    prov = provider(cfg)
    if prov == "ollama":
        from .ollama_client import OllamaClient

        c = cfg.get("ollama", {})
        return OllamaClient(
            c.get("host") or "http://localhost:11434",
            c.get("model") or "llama3.1",
            c.get("timeout_s", 180),
            c.get("retries", 1),
            long_timeout=c.get("long_timeout_s", 600),
            analysis_model=c.get("analysis_model") or None,
        )
    if prov == "codex":
        from .codex_client import CodexClient

        c = cfg.get("codex", {})
        return CodexClient(
            c.get("binary", "codex"),
            c.get("timeout_s", 120),
            c.get("retries", 1),
            long_timeout=c.get("long_timeout_s", 360),
            model=c.get("model") or None,
            prompt_via=c.get("prompt_via", "stdin"),
            analysis_model=c.get("analysis_model") or None,
        )
    from .claude_client import ClaudeClient

    c = cfg.get("claude", {})
    return ClaudeClient(
        c.get("binary", "claude"),
        c.get("timeout_s", 120),
        c.get("retries", 1),
        long_timeout=c.get("long_timeout_s", 360),
        model=c.get("model") or None,
        analysis_model=c.get("analysis_model") or None,
    )


# ------------------------------------------------------------------ operaciones auxiliares
# Cada una despacha al módulo del proveedor activo. Devuelven la misma forma de dict para
# que la UI no tenga que distinguir el proveedor.
def health(cfg: dict) -> dict:
    prov = provider(cfg)
    if prov == "ollama":
        from . import ollama_client

        return ollama_client.health(ollama_host(cfg))
    if prov == "codex":
        from . import codex_client

        return codex_client.health(binary(cfg))
    from . import claude_client

    return claude_client.health(binary(cfg))


def auth_status(cfg: dict) -> dict:
    prov = provider(cfg)
    if prov == "ollama":
        from . import ollama_client

        return ollama_client.auth_status(ollama_host(cfg))
    if prov == "codex":
        from . import codex_client

        return codex_client.auth_status(binary(cfg))
    from . import claude_client

    return claude_client.auth_status(binary(cfg))


def test_call(cfg: dict) -> dict:
    prov = provider(cfg)
    if prov == "ollama":
        from . import ollama_client

        return ollama_client.test_call(ollama_host(cfg), (cfg.get("ollama") or {}).get("model") or "llama3.1")
    if prov == "codex":
        from . import codex_client

        return codex_client.test_call(binary(cfg))
    from . import claude_client

    return claude_client.test_call(binary(cfg))


def start_login(cfg: dict):
    """Inicia el inicio de sesión del proveedor activo. Devuelve un LoginProcess."""
    prov = provider(cfg)
    if prov == "ollama":
        raise LLMError("Ollama es local y no requiere inicio de sesión: solo tiene que estar corriendo.")
    if prov == "codex":
        from .codex_client import LoginProcess

        return LoginProcess(binary(cfg))
    from .claude_client import LoginProcess

    return LoginProcess(binary(cfg))


def resolve_binary(cfg: dict) -> str | None:
    prov = provider(cfg)
    if prov == "ollama":
        return ollama_host(cfg)  # no hay binario; el host hace de "ruta" para la UI
    if prov == "codex":
        from . import codex_client

        return codex_client.resolve_binary(binary(cfg))
    from . import claude_client

    return claude_client.resolve_binary(binary(cfg))
