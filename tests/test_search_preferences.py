"""Corrección del perfil y búsquedas por ubicación, área y tipo de portal."""
import io
import json
import zipfile

import pytest

from lazarus import normalize, scoring
from lazarus.models import RawJob
from lazarus.search_filters import location_matches
from tests.conftest import CV_TEXT, FakeBrightData, FakeFirecrawlClient, make_docx
from tests.test_flow import _bd_jobs


def test_bilingual_skills_match_without_inflating_coverage():
    score, breakdown = scoring.score(["Networking", "redes", "technical support"], "junior",
        ["redes", "computer networking", "soporte técnico"], [], "junior", "onsite", "AR", "AR")
    assert score == 100
    assert breakdown["skills_missing_required"] == []
    assert breakdown["skills_matched"] == ["redes", "soporte técnico"]
    # Conocer redes no implica conocer administración de redes o redes sociales.
    assert normalize.canon_skill("network administration") != normalize.canon_skill("networking")
    assert normalize.canon_skill("redes sociales") != normalize.canon_skill("networking")


def test_save_and_recalculate_are_independent_without_network(make_app, cfg):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    app.explain_top(sid)
    before = app.ranking(sid)[0]["score"]
    cv = app.active_cv()
    calls = len(app._runner.calls)
    profile = {**cv["profile"], "skills": ["AWS", "Linux", "Terraform", "Networking"],
               "summary": "PERFIL_EDITADO_PRIVADO"}
    res = app.save_cv_profile(cv["id"], profile)
    assert "matches" not in res
    assert app.ranking(sid)[0]["score"] == before
    assert app.get_setting(f"cv_affinity_pending.{cv['id']}") == "1"
    assert all(r["reasons"] is None for r in app.ranking(sid))
    assert app.active_cv()["profile"]["skills"] == ["aws", "linux", "terraform", "redes"]
    assert app.active_cv()["text"] == cv["text"]
    assert len(app._runner.calls) == calls
    recalculated = app.recalculate_affinity(cv["id"])
    assert recalculated["matches"] == 2
    assert app.ranking(sid)[0]["score"] > before
    assert app.get_setting(f"cv_affinity_pending.{cv['id']}") is None
    assert len(app._runner.calls) == calls
    logs = "".join(p.read_text(encoding="utf-8") for p in cfg["paths"]["logs"].glob("*.jsonl"))
    assert "PERFIL_EDITADO_PRIVADO" not in logs
    assert "PERFIL_EDITADO_PRIVADO" not in json.dumps(app.db.query("SELECT * FROM run"))
    # Incluso si solo cambia el resumen y no cambia el puntaje, se invalidan las razones anteriores.
    app.explain_top(sid)
    app.save_cv_profile(cv["id"], {**profile, "summary": "Otro resumen"})
    assert all(r["reasons"] is None for r in app.ranking(sid))


@pytest.mark.parametrize("years", [-1, 101, float("nan"), float("inf"), True])
def test_profile_rejects_invalid_years(make_app, years):
    app = make_app()
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    cv = app.active_cv()
    with pytest.raises(ValueError):
        app.save_cv_profile(cv["id"], {**cv["profile"], "years_experience": years})
    assert app.active_cv()["profile"] == cv["profile"]


def test_old_matches_are_recalculated_once_on_startup(make_app):
    app = make_app(brightdata=FakeBrightData(_bd_jobs()))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("devops", "Guadalajara", "MX", ["linkedin"])["search_id"]
    app.analyze(sid)
    app.db.execute("UPDATE job_analysis SET skills_required_json = '[\"Networking\"]', skills_nice_json = '[]'")
    app.db.execute("UPDATE match SET score = 0, reasons_json = '{}' ")
    app.db.execute("DELETE FROM setting WHERE key = 'skills_alias_revision'")
    reopened = make_app()
    assert all(r["score"] == 100 for r in reopened.ranking(sid))
    assert all(r["reasons"] is None for r in reopened.ranking(sid))


def test_free_locations_use_whole_words_and_caba_aliases():
    assert location_matches(["CABA"], None, "Capital Federal, Argentina")
    assert location_matches(["CABA"], "Ciudad Autónoma de Buenos Aires", None)
    assert location_matches(["Zona Norte"], None, "Zona Norte, Buenos Aires")
    assert not location_matches(["Zona Norte"], None, "Zona Noroeste, Buenos Aires")
    assert not location_matches(["San Martín"], "San Martiniano", None)
    assert not location_matches(["CABA"], None, None)


def test_nonremote_requires_location_and_remote_does_not(make_app):
    app = make_app()
    for modalities in ([], ["onsite"], ["hybrid"], ["remote", "onsite"]):
        with pytest.raises(ValueError, match="ciudad o zona"):
            app.search("soporte", "", "AR", ["linkedin"], modalities=modalities, strict_location=True)
    assert app.db.query("SELECT * FROM search") == []
    app.search("soporte", "", "AR", ["linkedin"], modalities=["remote"], strict_location=True)


def test_zones_reach_sources_and_query_option_is_respected(make_app):
    bd, fc = FakeBrightData(), FakeFirecrawlClient([])
    app = make_app(brightdata=bd, fc_client=fc)
    opts = dict(zones=["CABA", "Zona Norte"], strict_location=True)
    app.search("soporte", "Buenos Aires", "AR", ["linkedin", "web"], **opts)
    assert {c[2] for c in bd.calls} == {"CABA, Buenos Aires", "Zona Norte, Buenos Aires"}
    assert all(c[2] in c[1] for c in bd.calls)
    assert {c["query"] for c in fc.search_calls} == {
        "soporte CABA, Buenos Aires", "soporte Zona Norte, Buenos Aires"}
    bd.calls.clear()
    fc.search_calls.clear()
    app.search("soporte", "Buenos Aires", "AR", ["linkedin", "web"], include_location_in_query=False, **opts)
    assert all(c[1] == "soporte" for c in bd.calls)
    assert all(c["query"] == "soporte Argentina" for c in fc.search_calls)
    assert {c[2] for c in bd.calls} == {"CABA, Buenos Aires", "Zona Norte, Buenos Aires"}


def test_strict_ranking_excludes_other_cities_and_unknown_locations(make_app):
    jobs = [RawJob("linkedin", f"https://linkedin.com/jobs/view/location-{i}", "AWS.", title=f"Puesto {i}",
                   company=f"Empresa {i}", location=loc, country="AR")
            for i, loc in enumerate(["CABA", "Córdoba", None, "Remoto", "Zona Norte, Buenos Aires"])]
    app = make_app(brightdata=FakeBrightData({"linkedin": jobs}))
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("soporte", "", "AR", ["linkedin"], zones=["CABA", "Zona Norte"], strict_location=True)["search_id"]
    app.analyze(sid)
    for i, job in enumerate(jobs):
        app.db.execute("UPDATE job_analysis SET city = ?, country = 'AR', modality = ? WHERE job_id = "
                       "(SELECT id FROM job WHERE url = ?)",
                       (job.location, "remote" if i == 3 else "onsite", job.url))
    assert {r["title"] for r in app.ranking(sid)} == {"Puesto 0", "Puesto 3", "Puesto 4"}
    app.db.execute("UPDATE job_analysis SET country = 'CO' WHERE city = 'CABA'")
    assert {r["title"] for r in app.ranking(sid)} == {"Puesto 3", "Puesto 4"}


def test_portal_selection_respects_country_kind_sector_and_disabled(make_app):
    app = make_app()
    hosts = lambda **kw: {d["host"] for d in app.selected_domains("AR", **kw)}
    assert {"talento.manpower.com.ar", "randstad.com.ar", "empleo.adecco.com.ar"} <= hosts()
    assert "portalempleo.gob.ar" not in hosts()
    assert "portalempleo.gob.ar" in hosts(include_government=True)
    assert "talento.manpower.com.ar" not in hosts(include_agencies=False)
    assert "talento.manpower.com.mx" not in hosts()
    assert "getonbrd.com" in hosts(sector="technology")
    assert "getonbrd.com" not in hosts(sector="health")
    app.add_domain("trabajo.gob.ar", "AR")
    assert "trabajo.gob.ar" not in hosts()
    assert "trabajo.gob.ar" in hosts(include_government=True)
    d = next(d for d in app.list_domains() if d["host"] == "getonbrd.com")
    app.set_domain_enabled(d["id"], False)
    app._seed_domains()
    assert "getonbrd.com" not in hosts()


def test_technology_portals_are_searched_and_read_first_with_shared_limit(make_app):
    fc = FakeFirecrawlClient([
        ("https://bumeran.com.ar/general", "General", "AWS."),
        ("https://getonbrd.com/jobs/specialist", "Tecnología", "AWS.")])
    app = make_app(fc_client=fc)
    app.search("soporte", "CABA", "AR", ["web"], sector="technology", max_pages=1)
    assert fc.search_calls[0]["include_domains"] == ["getonbrd.com"]
    assert "bumeran.com.ar" in fc.search_calls[1]["include_domains"]
    assert fc.scrape_calls == ["https://getonbrd.com/jobs/specialist"]
    assert not any("gob.ar" in h for c in fc.search_calls for h in c["include_domains"])


def test_reuse_and_report_include_all_search_preferences(make_app):
    app = make_app()
    opts = dict(zones=["CABA"], sector="technology", strict_location=True)
    first = app.search("soporte", "Buenos Aires", "AR", ["web"], **opts)
    assert app.search("soporte", "Buenos Aires", "AR", ["web"], **opts)["reused"]
    for change in ({"include_government": True}, {"include_agencies": False}, {"sector": "health"},
                   {"include_location_in_query": False}, {"zones": ["Zona Oeste"]},
                   {"all_portals": True}, {"max_pages": 5}, {"prefer_specialists": False}):
        assert not app.search("soporte", "Buenos Aires", "AR", ["web"], **{**opts, **change})["reused"]
    app.add_domain("otra-consultora.com.ar", "AR", "agency")
    assert not app.search("soporte", "Buenos Aires", "AR", ["web"], **opts)["reused"]
    report = zipfile.ZipFile(io.BytesIO(app.export_search(first["search_id"])))
    options = json.loads(json.loads(report.read("resumen.json"))["search"]["options_json"])
    assert options["zones"] == ["CABA"] and options["strict_location"]
    assert options["sector"] == "technology" and not options["include_government"]


def test_estimate_accounts_for_multiple_locations_and_specialist_search(make_app):
    app = make_app()
    assert app.estimate(["linkedin", "web"], 15, locations=2, prefer_specialists=True) == {
        "brightdata": 50, "firecrawl": 54}
