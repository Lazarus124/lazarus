"""Recorrido completo con fakes: CV -> búsqueda -> análisis -> ranking -> carta -> métricas -> logs."""
import json
import zipfile
import io

import pytest

from lazarus import metrics
from lazarus.letters import to_docx_bytes
from lazarus.models import RawJob
from tests.conftest import CV_TEXT, FakeBrightData, FakeFirecrawlClient, FakeRunner, make_docx


def _bd_jobs():
    return {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/1?trk=x", "Buscamos DevOps. AWS, Linux, Terraform.",
               title="DevOps Jr", company="Acme", location="Guadalajara", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/2", "Cloud support Remoto. AWS.",
               title="Cloud Support", company="Beta", location="Remoto", country="MX"),
    ]}


def _fc():
    return FakeFirecrawlClient([
        ("https://mx.computrabajo.com/oferta-1", "DevOps Jr - Acme", "DevOps Jr en Acme. AWS, Linux."),
        ("https://occ.com.mx/empleo/2", "Listado", "No es vacante: listado de 50 empleos"),
        ("https://otro-sitio.com/x", "Fuera de lista", "irrelevante"),
    ])


def test_full_flow(make_app):
    fc = _fc()
    app = make_app(brightdata=FakeBrightData(_bd_jobs()), fc_client=fc)

    cv = app.upload_cv("cv.docx", make_docx(CV_TEXT))
    prof = app.active_cv()["profile"]
    assert "aws" in prof["skills"] and "inglés" in prof["skills"]

    res = app.search("devops", "Guadalajara", "MX", ["linkedin", "web"])
    assert res["results"]["linkedin"]["status"] == "ok"
    assert res["results"]["web"]["status"] == "ok"
    assert fc.search_calls[0]["include_domains"] and "mx.computrabajo.com" in fc.search_calls[0]["include_domains"]
    assert "otro-sitio.com/x" not in " ".join(fc.scrape_calls)

    sid = res["search_id"]
    a = app.analyze(sid)
    assert a["not_job"] == 1 and a["failed"] == 0
    # El dedup ocurre: la vacante de Computrabajo con la misma empresa y título que LinkedIn queda duplicada
    # solo si coinciden título y empresa; aquí el título viene del scrape ("DevOps Jr - Acme"), así que no coincide.
    ranking = app.ranking(sid)
    assert len(ranking) >= 2
    assert ranking == sorted(ranking, key=lambda r: -r["score"])
    top = ranking[0]
    assert top["breakdown"]["skills_matched"]

    e = app.explain_top(sid)
    assert e["done"] >= 1
    assert app.ranking(sid)[0]["reasons"]["reasons"]

    letter = app.generate_letter(top["match_id"])
    assert "Acme" in letter["body"] or letter["body"].startswith("Estimado")
    assert to_docx_bytes(letter["body"])[:2] == b"PK"

    df = metrics.load_frame(app.db, search_id=sid)
    assert len(df) == len(ranking)
    assert not metrics.top_skills(df).empty

    # Búsqueda igual reciente: se reutiliza
    again = app.search("devops", "Guadalajara", "MX", ["linkedin", "web"])
    assert again["reused"] and again["search_id"] == sid

    # Segunda búsqueda forzada: Firecrawl no vuelve a hacer scrape de URLs ya guardadas
    before = len(fc.scrape_calls)
    app.search("devops", "Guadalajara", "MX", ["web"], force=True)
    assert len(fc.scrape_calls) == before

    # Exportar una corrida
    z = zipfile.ZipFile(io.BytesIO(app.export_run(res["run_id"])))
    assert any(n.endswith(".jsonl") for n in z.namelist())
    assert not app.performance(7).empty


def test_t8_logs_have_no_cv_text_or_keys(make_app, cfg):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()), fc_client=_fc())
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "MX", ["linkedin", "web"])["search_id"]
    app.analyze(sid)
    app.generate_letter(app.ranking(sid)[0]["match_id"])
    blob = "".join(p.read_text(encoding="utf-8") for p in cfg["paths"]["logs"].glob("*.jsonl"))
    blob += json.dumps(app.db.query("SELECT * FROM run_step")) + json.dumps(app.db.query("SELECT * FROM run"))
    assert "SECRETO_CV_MARCADOR" not in blob
    assert "fc-test" not in blob and "bd-test" not in blob
    assert not (cfg["paths"]["logs"] / "debug").exists()


def test_tr3_sources_never_receive_cv_text(make_app):
    bd = FakeBrightData(_bd_jobs())
    fc = _fc()
    app = make_app(brightdata=bd, fc_client=fc)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.search("devops", "Guadalajara", "MX", ["linkedin", "web"])
    sent = json.dumps(bd.calls) + json.dumps(fc.search_calls) + json.dumps(fc.scrape_calls)
    assert "SECRETO_CV_MARCADOR" not in sent and "María" not in sent


def test_source_failure_does_not_stop_others(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs(), fail={"indeed"}), fc_client=_fc())
    res = app.search("devops", "", "MX", ["linkedin", "indeed"])
    assert res["results"]["indeed"]["status"] == "error"
    assert res["results"]["linkedin"]["status"] == "ok"
    step = app.db.one("SELECT status FROM run_step WHERE name = 'brightdata.indeed'")
    assert step["status"] == "error"


def test_debug_mode_writes_debug_folder(make_app, cfg):
    app = make_app()
    app.log.debug = True
    res = app.upload_cv("cv.docx", make_docx(CV_TEXT))
    folder = cfg["paths"]["logs"] / "debug" / res["run_id"]
    assert folder.exists() and any("stdin" in f.name for f in folder.iterdir())


def test_claude_failure_marks_job_failed(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    sid = app.search("devops", "", "MX", ["linkedin"])["search_id"]
    app.claude.runner = FakeRunner(garbage=True)
    a = app.analyze(sid)
    assert a["failed"] == 2
    assert app.pending_count(sid) == 2


def test_country_filter_and_country_in_portal_query(make_app):
    """Búsqueda en AR: las ofertas de Chile se ocultan por defecto y el país va en la consulta a los portales."""
    fc = FakeFirecrawlClient([("https://getonbrd.com/jobs/arq-cl", "Arquitecto Cloud - Chile", "Arquitecto cloud en Chile. AWS.")])
    bd = FakeBrightData({"linkedin": [RawJob("linkedin", "https://www.linkedin.com/jobs/view/9", "Arquitecto AWS.",
                                             title="Arquitecto", company="Acme", country="AR")]})
    app = make_app(brightdata=bd, fc_client=fc)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("arquitecto de nube", "", "AR", ["linkedin", "web"])["search_id"]
    assert "Argentina" in fc.search_calls[0]["query"]
    app.analyze(sid)
    # El fake de Claude devuelve country="MX" para todas: se fuerza Chile en la de Get on Board
    app.db.execute("UPDATE job_analysis SET country = 'CL' WHERE job_id = (SELECT id FROM job WHERE url LIKE '%getonbrd%')")
    app.db.execute("UPDATE job_analysis SET country = 'AR' WHERE job_id = (SELECT id FROM job WHERE url LIKE '%linkedin%')")
    shown = {r["url"] for r in app.ranking(sid, other_countries=False)}
    assert shown == {"https://www.linkedin.com/jobs/view/9"}
    assert len(app.ranking(sid, other_countries=True)) == 2


def test_brightdata_unmapped_records_report_keys(tmp_path):
    import httpx
    from lazarus.db import DB
    from lazarus.runlog import RunLogger
    from lazarus.sources.brightdata_source import BrightDataSource

    def handler(req):
        if req.url.path.endswith("/trigger"):
            return httpx.Response(200, json={"snapshot_id": "s"})
        if "/progress/" in req.url.path:
            return httpx.Response(200, json={"status": "ready"})
        return httpx.Response(200, json=[{"link": "x", "texto_raro": "y"}])

    cfg = {"datasets": {"indeed": "gd_x"}, "limit_per_source": 5, "poll_interval_s": 0, "poll_timeout_s": 5, "inputs": {}}
    src = BrightDataSource("k", cfg, client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    log = RunLogger(DB(tmp_path / "t.db"), tmp_path / "logs")
    with log.run("search") as run:
        jobs, units, diag = src.search("indeed", "devops", "", "MX", run)
    assert jobs == [] and diag["unmapped"] == 1 and diag["sample_keys"] == ["link", "texto_raro"]


def test_all_portals_and_max_pages(make_app):
    fc = FakeFirecrawlClient([(f"https://bumeran.com.ar/oferta-{i}", f"Oferta {i}", f"Oferta {i}. AWS.") for i in range(10)])
    app = make_app(fc_client=fc)
    app.search("devops", "", "MX", ["web"], all_portals=True, max_pages=3, expand_titles=False)
    assert "bumeran.com.ar" in fc.search_calls[0]["include_domains"]  # portal de AR aunque el país es MX
    assert len(fc.scrape_calls) == 3
    assert app.estimate(["web"], 30)["firecrawl"] == 12 + 30  # 60 resultados = 12 créditos + 30 páginas


def test_query_expansion_adds_related_titles(make_app):
    """Por defecto, 'SOC' también busca puestos relacionados (security analyst, …); se puede desactivar."""
    bd = FakeBrightData()
    app = make_app(brightdata=bd)
    app.cfg["search"]["max_query_terms"] = 3
    res = app.search("SOC", "", "MX", ["linkedin"])
    queries = {c[1] for c in bd.calls}
    assert "SOC" in queries and any("security analyst" in q for q in queries)
    assert len(res["terms"]) == 3 and res["terms"][0] == "SOC"
    # Con la expansión desactivada, solo el término original.
    bd.calls.clear()
    res2 = app.search("SOC", "", "MX", ["linkedin"], force=True, expand_titles=False)
    assert {c[1] for c in bd.calls} == {"SOC"} and res2["terms"] == ["SOC"]


def _mix_jobs():
    return {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/1", "Buscamos ingeniero con AWS, Python y Linux.",
               title="DevOps", company="A", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/2", "Pastelería artesanal: repostería y decoración de tortas.",
               title="Pastelero", company="B", country="MX"),
    ]}


def test_analyze_prefilter_defers_unrelated_jobs(make_app):
    """Con CV y pre-filtro, la vacante sin ninguna coincidencia de skills queda 'omitida', no se analiza."""
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = True
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    res = app.analyze(sid)
    assert res["skipped"] == 1 and res["ok"] == 1 and app.skipped_count(sid) == 1
    # La omitida no aparece en el ranking (no tiene análisis).
    assert all("Pasteler" not in (r.get("title") or "") for r in app.ranking(sid))
    # Analizar las omitidas las procesa sin pre-filtro.
    res2 = app.analyze_skipped(sid)
    assert res2["skipped"] == 0 and app.skipped_count(sid) == 0


def test_prefilter_safeguard_when_nothing_matches(make_app):
    """Si ninguna vacante coincide con el CV, el pre-filtro no las omite todas."""
    jobs = {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/1", "Pastelería y repostería artesanal.",
               title="Pastelero", company="A", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/2", "Atención al público en tienda de ropa.",
               title="Vendedor", company="B", country="MX"),
    ]}
    app = make_app(brightdata=FakeBrightData(jobs))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = True
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    res = app.analyze(sid)
    assert res["skipped"] == 0  # no se omiten todas


def test_search_counts(make_app):
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    app.analyze(sid)
    cnt = app.search_counts(sid)
    assert cnt["found"] == 2 and cnt["analyzed"] >= 1
    assert cnt["with_affinity"] == cnt["affinity_high"] + cnt["affinity_mid"]
    assert cnt["with_affinity"] <= cnt["analyzed"]


def test_import_github_skills(make_app):
    from types import SimpleNamespace
    app = make_app()
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    repos = [{"language": "Go", "topics": ["kubernetes", "terraform"], "fork": False},
             {"language": "Python", "topics": [], "fork": False},
             {"language": "JavaScript", "topics": [], "fork": True}]
    http = SimpleNamespace(get=lambda url, params=None, headers=None, timeout=None:
                           SimpleNamespace(status_code=200, json=lambda: repos))
    res = app.import_github_skills("octocat", http=http)
    assert res["repos"] == 3
    skills = set(app.active_cv()["profile"]["skills"])
    assert {"go", "kubernetes", "terraform"} <= skills
    with pytest.raises(ValueError):
        app.import_github_skills("bad name!!", http=http)


def test_ats_check(make_app):
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    app.analyze(sid)
    jid = app.ranking(sid)[0]["job_id"]
    r = app.ats_check(jid)
    assert 0 <= r["ats_score"] <= 100 and r["verdict"] in ("strong", "medium", "weak")
    assert app.get_ats_check(jid)["ats_score"] == r["ats_score"]


def test_mock_interview(make_app):
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    app.analyze(sid)
    jid = app.ranking(sid)[0]["job_id"]
    qs = app.mock_questions(jid)
    assert qs and isinstance(qs[0], str)
    fb = app.mock_feedback(jid, qs[0], "Mi respuesta de ejemplo.")
    assert 0 <= fb["score"] <= 100 and fb["better_answer"]


def test_multi_cv_management(make_app):
    app = make_app()
    app.upload_cv("cv1.docx", make_docx(CV_TEXT))
    app.upload_cv("cv2.docx", make_docx(CV_TEXT + " Experiencia extra en Terraform."))
    assert len(app.list_cvs()) == 2
    first = [c for c in app.list_cvs() if c["filename"] == "cv1.docx"][0]["id"]
    app.rename_cv(first, "CV para DevOps")
    assert any(c["filename"] == "CV para DevOps" for c in app.list_cvs())
    app.activate_cv(first)
    assert app.active_cv()["id"] == first
    app.delete_cv(first)
    assert first not in {c["id"] for c in app.list_cvs()} and app.active_cv() is not None


def test_search_monitors(make_app):
    app = make_app()
    app.save_preset("SOC", {"keyword": "SOC", "sources": ["linkedin"]})
    app.set_monitored("SOC", True)
    assert app.is_monitored("SOC") and app.monitored_presets()[0]["name"] == "SOC"
    app.mark_monitor_checked("SOC")
    assert app.monitored_presets()[0]["last_checked"]
    app.delete_preset("SOC")
    assert not app.is_monitored("SOC")


def test_add_job_from_text_and_tailor(make_app):
    """Pegar el texto de una vacante crea la posición, la analiza y permite adaptar el CV."""
    app = make_app()
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    text = "Buscamos ingeniero DevOps con AWS, Linux y Terraform. Trabajo remoto. " * 5
    jid = app.add_job_from_text(text, title="DevOps", company="Acme")
    assert jid and app.job_detail(jid)["title"] == "DevOps"
    # idempotente: el mismo texto no crea otra posición
    assert app.add_job_from_text(text, title="DevOps", company="Acme") == jid
    tailored = app.tailor_cv(jid)
    assert tailored.get("headline") and app.get_tailored_cv(jid)
    with pytest.raises(ValueError):
        app.add_job_from_text("corto")


def test_salary_guide(make_app):
    from types import SimpleNamespace
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    app.analyze(sid)
    jid = app.ranking(sid)[0]["job_id"]
    app.firecrawl = SimpleNamespace(
        available=lambda: (True, ""),
        research=lambda queries, run: ([{"title": "Sueldos IT", "url": "https://x.com", "text": "DevOps gana X"}], 2))
    g = app.salary_guide(jid)
    assert g["suggested_range"] and g["confidence"] in ("low", "medium", "high")
    assert app.get_salary_guide(jid)["suggested_range"] == g["suggested_range"]


def test_search_presets(make_app):
    app = make_app()
    app.save_preset("SOC remoto", {"keyword": "SOC", "sources": ["linkedin"], "country": "AR"})
    assert app.list_presets()["SOC remoto"]["keyword"] == "SOC"
    app.delete_preset("SOC remoto")
    assert "SOC remoto" not in app.list_presets()
    with pytest.raises(ValueError):
        app.save_preset("  ", {"keyword": "x"})


def test_hide_jobs_excludes_from_ranking(make_app):
    """Eliminar (ocultar) vacantes las saca del ranking y es reversible con include_hidden."""
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    app.analyze(sid)
    before = app.ranking(sid)
    assert before
    jid = before[0]["job_id"]
    assert app.hide_jobs([jid]) == 1
    assert jid not in {r["job_id"] for r in app.ranking(sid)}
    assert jid in {r["job_id"] for r in app.ranking(sid, include_hidden=True)}


def test_sector_field_filter(make_app):
    """Buscando en tecnología, una vacante de área administrativa (p. ej. SOC administrativo) se oculta."""
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], sector="technology", expand_titles=False)["search_id"]
    app.analyze(sid)
    titles = {r["title"] for r in app.ranking(sid)}
    assert "DevOps" in titles and "Pastelero" not in titles
    assert "Pastelero" in {r["title"] for r in app.ranking(sid, include_other_fields=True)}


def test_language_filter(make_app):
    """El filtro de idioma oculta las vacantes de otros idiomas (deja las de idioma desconocido)."""
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    app.analyze(sid)
    assert app.ranking(sid, languages=["es"])          # las vacantes de prueba están en español
    assert app.ranking(sid, languages=["en"]) == []    # ninguna en inglés


def test_analyze_cap_limits_jobs(make_app):
    """El tope analiza solo N vacantes; el resto queda omitido y re-analizable."""
    app = make_app(brightdata=FakeBrightData(_mix_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    app.cfg["search"]["prefilter"] = False
    sid = app.search("devops", "", "MX", ["linkedin"], expand_titles=False)["search_id"]
    res = app.analyze(sid, max_analyze=1)
    assert res["ok"] + res["not_job"] == 1 and res["skipped"] == 1


def test_export_search_report(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()), fc_client=_fc())
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "AR", ["linkedin", "web"])["search_id"]
    app.analyze(sid)
    app.explain_top(sid)
    z = zipfile.ZipFile(io.BytesIO(app.export_search(sid)))
    assert {"LEEME.txt", "resumen.json", "eventos.jsonl"} <= set(z.namelist())
    summary = json.loads(z.read("resumen.json"))
    assert {r["kind"] for r in summary["runs"]} == {"search", "analyze", "explain"}
    fc_step = next(s for r in summary["runs"] for s in r["steps"] if s["name"] == "firecrawl.search")
    assert fc_step["data"]["query"] == "devops Argentina"
    assert summary["jobs_by_source"]["linkedin"] == 2
    blob = b"".join(z.read(n) for n in z.namelist())
    assert b"SECRETO_CV_MARCADOR" not in blob


def test_remote_search(make_app):
    fc = _fc()
    bd = FakeBrightData(_bd_jobs())
    app = make_app(brightdata=bd, fc_client=fc)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "MX", ["linkedin", "web"], remote=True)["search_id"]
    assert fc.search_calls[0]["query"] == "devops remoto México"
    assert app.db.one("SELECT remote FROM search WHERE id = ?", (sid,))["remote"] == 1
    app.analyze(sid)
    # El fake de Claude marca "remote" solo la vacante con "Remoto" en el texto (Cloud Support)
    titles = {r["title"] for r in app.ranking(sid)}
    assert titles == {"Cloud Support"}
    assert len(app.ranking(sid, remote_only=False)) > 1
    # Una búsqueda igual pero no remota no reutiliza la remota
    assert not app.search("devops", "", "MX", ["linkedin", "web"])["reused"]


def test_old_database_gets_remote_column(tmp_path):
    import sqlite3
    from lazarus.db import DB
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE search (id INTEGER PRIMARY KEY, keyword TEXT NOT NULL, location TEXT, country TEXT,"
                " sources_json TEXT NOT NULL, run_id TEXT, created_at TEXT NOT NULL)")
    con.execute("INSERT INTO search (keyword, sources_json, created_at) VALUES ('x', '[]', 'now')")
    con.commit()
    con.close()
    db = DB(path)
    assert db.one("SELECT remote FROM search")["remote"] == 0


def test_level_filter_hides_positions_above_my_level(make_app):
    jobs = {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/21", "Junior DevOps. AWS.", title="DevOps Jr", company="A", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/22", "Senior DevOps. AWS.", title="DevOps Sr", company="B", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/23", "DevOps con 8 años. AWS.", title="DevOps", company="C", country="MX"),
    ]}
    bd = FakeBrightData(jobs)
    app = make_app(brightdata=bd)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))  # el fake: junior, 2 años
    sid = app.search("devops", "", "MX", ["linkedin"], level="junior")["search_id"]
    assert bd.calls  # la búsqueda llegó a la fuente
    app.analyze(sid)
    app.db.execute("UPDATE job_analysis SET seniority = 'senior' WHERE job_id = (SELECT id FROM job WHERE url LIKE '%/22')")
    app.db.execute("UPDATE job_analysis SET years_min = 8 WHERE job_id = (SELECT id FROM job WHERE url LIKE '%/23')")
    assert {r["title"] for r in app.ranking(sid)} == {"DevOps Jr"}
    assert len(app.ranking(sid, my_level_only=False)) == 3
    assert app.db.one("SELECT level FROM search WHERE id = ?", (sid,))["level"] == "junior"


def test_freshness_filter(make_app):
    jobs = {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/31", "DevOps nueva. AWS.", title="Nueva", company="A",
               country="MX", posted_at="hace 1 día"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/32", "DevOps vieja. AWS.", title="Vieja", company="B", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/33", "DevOps. AWS.", title="Sin dato", company="C", country="MX"),
    ]}
    app = make_app(brightdata=FakeBrightData(jobs))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "MX", ["linkedin"], freshness="week")["search_id"]
    app.analyze(sid)
    # "Sin dato" recibe posted_days_ago=2 del fake; se borra para simular una posición sin fecha
    app.db.execute("UPDATE job_analysis SET posted_on = NULL WHERE job_id = (SELECT id FROM job WHERE url LIKE '%/33')")
    titles = lambda **kw: {r["title"] for r in app.ranking(sid, **kw)}
    assert titles(max_age_days=7) == {"Nueva", "Sin dato"}
    assert titles(max_age_days=7, include_undated=False) == {"Nueva"}
    assert titles() == {"Nueva", "Vieja", "Sin dato"}
    assert app.db.one("SELECT freshness FROM search WHERE id = ?", (sid,))["freshness"] == "week"


def test_modalities_and_part_time(make_app):
    jobs = {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/51", "Remoto, medio tiempo. AWS.", title="R-PT", company="A", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/52", "Híbrido. AWS.", title="H", company="B", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/53", "Oficina. AWS.", title="P", company="C", country="MX"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/54", "Remoto. AWS.", title="R", company="D", country="MX"),
    ]}
    bd = FakeBrightData(jobs)
    fc = _fc()
    app = make_app(brightdata=bd, fc_client=fc)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "", "MX", ["linkedin", "web"], modalities=["remote", "hybrid"], expand_titles=False)["search_id"]
    app.analyze(sid)
    titles = lambda **kw: {r["title"] for r in app.ranking(sid, **kw)}
    assert titles() == {"R-PT", "H", "R"}  # sin presencial (y sin las de los portales, marcadas presencial)
    assert titles(modalities=["remote"], part_time_only=True) == {"R-PT"}
    assert "P" in titles(modalities=[])
    s = app.db.one("SELECT modalities, part_time, remote FROM search WHERE id = ?", (sid,))
    assert json.loads(s["modalities"]) == ["hybrid", "remote"] and s["remote"] == 0
    # Las tres modalidades = cualquiera; part time va en la consulta de los portales
    sid2 = app.search("devops", "", "MX", ["web"], modalities=["remote", "hybrid", "onsite"], part_time=True, expand_titles=False)["search_id"]
    assert app.db.one("SELECT modalities FROM search WHERE id = ?", (sid2,))["modalities"] is None
    assert fc.search_calls[-1]["query"].startswith("devops part time")
