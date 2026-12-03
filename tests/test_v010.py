"""Versión 0.10: idioma, área, vacantes eliminadas, resumen de afinidad, plantillas, pendientes y sueldos."""
import json
from types import SimpleNamespace

import httpx
import pytest

from lazarus import fx, job_titles, languages
from lazarus.models import RawJob
from tests.conftest import CV_TEXT, FakeBrightData, FakeFirecrawlClient, make_docx
from tests.test_flow import _bd_jobs


def _job(n, title, desc="AWS, Linux.", company="Acme"):
    return RawJob("linkedin", f"https://www.linkedin.com/jobs/view/{n}", desc, title=title, company=company,
                  country="MX", location="Guadalajara")


# ----------------------------------------------------------------- idioma
def test_cv_languages_and_missing_requirements():
    mine = languages.from_cv(["Español nativo", "Inglés B2", "Portugués básico"])
    assert mine == {"es": "native", "en": "intermediate", "pt": "basic"}
    assert languages.from_cv([]) == {"es": "native"}
    req = languages.clean_required([{"language": "English", "level": "advanced", "mandatory": True},
                                    {"language": "fr", "level": "basic", "mandatory": False}])
    assert [g["language"] for g in languages.missing(req, mine)] == ["en"]  # el francés es deseable
    assert not languages.missing(req, {**mine, "en": "advanced"})
    assert languages.describe(req[0]) == "Inglés avanzado"


def test_ranking_hides_jobs_that_require_languages_i_dont_have(make_app):
    jobs = {"linkedin": [_job(1, "DevOps Jr", "AWS. FRANCES_MARCA"), _job(2, "DevOps Jr 2", "AWS.", "Beta")]}
    app = make_app(brightdata=FakeBrightData(jobs))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"],
                     languages={"es": "native", "en": "intermediate", "pt": "none"})["search_id"]
    app.analyze(sid)
    titles = [r["title"] for r in app.ranking(sid)]
    assert titles == ["DevOps Jr 2"]
    assert len(app.ranking(sid, language_filter=False)) == 2
    sid2 = app.search("devops", "Guadalajara", "MX", ["linkedin"], force=True)["search_id"]
    assert len(app.ranking(sid2)) == 2  # sin filtro de idioma en esa búsqueda


# ----------------------------------------------------------------- área (SOC)
def test_soc_in_technology_uses_contextual_terms_and_drops_other_areas(make_app):
    related = ["SOC Analyst", "Analista SOC", "Security Analyst"]
    assert job_titles.query_phrases("SOC", related, "technology")[:2] == ["SOC Analyst", "Analista SOC"]
    assert job_titles.query_phrases("SOC", related, "general")[0] == "SOC"
    assert job_titles.other_area("SOC Compliance Accountant", "technology") is False  # «soc» es técnica: decide Claude
    assert job_titles.other_area("Contador Público", "technology")
    assert not job_titles.other_area("Contador Público", "general")
    jobs = {"linkedin": [_job(10, "SOC Analyst", "SIEM."), _job(11, "Accounting Assistant", "SOC 2 reports."),
                         _job(12, "SOC 2 Analyst", "AUDITORIA_MARCA", "Beta")]}
    bd = FakeBrightData(jobs)
    app = make_app(brightdata=bd)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    res = app.search("SOC", "Guadalajara", "MX", ["linkedin"], sector="technology", related_titles=related)
    assert bd.calls[0][1].startswith('("SOC Analyst" OR "Analista SOC"')
    assert res["results"]["linkedin"]["diag"]["other_area"] == 1  # el contable no llega a Claude
    app.analyze(res["search_id"])
    assert [r["title"] for r in app.ranking(res["search_id"])] == ["SOC Analyst"]  # SOC 2 = auditoría


# ----------------------------------------------------------------- eliminar vacantes
def test_discarded_jobs_never_come_back(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    first = app.ranking(sid)[0]
    assert app.discard_jobs([first["job_id"]]) == 1
    assert first["job_id"] not in [r["job_id"] for r in app.ranking(sid)]
    assert first["job_id"] in [r["job_id"] for r in app.ranking(sid, include_hidden=True)]
    # Una búsqueda nueva que trae la misma vacante (misma URL) la descarta al guardarla.
    res = app.search("devops", "Guadalajara", "MX", ["linkedin"], force=True)
    assert res["results"]["linkedin"]["discarded"] == 1
    assert first["job_id"] not in [r["job_id"] for r in app.ranking(None)]
    # Republicada con otra URL pero mismo puesto y empresa: también se descarta.
    again = RawJob("linkedin", "https://www.linkedin.com/jobs/view/999999", "x", title=first["title"],
                   company=first["company"], country=first["country"])
    from lazarus import normalize
    assert normalize.insert_raw_jobs(app.db, [again], sid)["discarded"] == 1
    assert app.restore_jobs([first["job_id"]]) == 1
    assert first["job_id"] in [r["job_id"] for r in app.ranking(sid)]


def test_overview_counts_and_affinity(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    rows = app.ranking(sid)
    ov = app.search_overview(sid, rows)
    assert ov["found"] == 2 and ov["reviewed"] == 2 and ov["shown"] == 2
    app.cfg["search"]["affinity_min"] = 101
    ov = app.search_overview(sid, rows)
    assert ov["affinity"] == 0 and "terraform" in ov["top_missing"]


# ----------------------------------------------------------------- plantillas y pendientes
def test_presets_round_trip(make_app):
    app = make_app()
    app.save_preset("  SOC   semanal ", {"f_keyword": "SOC", "f_fresh": "week"})
    assert app.presets()["SOC semanal"]["values"] == {"f_keyword": "SOC", "f_fresh": "week"}
    with pytest.raises(ValueError):
        app.save_preset(" ", {})
    app.delete_preset("SOC semanal")
    assert app.presets() == {}


def test_pending_results_keep_only_the_two_latest_searches(make_app):
    app = make_app()
    for i in range(1, 5):
        app.db.execute("INSERT INTO search (keyword, location, country, sources_json, created_at) VALUES (?,?,?,?,?)",
                       (f"k{i}", "", "MX", '["linkedin"]', f"2026-12-0{i}T00:00:00+00:00"))
        app.db.execute("INSERT INTO pending_source (search_id, source, snapshot_id, created_at) VALUES (?,?,?,?)",
                       (i, "linkedin", f"s{i}", "2026-12-01T00:00:00+00:00"))
    assert [p["keyword"] for p in app.pending_searches()] == ["k4", "k3"]
    assert app.db.one("SELECT COUNT(*) AS n FROM pending_source")["n"] == 2


# ----------------------------------------------------------------- sueldos
def test_salary_research_keeps_only_real_sources(make_app):
    fc = FakeFirecrawlClient([("https://sueldos.example.com/devops", "Sueldos DevOps", "DevOps junior: 22.000 a 34.000")])
    app = make_app(brightdata=FakeBrightData(_bd_jobs()), fc_client=fc)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    jid = app.ranking(sid)[0]["job_id"]
    res = app.research_salary(jid)
    assert res["ask"] == 32000 and res["currency"] == "MXN" and res["country"] == "MX"
    assert [d["source_url"] for d in res["data_points"]] == ["https://sueldos.example.com/devops", "vacantes"]
    assert isinstance(res["own_count"], int)  # vacantes similares con sueldo (aquí los títulos difieren)
    assert any("salario" in c["query"] for c in fc.search_calls)
    assert app.get_salary_research(jid)["ask"] == 32000


def test_fx_conversion_and_cache(make_app):
    app = make_app()
    payload = {"result": "success", "time_last_update_utc": "Wed, 02 Dec 2026", "rates": {"USD": 1, "ARS": 1600, "MXN": 20}}
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    table = fx.rates(app.db, client)
    assert fx.convert(1600, "ARS", "USD", table) == 1 and fx.convert(20, "MXN", "ARS", table) == 1600
    assert fx.convert(1, "XXX", "USD", table) is None
    fx.rates(app.db, client)
    assert len(calls) == 1  # segunda vez desde la base
    assert fx.fmt_money(1234567.8, "ARS") == "ARS 1.234.568"
