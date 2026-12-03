"""Humo de la UI: cada página carga sin excepciones (sin red y sin claude)."""
import pytest
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent

# views/0_Inicio.py se prueba a través de app.py (usa enlaces del menú de navegación).
PAGES = ["app.py", "views/1_CV.py", "views/2_Buscar.py", "views/3_Vacantes.py", "views/4_Carta.py",
         "views/5_Mercado.py", "views/6_Configuracion.py", "views/7_Corridas.py",
         "views/8_Entrevista.py", "views/9_Seguimiento.py", "views/10_Tutor.py"]


@pytest.mark.parametrize("path", PAGES)
def test_page_loads(path, tmp_path, monkeypatch):
    monkeypatch.setenv("LAZARUS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", "")  # sin claude: la página de inicio muestra el error, no falla
    from lazarus.ui import get_app
    get_app.clear()
    at = AppTest.from_file(str(ROOT / path), default_timeout=30)
    at.run()
    assert not at.exception, at.exception


def _clear_cache():
    from lazarus.ui import get_app
    get_app.clear()


@pytest.mark.parametrize("path", PAGES)
def test_page_loads_with_data(path, make_app, cfg, monkeypatch):
    from tests.conftest import CV_TEXT, make_docx
    from tests.test_flow import _bd_jobs, _fc
    from tests.conftest import FakeBrightData

    app = make_app(brightdata=FakeBrightData(_bd_jobs()), fc_client=_fc())
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin", "web"])["search_id"]
    app.analyze(sid)
    app.explain_top(sid)
    app.generate_letter(app.ranking(sid)[0]["match_id"])
    app.db.close()

    monkeypatch.setenv("LAZARUS_DATA_DIR", str(cfg["paths"]["data"]))
    monkeypatch.setenv("PATH", "")
    _clear_cache()
    at = AppTest.from_file(str(ROOT / path), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    _clear_cache()


def test_sidebar_shows_login_when_session_expired(tmp_path, monkeypatch):
    """Con la sesión vencida, la barra lateral ofrece «Iniciar sesión en Claude»."""
    from lazarus import claude_client as cc
    monkeypatch.setenv("LAZARUS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cc, "resolve_binary", lambda b="claude": "/bin/claude")
    monkeypatch.setattr(cc, "auth_status", lambda b="claude", runner=None: {
        "supported": True, "logged_in": False, "email": None, "detail": ""})
    import lazarus.ui as ui
    monkeypatch.setattr(ui, "resolve_binary", cc.resolve_binary)
    monkeypatch.setattr(ui, "auth_status", cc.auth_status)
    ui.get_app.clear()
    at = AppTest.from_file(str(ROOT / "views/1_CV.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    assert any(b.label == "Iniciar sesión en Claude" for b in at.sidebar.button)
    ui.get_app.clear()


def test_interview_page_with_stages(make_app, cfg, monkeypatch):
    from tests.conftest import CV_TEXT, FakeBrightData, make_docx
    from tests.test_flow import _bd_jobs, _fc
    app = make_app(brightdata=FakeBrightData(_bd_jobs()), fc_client=_fc())
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    jid = app.ranking(sid)[0]["job_id"]
    app.set_stages(jid, ["Reclutador/a", "Hiring manager", "Mi etapa"])
    app.save_stage(jid, "Reclutador/a", "hecha", "Todo bien")
    app.prepare_stage(jid, "Hiring manager")
    app.tailor_cv(jid)
    app.db.close()
    monkeypatch.setenv("LAZARUS_DATA_DIR", str(cfg["paths"]["data"]))
    monkeypatch.setenv("PATH", "")
    _clear_cache()
    for path in ("views/8_Entrevista.py", "views/3_Vacantes.py"):
        at = AppTest.from_file(str(ROOT / path), default_timeout=30)
        at.session_state["interview_job"] = jid
        at.run()
        assert not at.exception, at.exception
    _clear_cache()


def test_tutor_page_with_plan(make_app, cfg, monkeypatch):
    from tests.test_tutor import _tutor_app
    app = _tutor_app(make_app)
    pid = app.create_learning_plan({"skills": [{"skill": "terraform", "level": "Desde cero"}], "hours": 5,
                                    "target_date": "2027-01-15", "styles": ["Videos"],
                                    "origin": {"kind": "mercado", "label": ""}})
    app.set_task_done(pid, "s1t1", True)
    app.tutor_chat(pid, "¿Qué sigue?")
    app.db.close()
    monkeypatch.setenv("LAZARUS_DATA_DIR", str(cfg["paths"]["data"]))
    monkeypatch.setenv("PATH", "")
    _clear_cache()
    at = AppTest.from_file(str(ROOT / "views/10_Tutor.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Infra de un blog" in text and "watch?v=abc123" in text
    assert [c.value for c in at.checkbox] == [True, False, False]  # 1 de 3 tareas hechas
    # nuevo plan: el formulario de preguntas aparece con las habilidades del mercado
    at.selectbox[0].set_value(None).run()
    assert not at.exception, at.exception
    _clear_cache()


def test_profile_editor_separates_save_and_recalculate(make_app, monkeypatch):
    from lazarus import ui
    from tests.conftest import CV_TEXT, make_docx
    app = make_app()
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    monkeypatch.setattr(ui, "get_app", lambda: app)
    monkeypatch.setattr(ui, "resolve_binary", lambda binary: None)
    at = AppTest.from_file(str(ROOT / "views/1_CV.py"), default_timeout=30).run()
    next(t for t in at.text_area if t.label == "Habilidades (una por línea)").set_value("Networking\nTerraform")
    next(t for t in at.text_area if t.label == "Resumen de tu perfil").set_value("Perfil corregido")
    next(b for b in at.button if b.label == "Guardar perfil").click().run()
    assert not at.exception, at.exception
    assert app.active_cv()["profile"]["skills"] == ["redes", "terraform"]
    assert app.active_cv()["profile"]["summary"] == "Perfil corregido"
    assert any("Perfil actualizado" in s.value for s in at.success)
    assert app.get_setting(f"cv_affinity_pending.{app.active_cv()['id']}") == "1"
    next(t for t in at.text_area if t.label == "Resumen de tu perfil").set_value("Sin guardar")
    next(b for b in at.button if b.label == "Recalcular afinidad").click().run()
    assert not at.exception, at.exception
    assert app.active_cv()["profile"]["summary"] == "Perfil corregido"
    assert app.get_setting(f"cv_affinity_pending.{app.active_cv()['id']}") is None
    assert any("Se recalculó la afinidad" in s.value for s in at.success)


def test_search_form_requires_location_and_submits_preferences(make_app, monkeypatch):
    from types import SimpleNamespace
    from lazarus import ui
    app = make_app()
    submitted = []

    def submit_search(**params):
        submitted.append(params)
        return "prueba"

    app.worker = SimpleNamespace(active=lambda: [], tasks={}, submit_search=submit_search, get=lambda task_id: None)
    monkeypatch.setattr(ui, "get_app", lambda: app)
    monkeypatch.setattr(ui, "resolve_binary", lambda binary: None)
    at = AppTest.from_file(str(ROOT / "views/2_Buscar.py"), default_timeout=30).run()
    assert next(c for c in at.checkbox if c.label == "Indeed").disabled
    next(t for t in at.text_input if t.label == "Puesto o palabras clave").set_value("Soporte")
    next(b for b in at.button if b.label == "Buscar").click().run()
    assert not submitted
    assert any("ciudad o zona" in w.value for w in at.warning)
    next(t for t in at.text_input if t.label == "Ciudad o región").set_value("Buenos Aires")
    next(t for t in at.selectbox if t.label == "País").set_value("AR")
    next(t for t in at.text_area if t.label.startswith("Zonas o localidades")).set_value("CABA\nZona Oeste")
    next(t for t in at.selectbox if t.label == "Área del trabajo").set_value("technology")
    next(c for c in at.checkbox if c.label == "Incluir portales gubernamentales").set_value(True)
    next(b for b in at.button if b.label == "Buscar").click().run()
    assert not at.exception, at.exception
    assert len(submitted) == 1
    assert submitted[0]["strict_location"]
    assert submitted[0]["zones"] == ["CABA", "Zona Oeste"]
    assert submitted[0]["sector"] == "technology" and submitted[0]["include_government"]


def test_search_page_offers_recovery_after_restart(make_app, monkeypatch):
    from types import SimpleNamespace
    from lazarus import ui
    app = make_app()
    sid = app.search("architect", "", "MX", ["web"], remote=True)["search_id"]
    app.db.execute("INSERT INTO pending_source (search_id, source, snapshot_id, created_at) VALUES (?, 'glassdoor', 'sd_test', 'now')",
                   (sid,))
    recovered = []

    def submit_resume(search_id, source):
        recovered.append((search_id, source))
        return "recovery"

    app.worker = SimpleNamespace(active=lambda: [], tasks={}, submit_resume=submit_resume, get=lambda task_id: None)
    monkeypatch.setattr(ui, "get_app", lambda: app)
    monkeypatch.setattr(ui, "resolve_binary", lambda binary: None)
    at = AppTest.from_file(str(ROOT / "views/2_Buscar.py"), default_timeout=30).run()
    next(b for b in at.button if b.label == "Volver a consultar resultados").click().run()
    assert not at.exception, at.exception
    assert recovered == [(sid, "glassdoor")]


def test_direct_sources_default_to_compatible_and_allow_deselection(make_app, monkeypatch):
    from lazarus import ui
    from lazarus.sources.public_sources import SOURCES
    app = make_app()
    monkeypatch.setattr(ui, "get_app", lambda: app)
    monkeypatch.setattr(ui, "resolve_binary", lambda binary: None)
    at = AppTest.from_file(str(ROOT / "views/2_Buscar.py"), default_timeout=30).run()
    for spec in SOURCES.values():
        assert next(c for c in at.checkbox if c.label == spec.label).value
    area = next(s for s in at.selectbox if s.label == "Área del trabajo")
    area.set_value("health").run()
    frontend = next(c for c in at.checkbox if c.label == "We Work Remotely · Programación")
    assert frontend.disabled and not frontend.value
    next(s for s in at.selectbox if s.label == "Área del trabajo").set_value("general").run()
    frontend = next(c for c in at.checkbox if c.label == "We Work Remotely · Programación")
    assert frontend.value and not frontend.disabled
    frontend.set_value(False).run()
    assert not next(c for c in at.checkbox if c.label == "We Work Remotely · Programación").value
    assert not at.exception, at.exception
