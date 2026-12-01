"""Regresiones de Indeed sin país y consultas lentas aceptadas por Glassdoor."""
import json

import httpx
import pytest

from lazarus.models import SourceError
from lazarus.sources.brightdata_source import BrightDataSource
from lazarus.worker import Worker
from tests.conftest import CV_TEXT, make_docx


def test_indeed_requires_country_before_any_http_request(cfg, make_app):
    requests = []

    def handler(request):
        requests.append(request)
        raise AssertionError("No debe enviar una búsqueda sin país")

    source = BrightDataSource("bd-test", cfg["brightdata"], client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(SourceError, match="país concreto"):
        source.build_input("indeed", "architect", "", "")
    assert requests == []
    app = make_app(brightdata=source)
    result = app.search("architect", "", "", ["indeed"], remote=True)
    assert result["results"]["indeed"]["status"] == "skipped"
    assert "país concreto" in result["results"]["indeed"]["message"]
    assert requests == []


def test_indeed_includes_country_even_with_old_input_template(cfg):
    cfg["brightdata"]["inputs"]["indeed"] = {"keyword_search": "{keyword}", "location": "{location}"}
    source = BrightDataSource("bd-test", cfg["brightdata"])
    body = source.build_input("indeed", "architect", "", " mx ")
    assert body["country"] == "MX" and body["location"] == "Mexico"


def _slow_glassdoor(make_app, cfg):
    state = {"ready": False, "failed": False, "requests": []}

    def handler(request):
        state["requests"].append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(200, json={"snapshot_id": "sd_test_pending"})
        if "/progress/" in request.url.path:
            return httpx.Response(200, json={"status": "failed" if state["failed"] else "ready" if state["ready"] else "running"})
        return httpx.Response(200, json=[{"url": "https://glassdoor.com/job-listing/test",
            "job_title": "Cloud Support", "company_name": "Acme", "job_overview": "Soporte AWS Remoto.", "country": "MX"}])

    cfg["brightdata"]["poll_timeout_s"] = -1  # Vence en la primera consulta sin esperar en las pruebas.
    source = BrightDataSource("bd-test", cfg["brightdata"],
        client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda seconds: None)
    app = make_app(brightdata=source)
    return app, state, source


def test_timeout_keeps_snapshot_and_resume_never_triggers_again(make_app, cfg):
    app, state, source = _slow_glassdoor(make_app, cfg)
    app.upload_cv("cv.docx", make_docx(CV_TEXT))
    result = app.search("architect", "", "MX", ["glassdoor"], remote=True)
    sid = result["search_id"]
    assert result["results"]["glassdoor"]["status"] == "pending"
    assert app.pending_sources(sid) == ["glassdoor"]
    assert app.pending_searches()[0]["id"] == sid
    assert len(app.db.query("SELECT * FROM usage_log")) == 0
    # Aun si se cierra la app, la referencia de la consulta queda en SQLite.
    reopened = make_app(brightdata=source)
    assert reopened.pending_sources(sid) == ["glassdoor"]
    again = reopened.search("architect", "", "MX", ["glassdoor"], remote=True)
    assert again["reused"] and again["results"]["glassdoor"]["status"] == "pending"
    still_waiting = reopened.resume_search_source(sid, "glassdoor")
    assert still_waiting["results"]["glassdoor"]["status"] == "pending"
    state["ready"] = True
    worker = Worker(reopened)
    task_id = worker.submit_resume(sid, "glassdoor")
    worker.wait()
    task = worker.get(task_id)
    assert task.status == "done", task.error
    assert task.search_id == sid and task.results["glassdoor"]["found"] == 1
    assert reopened.pending_sources(sid) == []
    assert len(reopened.ranking(sid)) == 1
    assert reopened.ranking(sid)[0]["reasons"]
    assert len(reopened.db.query("SELECT * FROM search")) == 1
    assert len([request for request in state["requests"] if request[0] == "POST"]) == 1
    assert sum(row["units"] for row in reopened.db.query("SELECT units FROM usage_log")) == 1
    # Recuperar otra vez es inocuo y no vuelve a contabilizar los mismos resultados.
    reopened.resume_search_source(sid, "glassdoor")
    assert sum(row["units"] for row in reopened.db.query("SELECT units FROM usage_log")) == 1


def test_worker_deduplicates_recovery_requests(make_app):
    worker = Worker(make_app())
    worker.q.put = lambda task: None
    first = worker.submit_resume(7, "glassdoor")
    assert worker.submit_resume(7, "glassdoor") == first
    assert worker.submit_resume(8, "glassdoor") != first


def test_terminal_provider_failure_is_not_left_pending(make_app, cfg):
    app, state, source = _slow_glassdoor(make_app, cfg)
    sid = app.search("architect", "", "MX", ["glassdoor"], remote=True)["search_id"]
    state["failed"] = True
    result = app.resume_search_source(sid, "glassdoor")
    assert result["results"]["glassdoor"]["status"] == "error"
    assert "nueva búsqueda" in result["results"]["glassdoor"]["message"]
    assert app.pending_sources(sid) == []
    assert len([r for r in state["requests"] if r[0] == "POST"]) == 1


def test_indeed_sends_valid_country_to_provider(cfg, make_app):
    bodies = []

    def handler(request):
        if request.method == "POST":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"snapshot_id": "sd_indeed"})
        if "/progress/" in request.url.path:
            return httpx.Response(200, json={"status": "ready"})
        return httpx.Response(200, json=[])

    source = BrightDataSource("bd-test", cfg["brightdata"], client=httpx.Client(transport=httpx.MockTransport(handler)))
    app = make_app(brightdata=source)
    result = app.search("architect", "", "AR", ["indeed"], remote=True)
    assert result["results"]["indeed"]["status"] == "ok"
    assert bodies[0][0]["country"] == "AR"
    assert bodies[0][0]["domain"] == "ar.indeed.com"
