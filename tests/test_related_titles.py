"""Puestos similares: SOC también busca Security Analyst, y filtro de vacantes sin relación."""
from lazarus import job_titles
from lazarus.models import RawJob
from tests.conftest import FakeBrightData, FakeRunner
from tests.test_public_sources import connect


def test_static_dictionary_expands_acronyms_without_ai():
    related = job_titles.static_related("SOC")
    assert "Security Analyst" in related and "Analista SOC" in related
    assert "SOC" not in related  # no repite el término buscado
    assert "Cloud Support" in job_titles.static_related("soporte cloud junior")
    assert job_titles.static_related("panadero") == []


def test_title_matching_ignores_level_and_translates_spanish():
    phrases = ["SOC", "Security Analyst"]
    assert job_titles.title_matches("Analista de Seguridad Sr", phrases)
    assert job_titles.title_matches("SOC Analyst N2", phrases)
    assert not job_titles.title_matches("Contador Público", phrases)
    assert job_titles.title_matches(None, phrases)  # sin título: se revisa igual
    assert job_titles.relevant("Backend Developer", "Stack: Python, AWS", "Python", ["Python"])
    assert not job_titles.relevant("Vendedor", "Atención al público", "Python", ["Python"])


def test_or_query():
    assert job_titles.or_query(["SOC", "Security Analyst"]) == 'SOC OR "Security Analyst"'
    assert job_titles.or_query(["devops"]) == "devops"


def test_ai_analysis_runs_once_per_term_and_is_cached(make_app):
    runner = FakeRunner()
    app = make_app(runner=runner)
    local = app.related_titles("SOC")
    assert not local["ai"] and "Security Analyst" in local["titles"] and not runner.calls
    first = app.related_titles("SOC", use_ai=True)
    assert first["ai"] and first["meaning"] and len(runner.calls) == 1
    assert "soc" not in [t.lower() for t in first["titles"]]
    again = app.related_titles("soc ", use_ai=True)
    assert again["titles"] == first["titles"] and len(runner.calls) == 1  # no vuelve a consultar


def test_search_uses_one_or_query_and_filters_unrelated_titles(make_app):
    jobs = {"linkedin": [
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/71", "Monitoreo SIEM.", title="Analista SOC N1",
               company="A", country="AR"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/72", "Turnos rotativos.", title="Security Analyst",
               company="B", country="AR"),
        RawJob("linkedin", "https://www.linkedin.com/jobs/view/73", "Liquidación de sueldos.", title="Contador",
               company="C", country="AR"),
    ]}
    bd = FakeBrightData(jobs)
    app = make_app(brightdata=bd)
    res = app.search("SOC", "", "AR", ["linkedin"], related_titles=["Security Analyst", "Analista SOC"],
                     title_filter=True)
    assert len(bd.calls) == 1  # una sola consulta: no multiplica el consumo
    assert bd.calls[0][1] == 'SOC OR "Security Analyst" OR "Analista SOC"'
    r = res["results"]["linkedin"]
    assert r["found"] == 2 and r["diag"]["off_topic"] == 1
    assert app.pending_count(res["search_id"]) == 2  # el contador no llega a Claude


def test_direct_sources_match_any_related_title(make_app):
    app = make_app()
    connect(app)  # las respuestas de prueba publican «Python developer»
    with app.log.run("search") as run:
        assert not app.public_sources.search("remotive", "Golang", "", "AR", run)[0]
        jobs = app.public_sources.search("remotive", "Golang", "", "AR", run, related=["Python developer"])[0]
    assert len(jobs) == 1
