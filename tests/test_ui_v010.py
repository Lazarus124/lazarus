"""Pantallas nuevas de la versión 0.10."""
import json
from pathlib import Path
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from lazarus import fx
from tests.conftest import CV_TEXT, FakeBrightData, FakeRunner, make_docx
from tests.test_flow import _bd_jobs

ROOT = Path(__file__).resolve().parent.parent


def _app(make_app, monkeypatch):
    from lazarus import ui
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    submitted = []
    app.worker = SimpleNamespace(active=lambda: [], tasks={}, get=lambda t: None, for_search=lambda s: None,
                                 submit_analysis=lambda s: None, latest_for_key=lambda k: None,
                                 submit_search=lambda **p: submitted.append(p) or "t1",
                                 submit_call=lambda *a: "c1")
    monkeypatch.setattr(ui, "get_app", lambda: app)
    monkeypatch.setattr(ui, "resolve_binary", lambda b: None)
    return app, sid, submitted


def test_vacancies_summary_and_low_affinity_advice(make_app, monkeypatch):
    app, sid, _ = _app(make_app, monkeypatch)
    app.cfg["search"]["affinity_min"] = 101
    at = AppTest.from_file(str(ROOT / "views/3_Vacantes.py"), default_timeout=30)
    at.session_state["search_id"] = sid
    at.run()
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Sobre un total de **2 vacantes encontradas**" in text and "afinidad con **0**" in text
    assert "todavía no tiene afinidad" in text
    assert any(b.label == "Mejorar mi CV" for b in at.button)


def test_search_preset_save_and_load(make_app, monkeypatch):
    app, _, submitted = _app(make_app, monkeypatch)
    at = AppTest.from_file(str(ROOT / "views/2_Buscar.py"), default_timeout=30).run()
    at.text_input(key="f_keyword").set_value("SOC").run()
    at.selectbox(key="f_sector").set_value("technology").run()
    at.selectbox(key="f_fresh").set_value("week").run()
    assert not at.exception, at.exception
    ms = next(m for m in at.multiselect if m.label.startswith("Puestos similares"))
    assert "SOC Analyst" in ms.value
    next(t for t in at.text_input if t.label == "Nombre de la plantilla").set_value("SOC semanal").run()
    next(b for b in at.button if b.label == "Guardar plantilla").click().run()
    saved = app.presets()["SOC semanal"]["values"]
    assert saved["f_keyword"] == "SOC" and saved["f_fresh"] == "week" and "SOC Analyst" in saved["related"]
    # Página nueva: cargar la plantilla restaura los filtros.
    at = AppTest.from_file(str(ROOT / "views/2_Buscar.py"), default_timeout=30).run()
    next(s for s in at.selectbox if s.label == "Plantilla de búsqueda").set_value("SOC semanal").run()
    next(b for b in at.button if b.label == "Cargar").click().run()
    assert not at.exception, at.exception
    assert at.text_input(key="f_keyword").value == "SOC"
    assert at.selectbox(key="f_fresh").value == "week" and at.selectbox(key="f_sector").value == "technology"
    at.pills[0].set_value(["remote"]).run() if at.pills else None
    next(b for b in at.button if b.label == "Buscar").click().run()
    assert submitted and submitted[-1]["sector"] == "technology" and submitted[-1]["languages"]["es"] == "native"


def test_interview_salary_section(make_app, monkeypatch):
    app, sid, _ = _app(make_app, monkeypatch)
    jid = app.ranking(sid)[0]["job_id"]
    app.set_status(jid, "favorito")
    app.db.execute("INSERT INTO setting (key, value) VALUES (?,?)", (f"salary_research.{jid}", json.dumps({
        "currency": "MXN", "period": "month", "range_low": 20000, "range_mid": 28000, "range_high": 35000,
        "ask": 32000, "ask_reasoning": "Cumple.", "confidence": "medium", "summary": "Resumen.",
        "data_points": [{"source_url": "vacantes", "date": "2026-11", "amount_low": 20000, "amount_high": 30000,
                         "currency": "MXN", "period": "month", "recent": True, "note": ""}],
        "negotiation_tips": ["Pregunta por bonos."], "caveats": [], "sources": [], "created_at": "2026-12-01T00:00:00+00:00"})))
    app.db.execute("INSERT INTO setting (key, value) VALUES (?,?)", (fx.CACHE_KEY, json.dumps(
        {"base": "USD", "rates": {"USD": 1, "MXN": 20, "ARS": 1600}, "updated": "hoy", "fetched_at": "2999-01-01T00:00:00+00:00"})))
    at = AppTest.from_file(str(ROOT / "views/8_Entrevista.py"), default_timeout=30).run()
    assert not at.exception, at.exception
    text = lambda: " ".join(m.value for m in at.markdown) + " ".join(str(m.value) for m in at.metric)
    assert "MXN 32.000" in text()
    at.selectbox(key=f"salary_ccy_{jid}").set_value("USD").run()
    assert not at.exception, at.exception
    assert "USD 1.600" in text() and "convertidos desde MXN" in " ".join(c.value for c in at.caption)
