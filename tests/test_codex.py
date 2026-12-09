"""Pruebas del cliente Codex (codex exec). Usan un runner falso: no ejecutan la CLI real."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from lazarus.codex_client import CodexAuthError, CodexClient, CodexError
from lazarus.db import DB
from lazarus.runlog import RunLogger

PAYLOAD = {"skills": ["aws"], "seniority": "junior", "years_experience": 2, "languages": [], "roles": [],
           "summary": "x"}


def _run(client, tmp_path, task="cv_profile", data="<cv>x</cv>"):
    db = DB(tmp_path / "t.db")
    log = RunLogger(db, tmp_path / "logs")
    with log.run("cv_upload") as run:
        result = client.run(task, data, run)
    step = json.loads(db.one("SELECT data_json FROM run_step")["data_json"])
    return result, step


def test_codex_parses_stdout_when_no_output_file(tmp_path):
    """Si codex imprime el JSON en stdout (sin -o), se parsea y valida."""
    def runner(cmd, input=None, **kw):
        assert input is not None and "<cv>" in input  # el prompt va por stdin
        return SimpleNamespace(returncode=0, stdout=json.dumps(PAYLOAD), stderr="progreso en stderr")

    result, step = _run(CodexClient("codex", 5, 0, runner=runner), tmp_path)
    assert result == PAYLOAD
    assert step["parsed_from"] == "stdout" and step["exit_code"] == 0


def test_codex_prefers_output_file(tmp_path):
    """El mensaje final se lee del archivo -o cuando existe (stdout trae solo progreso)."""
    def runner(cmd, input=None, **kw):
        out_path = cmd[cmd.index("-o") + 1]
        Path(out_path).write_text(json.dumps(PAYLOAD), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="trabajando...", stderr="")

    result, step = _run(CodexClient("codex", 5, 0, runner=runner), tmp_path)
    assert result == PAYLOAD and step["parsed_from"] == "output_file"


def test_codex_command_has_expected_flags(tmp_path, monkeypatch):
    import lazarus.codex_client as cx
    # Versión de Codex que soporta sandbox y ask-for-approval.
    monkeypatch.setattr(cx, "_exec_help", lambda exe: "--sandbox <policy>  --ask-for-approval <when>")
    seen = {}

    def runner(cmd, input=None, **kw):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout=json.dumps(PAYLOAD), stderr="")

    _run(CodexClient("codex", 5, 0, runner=runner, model="gpt-5.2-codex"), tmp_path)
    cmd = seen["cmd"]
    assert cmd[1] == "exec"
    assert "--output-schema" in cmd and "-o" in cmd
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[cmd.index("--ask-for-approval") + 1] == "never"
    assert "--skip-git-repo-check" in cmd
    assert cmd[cmd.index("-m") + 1] == "gpt-5.2-codex"
    assert cmd[-1] == "-"  # prompt por stdin


def test_codex_omite_flags_no_soportados(tmp_path, monkeypatch):
    # Versión de Codex sin --ask-for-approval (reproduce el error "unexpected argument '-a'").
    import lazarus.codex_client as cx
    monkeypatch.setattr(cx, "_exec_help", lambda exe: "Usage: codex exec [OPTIONS]  --sandbox <policy>")
    seen = {}

    def runner(cmd, input=None, **kw):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout=json.dumps(PAYLOAD), stderr="")

    _run(CodexClient("codex", 5, 0, runner=runner), tmp_path)
    cmd = seen["cmd"]
    assert "-a" not in cmd and "--ask-for-approval" not in cmd   # no se pasa lo que la versión no tiene
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"        # sí lo soportado


def test_codex_without_model_omits_flag(tmp_path):
    seen = {}

    def runner(cmd, input=None, **kw):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout=json.dumps(PAYLOAD), stderr="")

    _run(CodexClient("codex", 5, 0, runner=runner), tmp_path)
    assert "-m" not in seen["cmd"]


def test_codex_prompt_via_arg(tmp_path):
    """Modo 'arg': el prompt va como argumento posicional y no por stdin."""
    seen = {}

    def runner(cmd, input=None, **kw):
        seen["cmd"], seen["input"] = cmd, input
        return SimpleNamespace(returncode=0, stdout=json.dumps(PAYLOAD), stderr="")

    _run(CodexClient("codex", 5, 0, runner=runner, prompt_via="arg"), tmp_path)
    assert seen["input"] is None and "<cv>x</cv>" in seen["cmd"][-1]


def test_codex_auth_error_is_not_retried(tmp_path):
    calls = []

    def runner(cmd, input=None, **kw):
        calls.append(1)
        return SimpleNamespace(returncode=1, stdout="", stderr="stream error: not logged in. Run `codex login`.")

    with pytest.raises(CodexAuthError) as ei:
        _run(CodexClient("codex", 5, 1, runner=runner), tmp_path)
    assert len(calls) == 1 and "ChatGPT" in str(ei.value)


def test_codex_schema_violation_raises(tmp_path):
    """Una respuesta que no cumple el schema se rechaza como error del proveedor."""
    def runner(cmd, input=None, **kw):
        return SimpleNamespace(returncode=0, stdout=json.dumps({"skills": "no es lista"}), stderr="")

    with pytest.raises(CodexError):
        _run(CodexClient("codex", 5, 0, runner=runner), tmp_path)


def test_ollama_client_parses_structured_output(tmp_path):
    from lazarus.ollama_client import OllamaClient, OllamaError
    from lazarus.db import DB
    from lazarus.runlog import RunLogger

    class FakeHttp:
        def __init__(self, content):
            self.content = content
            self.calls = []

        def post(self, url, json=None, timeout=None):
            self.calls.append((url, json))
            return SimpleNamespace(status_code=200, text="", json=lambda: {"message": {"content": self.content}})

    db = DB(tmp_path / "t.db")
    log = RunLogger(db, tmp_path / "logs")
    http = FakeHttp(json.dumps(PAYLOAD))
    c = OllamaClient("http://x:11434", "llama3.1", 5, 0, http=http)
    with log.run("cv_upload") as run:
        assert c.run("cv_profile", "<cv>x</cv>", run) == PAYLOAD
    # el schema se pasa en 'format' y se usa el modelo configurado
    assert http.calls[0][1]["format"] and http.calls[0][1]["model"] == "llama3.1"
    # modelo económico para análisis
    c2 = OllamaClient("http://x:11434", "big", 5, 0, analysis_model="small")
    assert c2.model_for("extract_job") == "small" and c2.model_for("cover_letter") == "big"
    # respuesta sin JSON válido -> error
    bad = OllamaClient("http://x:11434", "llama3.1", 5, 0, http=FakeHttp("no es json"))
    with log.run("cv_upload") as run:
        with pytest.raises(OllamaError):
            bad.run("cv_profile", "<cv>x</cv>", run)


def test_llm_factory_selects_provider():
    from lazarus import llm
    from lazarus.claude_client import ClaudeClient

    base = {"claude": {"binary": "claude", "timeout_s": 5, "retries": 0},
            "codex": {"binary": "codex", "timeout_s": 5, "retries": 0, "model": "", "prompt_via": "stdin"}}
    assert llm.provider({}) == "claude"                       # por defecto
    assert isinstance(llm.make_client({**base, "llm": {"provider": "claude"}}), ClaudeClient)
    client = llm.make_client({**base, "llm": {"provider": "codex"}})
    assert isinstance(client, CodexClient) and client.binary == "codex"
    assert llm.label({**base, "llm": {"provider": "codex"}}) == "ChatGPT (Codex)"
    from lazarus.ollama_client import OllamaClient
    oc = llm.make_client({"llm": {"provider": "ollama"}, "ollama": {"host": "http://h:1", "model": "qwen2.5"}})
    assert isinstance(oc, OllamaClient) and oc.model == "qwen2.5" and oc.host == "http://h:1"
    assert llm.label({"llm": {"provider": "ollama"}}) == "Ollama (local)"


def test_service_uses_codex_when_selected(cfg):
    """Con provider=codex, Lazarus enruta por un CodexClient y mantiene el alias self.claude."""
    from lazarus.services import Lazarus

    cfg["llm"] = {"provider": "codex"}
    app = Lazarus(cfg)
    assert type(app.llm).__name__ == "CodexClient"
    assert app.claude is app.llm
    app.db.close()


def test_service_switches_provider_via_setting(cfg):
    """Cambiar llm.provider en la interfaz reconstruye el cliente del nuevo proveedor."""
    from lazarus.services import Lazarus

    app = Lazarus(cfg)  # por defecto: claude
    assert type(app.llm).__name__ == "ClaudeClient"
    app.set_setting("llm.provider", "codex")
    assert type(app.llm).__name__ == "CodexClient"
    app.db.close()


def test_codex_cleans_up_temp_files(tmp_path):
    """Los archivos temporales (schema y salida) se borran después de cada llamada."""
    from lazarus.claude_client import workdir

    before = set(workdir().iterdir())

    def runner(cmd, input=None, **kw):
        return SimpleNamespace(returncode=0, stdout=json.dumps(PAYLOAD), stderr="")

    _run(CodexClient("codex", 5, 0, runner=runner), tmp_path)
    leftovers = set(workdir().iterdir()) - before
    assert not leftovers, f"quedaron archivos sin limpiar: {leftovers}"
