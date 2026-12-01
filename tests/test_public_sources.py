"""APIs/feeds públicos con respuestas pequeñas y sin llamadas de red en la suite."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from lazarus import normalize
from lazarus.models import SourceError
from lazarus.sources.public_sources import GETONBRD_FEED, SOURCES, PublicSources, eligibility, keyword_matches
from tests.conftest import CV_TEXT, make_docx


def responses():
    today = datetime.now(timezone.utc).isoformat()
    rss = lambda host, title, location="Argentina": f'''<rss><channel><item>
        <title>{title}</title><link>https://{host}/python-acme</link><region>{location}</region>
        <pubDate>{today}</pubDate><description><![CDATA[<p>Location: {location}</p><p>Python AWS Linux developer.</p>]]></description>
        </item></channel></rss>'''
    return {
        "getonbrd": {"data": [{"id": "python-acme", "attributes": {"title": "Python developer",
            "company": {"data": {"attributes": {"name": "Acme"}}}, "description": "Python AWS Linux.",
            "countries": ["Argentina"], "remote": True, "remote_modality": "remote", "published_at": today,
            "location_cities": {"data": []}}}]},
        "getonbrd_feed": '''<source><job><referencenumber>python-acme</referencenumber>
            <url>https://www.getonbrd.com/empleos/python-acme</url><expire>01/01/2030</expire></job></source>''',
        "himalayas": {"jobs": [{"guid": "https://himalayas.app/companies/acme/jobs/python", "title": "Python developer",
            "companyName": "Acme", "description": "Python AWS Linux.", "locationRestrictions": ["Argentina"],
            "employmentType": "Part Time", "pubDate": today}]},
        "remoteok": [{"legal": "Source attribution required"}, {"url": "https://remoteok.com/remote-jobs/python-acme",
            "position": "Python developer", "company": "Acme", "description": "Python AWS Linux.", "location": "LATAM", "date": today}],
        "remotive": {"jobs": [{"url": "https://remotive.com/remote-jobs/python-acme", "title": "Python developer",
            "company_name": "Acme", "description": "Python AWS Linux.", "candidate_required_location": "Worldwide", "publication_date": today}]},
        "jobicy": {"jobs": [{"url": "https://jobicy.com/jobs/123-python-acme", "jobTitle": "Python developer",
            "companyName": "Acme", "jobDescription": "Python AWS Linux.", "jobGeo": "LATAM", "jobType": ["Full-Time"], "pubDate": today}]},
        "wwr": rss("weworkremotely.com", "Acme: Python developer"),
        "wwr_programming": rss("weworkremotely.com", "Acme: Python developer"),
        "frontend": rss("www.remotefrontendjobs.com", "Python developer at Acme"),
        "backend": rss("www.remotebackendjobs.com", "Python developer at Acme"),
        "java": rss("www.remotejavajobs.com", "Python developer at Acme"),
    }


def connect(app, data=None):
    data = data or responses()
    requests = []

    def handler(request):
        requests.append(request)
        source = ("getonbrd_feed" if str(request.url).split("?")[0] == GETONBRD_FEED else
                  next(k for k, spec in SOURCES.items() if str(request.url).split("?")[0] == spec.url))
        payload = data[source]
        if isinstance(payload, int):
            return httpx.Response(payload)
        if isinstance(payload, str):
            return httpx.Response(200, text=payload, headers={"Content-Type": "application/rss+xml"})
        return httpx.Response(200, json=payload)

    app.public_sources = PublicSources(app.db, httpx.Client(transport=httpx.MockTransport(handler)))
    return requests


@pytest.mark.parametrize("source", list(SOURCES))
def test_each_source_maps_original_links_and_uses_cache(make_app, source):
    app = make_app()
    requests = connect(app)
    with app.log.run("search") as run:
        jobs, units, diag = app.public_sources.search(source, "Python", "", "AR", run, modalities=["remote"])
        assert len(jobs) == 1 and units == 0
        assert jobs[0].source == f"api:{source}"
        assert jobs[0].company == "Acme" and "Python" in jobs[0].description
        assert jobs[0].raw["_lazarus"]["modality"] == "remote"
        if source.startswith("wwr") or source in {"frontend", "backend", "java", "himalayas", "getonbrd"}:
            assert jobs[0].country == "AR"
        before = len(requests)
        again = app.public_sources.search(source, "Python", "", "AR", run, modalities=["remote"])
        assert again[2]["cached"] and len(requests) == before
    if source == "getonbrd":
        params = dict(requests[0].url.params)
        assert params["country_code"] == "ar"
        assert "remote" not in params  # La API rechaza combinar ambos filtros.
        assert json.loads(params["expand"]) == ["company", "location_cities"]
        assert requests[1].url == GETONBRD_FEED
    if source == "himalayas":
        assert requests[0].url.params["country"] == "AR"


@pytest.mark.parametrize("country,location,expected", [
    ("AR", "US Only", "excluded"), ("AR", "Anywhere in the US", "excluded"),
    ("AR", "LATAM", "region"), ("MX", "Latin America", "region"),
    ("MX", "South America", "excluded"), ("AR", "South America", "region"),
    ("AR", "Europe", "excluded"), ("AR", "Pakistan", "excluded"),
    ("AR", "Indonesia", "excluded"),
    ("AR", "Worldwide", "worldwide"), ("AR", "Worldwide except Argentina", "excluded"),
    ("AR", "Worldwide (US only)", "excluded"), ("AR", "Anywhere in the World", "worldwide"),
    ("AR", "Remote", "unknown"), ("AR", None, "unknown"), ("", "US Only", "unknown"),
])
def test_remote_country_eligibility(country, location, expected):
    assert eligibility(country, location) == expected


def test_keyword_search_distinguishes_technologies_and_handles_common_spanish():
    assert keyword_matches("arquitecto cloud", "Cloud architect for AWS")
    assert keyword_matches("soporte", "Technical support engineer")
    assert not keyword_matches("java", "JavaScript engineer")
    assert not keyword_matches("C++", "C# developer")
    assert keyword_matches("C++", "C++ developer")


def test_remotive_reuses_one_feed_for_different_queries_and_enforces_limit(make_app):
    app = make_app()
    data = responses()
    record = data["remotive"]["jobs"][0]
    data["remotive"]["jobs"] = [{**record, "url": f"https://remotive.com/remote-jobs/python-{i}"} for i in range(6)]
    requests = connect(app, data)
    with app.log.run("search") as run:
        assert len(app.public_sources.search("remotive", "Python", "", "AR", run, limit=2)[0]) == 2
        assert not app.public_sources.search("remotive", "Java", "", "AR", run)[0]
    assert len(requests) == 1
    # La caché sobrevive a una nueva instancia del conector y no se saltea al forzar otra búsqueda.
    app.public_sources = PublicSources(app.db, httpx.Client(transport=httpx.MockTransport(
        lambda request: pytest.fail("La caché debería evitar esta llamada"))))
    app.search("Python", "", "AR", ["remotive"], remote=True, force=True)


def test_public_sources_do_not_send_cv_or_charge_scraping_services(make_app):
    app = make_app()
    requests = connect(app)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("Python", "", "AR", ["himalayas"], remote=True)["search_id"]
    app.analyze(sid)
    ranking = app.ranking(sid)
    assert len(ranking) == 1
    assert ranking[0]["modality"] == "remote" and ranking[0]["analysis_country"] == "AR"
    assert ranking[0]["employment_type"] == "part_time"
    assert "SECRETO_CV_MARCADOR" not in str([str(r.url) for r in requests])
    assert not app.db.query("SELECT * FROM usage_log")
    assert not app.brightdata.calls


def test_pure_onsite_search_skips_remote_sources_and_includes_compatible_portals(make_app):
    app = make_app()
    requests = connect(app)
    result = app.search("Python", "CABA", "AR", ["remoteok"], modalities=["onsite"], strict_location=True)
    assert result["results"]["remoteok"]["status"] == "skipped" and not requests
    assert not app.source_status(["remote"], "health")["frontend"]["ok"]
    assert app.source_status(["onsite"], "technology")["getonbrd"]["ok"]


def test_overlapping_rss_feeds_are_deduplicated(make_app):
    app = make_app()
    connect(app)
    app.search("Python", "", "AR", ["wwr", "wwr_programming"], remote=True)
    assert len(app.db.query("SELECT * FROM job")) == 1
    assert not normalize.is_brightdata("api:wwr")


def test_one_failed_api_does_not_stop_other_sources(make_app):
    app = make_app()
    data = responses()
    data["remoteok"] = 429
    connect(app, data)
    result = app.search("Python", "", "AR", ["remoteok", "himalayas"], remote=True)
    assert result["results"]["remoteok"]["status"] == "error"
    assert result["results"]["himalayas"]["found"] == 1


def test_unknown_location_remains_unknown_after_ai_analysis(make_app):
    app = make_app()
    data = responses()
    data["himalayas"]["jobs"][0]["locationRestrictions"] = None
    connect(app, data)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("Python", "", "AR", ["himalayas"], remote=True)["search_id"]
    app.analyze(sid)
    row = app.ranking(sid)[0]
    assert row["analysis_country"] is None and row["country"] is None
    assert row["location_unconfirmed"]


def test_refresh_updates_public_job_and_expiry_hides_old_matches(make_app):
    app = make_app()
    connect(app)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    sid = app.search("Python", "", "AR", ["himalayas"], remote=True)["search_id"]
    app.analyze(sid)
    job = app.public_sources._json_jobs("himalayas", responses()["himalayas"])[0]
    job.description += " Terraform."
    jid, is_new = normalize.insert_job(app.db, job)
    assert not is_new and app.pending_count(sid) == 1
    app.analyze(sid)
    row = app.db.one("SELECT raw_json FROM job WHERE id = ?", (jid,))
    raw = json.loads(row["raw_json"])
    raw["_lazarus"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    app.db.execute("UPDATE job SET raw_json = ? WHERE id = ?", (json.dumps(raw), jid))
    assert not app.ranking(sid)
    assert app.ranking(sid, include_closed=True)[0]["closed"]


def test_xml_entities_and_external_links_are_rejected(make_app):
    app = make_app()
    data = responses()
    data["frontend"] = '<!DOCTYPE rss [<!ENTITY bad SYSTEM "file:///etc/passwd">]><rss/>'
    connect(app, data)
    with app.log.run("search") as run, pytest.raises(SourceError, match="XML"):
        app.public_sources.search("frontend", "Python", "", "AR", run)
    data = responses()
    data["himalayas"]["jobs"][0]["guid"] = "javascript:alert(1)"
    connect(app, data)
    with app.log.run("search") as run:
        assert not app.public_sources.search("himalayas", "Python", "", "AR", run)[0]
