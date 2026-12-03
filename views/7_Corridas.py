import altair as alt
import pandas as pd
import streamlit as st

from lazarus.db import fmt_local
from lazarus.ui import BAD, BRAND, RUN_KINDS, RUN_STATUS, page, section, stats

app = page("Actividad y diagnóstico", "Registro de todo lo que hizo Lazarus. Sirve para entender un error o pedir ayuda.")

tab_hist, tab_det, tab_perf = st.tabs([":material/history: Historial", ":material/search: Detalle de una acción", ":material/speed: Rendimiento"])

with tab_hist:
    c1, c2 = st.columns(2)
    kind = c1.selectbox("Tipo", [None, *RUN_KINDS], format_func=lambda k: RUN_KINDS.get(k, "Todas"))
    status = c2.selectbox("Resultado", [None, *RUN_STATUS], format_func=lambda s: RUN_STATUS.get(s, "Todos"))
    runs = app.runs(kind=kind, status=status)
    if runs:
        df = pd.DataFrame(runs)
        view = pd.DataFrame({
            "Fecha": df["started_at"].map(lambda t: fmt_local(t, "%Y-%m-%d %H:%M:%S")),
            "Acción": df["kind"].map(lambda k: RUN_KINDS.get(k, k)),
            "Resultado": df["status"].map(lambda s: RUN_STATUS.get(s, s)),
            "Duración (s)": (df["duration_ms"].fillna(0) / 1000).round(1),
            "Código de referencia": df["run_id"].str[:8],
            "Error": df["error"].fillna(""),
        })
        st.dataframe(view, hide_index=True, use_container_width=True)
    else:
        st.info("Todavía no hay actividad.")

with tab_det:
    runs = app.runs(limit=300)
    if not runs:
        st.info("Todavía no hay actividad.")
    else:
        q = st.text_input("Código de referencia", st.session_state.get("selected_run", "")[:8])
        matches = [r for r in runs if r["run_id"].startswith(q.strip())] if q.strip() else runs
        if not matches:
            st.warning("No encuentro ese código.")
            st.stop()
        labels = {r["run_id"]: f"{r['run_id'][:8]} · {RUN_KINDS.get(r['kind'], r['kind'])} · {RUN_STATUS.get(r['status'], r['status'])} · {fmt_local(r['started_at'], '%Y-%m-%d %H:%M:%S')}" for r in matches}
        rid = st.selectbox("Acción", list(labels), format_func=labels.get)
        run = next(r for r in matches if r["run_id"] == rid)
        stats([("Resultado", RUN_STATUS.get(run["status"], run["status"])),
               ("Duración", f"{(run['duration_ms'] or 0) / 1000:.1f} s"), ("Acción", RUN_KINDS.get(run["kind"], run["kind"]))])
        if run["error"]:
            st.error(run["error"])
        st.caption(f"Datos de la acción: {run['params_json']}")
        steps = app.run_steps(rid)
        if steps:
            sd = pd.DataFrame(steps)
            sd["start"] = pd.to_datetime(sd["started_at"])
            sd["end"] = sd["start"] + pd.to_timedelta(sd["duration_ms"], unit="ms")
            st.altair_chart(alt.Chart(sd).mark_bar().encode(
                x=alt.X("start:T", title="Inicio"), x2="end:T", y=alt.Y("name:N", title=None),
                color=alt.Color("status:N", scale=alt.Scale(domain=["ok", "error"], range=[BRAND, BAD]), legend=None),
                tooltip=["name", "status", "duration_ms", "error"]), use_container_width=True)
            for s in steps:
                with st.expander(f"{s['name']} · {s['duration_ms']} ms",
                                 icon=":material/cancel:" if s["status"] == "error" else ":material/check_circle:"):
                    if s["error"]:
                        st.error(s["error"])
                    st.json(s["data"])
        st.download_button("Descargar informe para soporte (ZIP)", app.export_run(rid), file_name=f"corrida_{rid[:8]}.zip", icon=":material/download:",
                           mime="application/zip")

with tab_perf:
    days = st.selectbox("Periodo", [1, 7, 30], index=1, format_func=lambda d: f"Últimos {d} días")
    perf = app.performance(days)
    if perf.empty:
        st.info("Todavía no hay datos.")
    else:
        st.dataframe(perf, use_container_width=True)
        st.caption("p50: duración típica (ms). p95: duración de los casos más lentos (ms).")
    cs = app.cache_stats(days)
    if cs["ratio"] is not None:
        stats([("Páginas reutilizadas sin costo", f"{cs['ratio']:.0%}", f"{cs['hits']} de {cs['hits'] + cs['scraped']} páginas")])
    searches = app.db.query(
        "SELECT r.run_id, r.started_at, u.service, SUM(u.units) AS units FROM run r JOIN usage_log u ON u.run_id = r.run_id"
        " WHERE r.kind = 'search' GROUP BY r.run_id, u.service ORDER BY r.started_at DESC LIMIT 40")
    if searches:
        section("Uso del plan por búsqueda", "data_usage")
        sdf = pd.DataFrame(searches).pivot_table(index=["started_at", "run_id"], columns="service", values="units", fill_value=0)
        st.dataframe(sdf, use_container_width=True)
