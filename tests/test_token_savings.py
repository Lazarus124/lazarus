"""Ahorro de tokens en la revisión y reintentos que se confirman antes de gastar."""
import json
from pathlib import Path
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from lazarus.models import RawJob
from tests.conftest import CV_TEXT, FakeBrightData, FakeRunner, fake_outputs, make_docx
from tests.test_flow import _bd_jobs

ROOT = Path(__file__).resolve().parent.parent


def test_job_text_is_compacted_and_capped(make_app):
    app = make_app()
    app.cfg["claude"]["max_job_chars"] = 100
    job = {"description": "Hola    mundo\n\n\n\n\nAWS " + "x" * 500, "posted_at": None, "title": "T",
           "company": "C", "location": "L", "url": "https://x"}
    block = app._job_block(job)
    assert "Hola mundo\n\nAWS" in block and block.count("x") <= 100


def test_tokens_are_reported_and_used_for_estimates(make_app):
    class CountingRunner(FakeRunner):
        def __call__(self, cmd, input=None, **kw):
            self.calls.append({"cmd": cmd})
            out = {"is_error": False, "structured_output": fake_outputs(input),
                   "usage": {"input_tokens": 900, "output_tokens": 100}}
            return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")

    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    sid = app.search("devops", "", "MX", ["linkedin"])["search_id"]
    # Sin historial: estimación por largo del texto.
    first = app.analysis_estimate(sid, ("pending",))
    assert first["jobs"] == 2 and first["tokens"] > 0 and not first["measured"]
    app.claude.runner = CountingRunner()
    summary = app.analyze(sid)
    assert summary["tokens"] == 2000
    # Con historial: usa el promedio real (1000 por vacante).
    app.db.execute("UPDATE job SET analysis_status = 'failed'")
    est = app.analysis_estimate(sid)
    assert est == {"jobs": 2, "tokens": 2000, "measured": True}


def test_failed_reviews_are_not_retried_until_the_user_confirms(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    sid = app.search("devops", "", "MX", ["linkedin"])["search_id"]
    app.claude.runner = FakeRunner(garbage=True)
    app.analyze(sid)
    assert len(app.claude.runner.calls) == 2  # una llamada por vacante, sin reintento automático
    assert app.retry_failed_analysis(sid) == 2
    assert app.pending_count(sid) == 2


def test_retry_dialog_shows_estimate_and_requeues(make_app, monkeypatch):
    from lazarus import ui
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "MX", ["linkedin"])["search_id"]
    app.db.execute("UPDATE job SET analysis_status = 'failed'")
    queued = []
    app.worker = SimpleNamespace(active=lambda: [], tasks={}, get=lambda task_id: None,
                                 for_search=lambda search_id: None,
                                 submit_analysis=lambda search_id: queued.append(search_id))
    monkeypatch.setattr(ui, "get_app", lambda: app)
    monkeypatch.setattr(ui, "resolve_binary", lambda binary: None)
    at = AppTest.from_file(str(ROOT / "views/3_Vacantes.py"), default_timeout=30)
    at.session_state["search_id"] = sid
    at.run()
    next(b for b in at.button if b.label.startswith("Reintentar 2 ofertas")).click().run()
    assert not at.exception, at.exception
    assert not queued  # todavía no: primero el aviso
    assert any("tokens" in m.value for m in at.markdown)
    next(b for b in at.button if b.label == "Sí, reintentar").click().run()
    assert set(queued) == {sid} and app.pending_count(sid) == 2  # el worker real no duplica la tarea
