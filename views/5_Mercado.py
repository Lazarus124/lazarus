from datetime import datetime, timedelta, timezone

import altair as alt
import pandas as pd
import streamlit as st

from lazarus.db import fmt_local
from lazarus import metrics
from lazarus.ui import BRAND, MODALITY, SENIORITY, brand_chart, page, section, stats

app = page("Qué pide el mercado", "Lo que piden las ofertas de tus búsquedas. No representa todo el mercado.")

searches = app.searches()
c1, c2, c3 = st.columns(3)
countries = sorted({r["country"] for r in app.db.query("SELECT DISTINCT country FROM job_analysis WHERE country IS NOT NULL")})
country = c1.selectbox("País", [None, *countries], format_func=lambda c: c or "Todos")
slabels = {None: "Todas", **{s["id"]: f"{s['keyword']} · {fmt_local(s['created_at'], '%Y-%m-%d')}" for s in searches}}
sid = c2.selectbox("Búsqueda", list(slabels), format_func=slabels.get)
days = c3.selectbox("Periodo", [None, 7, 30, 90], format_func=lambda d: f"Últimos {d} días" if d else "Todo")
since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds") if days else None

df = metrics.load_frame(app.db, country=country, search_id=sid, since=since)
n = len(df)
if n == 0:
    st.info("No hay ofertas revisadas con estos filtros.", icon=":material/filter_alt_off:")
    st.stop()

cv = app.active_cv()
mine = set(cv["profile"].get("skills", [])) if cv else set()
g = metrics.gap(df, list(mine), app.cfg["metrics"]["gap_threshold"]) if cv else pd.DataFrame()
with_salary = int(df["salary_min"].notna().sum()) if "salary_min" in df else 0
stats([("Ofertas analizadas", n), ("Países", df["country"].nunique()),
       ("Con sueldo publicado", with_salary),
       ("Habilidades que te faltan", len(g) if cv else "—", "pedidas por 1 de cada 5 ofertas o más" if cv else "Sube tu CV")])
if n < app.cfg["metrics"]["min_salary_n"]:
    st.warning("Son pocas ofertas: toma estos datos con cautela.", icon=":material/warning:")

# ----------------------------------------------------------- habilidades
section("Habilidades más pedidas", "bar_chart")
c1, c2 = st.columns([2, 3], vertical_alignment="center")
kind = c1.segmented_control("Tipo", ["required", "nice"], default="required", label_visibility="collapsed",
                            format_func=lambda k: "Obligatorias" if k == "required" else "Deseables") or "required"
hide_mine = c2.toggle("Ocultar habilidades que ya tengo", disabled=not cv,
                      help="Quita de la lista las habilidades que muestra tu CV." if cv else "Sube tu CV en Mi CV.")
top = metrics.top_skills(df, kind, n=200 if hide_mine else 20)
if hide_mine:
    top = top[~top["skill"].isin(mine)].head(20)
if top.empty:
    st.success("Tu CV ya muestra todas estas habilidades.", icon=":material/check_circle:")
else:
    top = top.assign(tienes=top["skill"].isin(mine).map({True: "Ya la tienes", False: "Te falta"}))
    bars = alt.Chart(top).mark_bar(cornerRadiusEnd=4).encode(
        x=alt.X("porcentaje:Q", title="% de ofertas que la piden", scale=alt.Scale(domain=[0, 100])),
        y=alt.Y("skill:N", sort="-x", title=None, scale=alt.Scale(paddingInner=0.35)),
        color=alt.Color("tienes:N", scale=alt.Scale(domain=["Te falta", "Ya la tienes"], range=[BRAND, "#E8C2AC"]),
                        legend=alt.Legend(title=None) if cv else None),
        tooltip=[alt.Tooltip("skill", title="Habilidad"), alt.Tooltip("vacantes", title="Ofertas"),
                 alt.Tooltip("porcentaje", title="% de ofertas")])
    st.altair_chart(brand_chart(bars.properties(height=alt.Step(30))), use_container_width=True)

section("Lo que piden y tu CV no muestra", "playlist_add")
if not cv:
    st.info("Sube tu CV en **Mi CV** para ver esta comparación.", icon=":material/description:")
elif g.empty:
    st.success("Tu CV muestra todo lo que piden al menos 1 de cada 5 ofertas.", icon=":material/check_circle:")
else:
    st.dataframe(g, hide_index=True, use_container_width=True,
                 column_config={"skill": "Habilidad", "vacantes": "Ofertas",
                                "porcentaje": st.column_config.ProgressColumn("% de ofertas", min_value=0, max_value=100, format="%.0f%%")})
    if st.button("Armar un plan para aprenderlas", icon=":material/school:", type="primary"):
        st.switch_page("views/10_Tutor.py")


# ----------------------------------------------------------- distribución
def stacked(col: str, names: dict, title: str):
    d = metrics.distribution(df, col)
    if d.empty:
        return
    long = d.rename(columns=names).reset_index().melt(id_vars="country", var_name="valor", value_name="ofertas")
    long = long[long["ofertas"] > 0]
    chart = alt.Chart(long).mark_bar().encode(
        x=alt.X("ofertas:Q", stack="normalize", title=None, axis=alt.Axis(format="%")),
        y=alt.Y("country:N", title=None, scale=alt.Scale(paddingInner=0.3)), color=alt.Color("valor:N", title=None),
        tooltip=[alt.Tooltip("country", title="País"), alt.Tooltip("valor", title=title), "ofertas"])
    st.altair_chart(brand_chart(chart.properties(height=alt.Step(36))), use_container_width=True)


c1, c2 = st.columns(2)
with c1:
    section("Nivel de experiencia por país", "stairs")
    stacked("seniority", SENIORITY, "Nivel")
with c2:
    section("Modalidad por país", "home_work")
    stacked("modality", MODALITY, "Modalidad")

# ----------------------------------------------------------- sueldos
section("Sueldos publicados", "payments")
sal = metrics.salaries(df, app.cfg["metrics"]["min_salary_n"])
if sal.empty:
    st.info("Ninguna de estas ofertas publica sueldo.", icon=":material/money_off:")
else:
    st.dataframe(sal.replace({"periodo": {"month": "Mensual", "year": "Anual", "hour": "Por hora"}}),
                 hide_index=True, use_container_width=True,
                 column_config={"país": "País", "moneda": "Moneda", "periodo": "Periodo", "n": "Ofertas",
                                "p25": "Sueldo bajo", "mediana": "Sueldo típico", "p75": "Sueldo alto"})
    st.caption("Se usa el punto medio del rango de cada oferta, sin convertir monedas. "
               f"Con menos de {app.cfg['metrics']['min_salary_n']} ofertas no se calcula (\"{metrics.INSUFFICIENT}\").")
