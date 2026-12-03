import json
import pandas as pd
import streamlit as st

from lazarus.services import SOURCE_LABELS
from lazarus.documents import cv_to_docx
from lazarus.ui import (FRESHNESS, LEVEL_LABELS, MODALITY, SENIORITY, TRACK_LABELS, actions, age_label, ask_retry, chips,
                        open_folder, page, render_research, section, show_error, stats, task_box, tracking_buttons,
                        watch_tasks)

app = page("Vacantes recomendadas", "Las posiciones de tus búsquedas, ordenadas por afinidad con tu CV.")


def where(source: str) -> str:
    return source.split(":", 1)[1] if source.startswith("web:") else SOURCE_LABELS.get(source, source)


if not app.active_cv():
    st.info("Sube tu CV en **Mi CV** para ver qué posiciones te convienen.", icon=":material/description:")
    st.stop()

if app.get_setting(f"cv_affinity_pending.{app.active_cv()['id']}") == "1":
    st.info("Guardaste cambios en tu perfil. Para actualizar estos puntajes, usa «Recalcular afinidad» en Mi CV.")

searches = app.searches()
if not searches:
    st.info("Todavía no buscaste empleo. Empieza en **Buscar empleo**.", icon=":material/search:")
    st.stop()

def _work_label(s: dict) -> str:
    names = {"remote": "remoto", "hybrid": "híbrido", "onsite": "presencial"}
    parts = [names[m] for m in json.loads(s.get("modalities") or "[]")] + (["part time"] if s.get("part_time") else [])
    return (" · " + ", ".join(parts)) if parts else ""


labels = {s["id"]: f"{s['keyword']}{_work_label(s)}{' · ' + SENIORITY.get(s['level'], '') if s.get('level') else ''} · {s['location'] or ''} {s['country'] or ''} · {s['jobs']} ofertas · {s['created_at'][8:10]}/{s['created_at'][5:7]} {s['created_at'][11:16]}"
          for s in searches}
labels = {None: "Todas las búsquedas", **labels}
default = st.session_state.get("search_id", searches[0]["id"])
keys = list(labels)
top_l, top_r = st.columns([4, 1], vertical_alignment="bottom")
sid = top_l.selectbox("Búsqueda", keys, index=keys.index(default) if default in keys else 1, format_func=labels.get)

@st.fragment(run_every=3)
def review_status(search_id: int) -> None:
    """Revisa en segundo plano las ofertas nuevas. Al terminar, actualiza la página."""
    t = app.worker.for_search(search_id)
    if t and t.active:
        st.info(f"{t.stage}: {t.done} de {t.total}. La lista se actualiza sola." if t.total
                else f"{t.stage}... La lista se actualiza sola.")
        st.session_state[f"was_active_{search_id}"] = True
    elif st.session_state.pop(f"was_active_{search_id}", False):
        st.rerun(scope="app")
    elif t and t.status == "error":
        st.error(f"{t.stage}: {t.error}")


if sid:
    pending = app.db.one(
        "SELECT COUNT(*) AS n FROM job j JOIN search_result sr ON sr.job_id = j.id"
        " WHERE sr.search_id = ? AND j.duplicate_of IS NULL AND j.analysis_status = 'pending'", (sid,))["n"]
    if pending:
        app.worker.submit_analysis(sid)  # no duplica si ya hay una revisión en curso
    review_status(sid)
    failed = app.pending_count(sid) - pending
    if failed and not (app.worker.for_search(sid) and app.worker.for_search(sid).active):
        if st.button(f"Reintentar {failed} ofertas que no se pudieron revisar", icon=":material/refresh:"):
            ask_retry("analysis", search_id=sid)  # avisa el consumo estimado antes de reintentar
            st.rerun()

search = next((s for s in searches if s["id"] == sid), None)
if sid:
    top_r.download_button("Informe", app.export_search(sid), icon=":material/download:", use_container_width=True,
                          file_name=f"lazarus_busqueda_{sid}.zip", mime="application/zip",
                          help="Descarga un informe de esta búsqueda para soporte: qué se buscó, en qué fuentes, qué llegó y los errores.")
import json

from lazarus.normalize import FRESHNESS_DAYS

s_mod = json.loads((search or {}).get("modalities") or "[]")
WORK = {"remote": "Remoto", "hybrid": "Híbrido", "onsite": "Presencial"}
with st.expander("Filtros", icon=":material/tune:"):
    min_score = st.slider("Afinidad mínima", 0, 100, 0, 5, help="Qué tan bien encaja la posición con tu CV, de 0 a 100.")
    c1, c2 = st.columns(2)
    mods = c1.multiselect("Modalidad", list(WORK), default=s_mod, format_func=WORK.get, key=f"mods_{sid}",
                          placeholder="Todas")
    pt = c2.toggle("Solo part time", value=bool((search or {}).get("part_time")), key=f"pt_{sid}")
    unknown_mod = c2.toggle("Incluir posiciones sin dato de modalidad o jornada", value=True, key=f"um_{sid}",
                            disabled=not (mods or pt))
    c1, c2 = st.columns(2)
    fresh_default = (search or {}).get("freshness")
    fresh = c1.selectbox("Publicadas", list(FRESHNESS), index=list(FRESHNESS).index(fresh_default),
                         format_func=FRESHNESS.get, key=f"fresh_{sid}")
    undated = c2.toggle("Incluir posiciones sin fecha de publicación", value=True, disabled=fresh is None,
                        help="Algunos portales no muestran la fecha.")
    others, my_level = True, None
    c1, c2 = st.columns(2)
    if search and search["country"]:
        others = c1.toggle(f"Mostrar también ofertas de otros países (la búsqueda es para {search['country']})",
                           value=s_mod == ["remote"], help="En búsquedas solo remotas se muestran por defecto.")
    if search and search.get("level"):
        my_level = c2.toggle(f"Solo posiciones para mi nivel ({LEVEL_LABELS.get(search['level'], search['level'])})",
                             value=True, help="Oculta las posiciones de un nivel superior o que piden más años de "
                                              "experiencia que tu CV.")
    c1, c2 = st.columns(2)
    show_closed = c1.toggle("Incluir posiciones cerradas", value=False,
                            help="Las que ya no reciben postulaciones (según la página o una verificación).")
    show_hidden = c2.toggle("Mostrar las que marqué como «No me gusta», ocultas o eliminadas", value=False,
                            help="Para recuperar una vacante eliminada, selecciónala en la tabla y usa «Restaurar».")
rows = app.ranking(sid, other_countries=others, my_level_only=my_level,
                   max_age_days=FRESHNESS_DAYS.get(fresh), include_undated=undated,
                   include_closed=show_closed, include_hidden=show_hidden,
                   modalities=mods or [], part_time_only=pt, include_unknown_modality=unknown_mod)
rows = [r for r in rows if r["score"] >= min_score]

# ---------------------------------------------------------------- resumen
ov = app.search_overview(sid, rows)
with st.container(border=True):
    scope = "en esta búsqueda" if sid else "en todas tus búsquedas"
    if ov["found"]:
        st.markdown(f"#### Sobre un total de **{ov['found']} vacantes encontradas** {scope}, tu perfil tiene "
                    f"afinidad con **{ov['affinity']}**")
    stats([("Encontradas", ov["found"]), ("Revisadas", ov["reviewed"]), ("Se muestran", ov["shown"]),
           (f"Con afinidad (≥ {ov['threshold']})", ov["affinity"])])
    detail = [f"{ov['not_job']} no eran ofertas" if ov["not_job"] else "",
              f"{ov['duplicates']} repetidas en varios portales" if ov["duplicates"] else "",
              f"{ov['pending'] + ov['failed']} sin revisar todavía" if ov["pending"] + ov["failed"] else "",
              f"{ov['reviewed'] - ov['shown']} ocultas por tus filtros o marcas" if ov["reviewed"] > ov["shown"] else "",
              f"{ov['discarded']} eliminadas por ti" if ov["discarded"] else ""]
    detail = [d for d in detail if d]
    if detail:
        st.caption("Del total: " + " · ".join(detail) + ". «Afinidad» = qué tanto encaja la vacante con tu CV, de 0 a 100.")

if ov["reviewed"] and not ov["affinity"]:
    with st.container(border=True):
        st.markdown("#### :material/lightbulb: Tu perfil todavía no tiene afinidad con estas vacantes")
        best = f" La mejor coincidencia llega a {ov['best']} puntos." if ov["best"] is not None else ""
        st.write("Ninguna vacante revisada alcanza el puntaje de afinidad." + best + " Trabajar sobre tu CV y tu "
                 "perfil suele mejorar mucho las coincidencias:")
        tips = ["Agrega a **Mi CV** las herramientas y tecnologías que ya usaste, con el mismo nombre que usan las "
                "vacantes (por ejemplo, «SIEM», «AWS», «Active Directory»).",
                "Revisa el **nivel de experiencia** del perfil: si es más alto o más bajo que el real, baja la afinidad.",
                "Si buscas un puesto nuevo para ti, arma un plan de estudio con el **Tutor Lazarus**."]
        if ov["top_missing"]:
            tips.insert(0, "Estas vacantes piden a menudo: " + chips(ov["top_missing"], "red") +
                        ". Si alguna la manejas, súmala a tu CV; si no, es lo primero para estudiar.")
        st.markdown("\n".join(f"- {t}" for t in tips))
        row = actions()
        if row.button("Mejorar mi CV", type="primary", icon=":material/description:"):
            st.switch_page("views/1_CV.py")
        if row.button("Ver qué pide el mercado", icon=":material/insights:"):
            st.switch_page("views/5_Mercado.py")
        if row.button("Plan de estudio con el Tutor", icon=":material/school:"):
            st.switch_page("views/10_Tutor.py")

if not rows:
    st.info("No hay posiciones para mostrar con estos filtros.", icon=":material/filter_alt_off:")
    st.stop()

table = pd.DataFrame([{
    "Afinidad": r["score"], "Puesto": r["title"], "Empresa": r["company"], "Ubicación": r["location"] or r["country"],
    "Modalidad": MODALITY.get(r["modality"], "Sin dato") + (" · Part time" if r.get("employment_type") == "part_time" else ""),
    "Nivel": SENIORITY.get(r["seniority"], "Sin dato"),
    "Publicada": age_label(r.get("posted_on")),
    "Estado": " · ".join(x for x in ("Cerrada" if r.get("closed") else "", TRACK_LABELS.get(r.get("tracking"), "")) if x),
    "Enlace": r["url"],
    "Portal": where(r["source"]),
} for r in rows])
st.caption(f"{len(rows)} posiciones · marca la casilla de la izquierda para elegir vacantes y eliminarlas de tus búsquedas")
picked = st.dataframe(table, hide_index=True, use_container_width=True, on_select="rerun",
                      selection_mode="multi-row", key=f"table_{sid}",
                      column_config={"Afinidad": st.column_config.ProgressColumn("Afinidad", min_value=0, max_value=100, format="%d", width="small"),
                                     "Puesto": st.column_config.TextColumn(width="medium"),
                                     "Enlace": st.column_config.LinkColumn("Posición", display_text="Abrir", width="small")})
selected = [rows[i] for i in (picked.selection.rows if picked else []) if i < len(rows)]


@st.dialog("Eliminar vacantes")
def confirm_discard(items: list[dict]) -> None:
    st.write(f"Se eliminan **{len(items)} vacantes** de tus búsquedas. No se vuelven a mostrar ni a revisar con "
             "Claude, aunque una búsqueda nueva las encuentre otra vez (en el mismo portal o en otro).")
    st.caption("Puedes recuperarlas con el filtro «Mostrar las que marqué como No me gusta u ocultas».")
    st.markdown("\n".join(f"- {r['title']} · {r['company'] or '—'}" for r in items[:10]) +
                (f"\n- y {len(items) - 10} más" if len(items) > 10 else ""))
    row = actions()
    if row.button("Eliminar", type="primary", icon=":material/delete:"):
        app.discard_jobs([r["job_id"] for r in items])
        st.session_state.pop(f"table_{sid}", None)
        st.rerun()
    if row.button("Cancelar"):
        st.rerun()


if selected:
    to_delete = [r for r in selected if r.get("tracking") != "eliminada"]
    to_restore = [r for r in selected if r.get("tracking") == "eliminada"]
    row = actions()
    if to_delete and row.button(f"Eliminar {len(to_delete)} seleccionadas", type="primary", icon=":material/delete:"):
        confirm_discard(to_delete)
    if to_restore and row.button(f"Restaurar {len(to_restore)} eliminadas", icon=":material/restore_from_trash:"):
        app.restore_jobs([r["job_id"] for r in to_restore])
        st.session_state.pop(f"table_{sid}", None)
        st.rerun()

section("Por qué te recomendamos cada posición", "lightbulb")
watch_tasks(app, [k for r in rows[:30] for k in (f"company:{r['job_id']}", f"cv:{r['job_id']}", f"verify:{r['job_id']}")])

for r in rows[:30]:
    b = r["breakdown"]
    jid = r["job_id"]
    flag = " · Cerrada" if r.get("closed") else ""
    with st.expander(f"**{r['score']}** · {r['title']} · {r['company'] or '—'}{flag}",
                     icon=":material/star:" if r.get("tracking") == "favorito" else ":material/work:"):
        st.caption(" · ".join(x for x in (r["location"] or r["country"], MODALITY.get(r["modality"], ""),
                                          age_label(r.get("posted_on")), f"Publicada en {where(r['source'])}") if x))
        if r["source"].startswith("api:"):
            st.markdown(f"Fuente: [{where(r['source'])}]({r['url']})")
            if r.get("location_unconfirmed"):
                st.caption("El portal no confirma los países habilitados. Verifica la ubicación en la publicación original.")
        stats([("Requisitos", f"{b['required']:.0f} de 60"), ("Deseables", f"{b['nice']:.0f} de 15"),
               ("Nivel de experiencia", f"{b['seniority']} de 15"), ("Ubicación", f"{b['location']} de 10")])
        if not b.get("required_listed"):
            st.caption("La posición no detalla requisitos: se usó un valor medio.")
        st.markdown("**Cumples:** " + chips(b["skills_matched"], "green"))
        st.markdown("**Te falta:** " + chips(b["skills_missing_required"], "red"))
        if r["reasons"]:
            st.markdown("**Por qué te conviene**\n" + "\n".join(f"- {x}" for x in r["reasons"]["reasons"]))
            if r["reasons"]["risks"]:
                st.markdown("**A tener en cuenta**\n" + "\n".join(f"- {x}" for x in r["reasons"]["risks"]))
        elif st.button("Explicar por qué", key=f"exp{r['match_id']}", icon=":material/auto_awesome:"):
            try:
                app.explain([r["match_id"]])
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                show_error(exc, "No se pudo generar la explicación")

        tracking_buttons(app, jid, r.get("tracking"), key=str(jid))
        saved = st.session_state.get(f"saved_{jid}")
        if saved:
            st.success("Guardé una copia para esta postulación:\n" + "\n".join(f"- {f}" for f in saved))
            if st.button("Abrir la carpeta de aplicaciones", key=f"open_{jid}"):
                open_folder(app.applications_dir())
        v1, v2 = st.columns([1, 3], vertical_alignment="center")
        if v1.button("Verificar si sigue abierta", key=f"ver_{jid}", icon=":material/fact_check:"):
            app.worker.submit_call("Verificando posición", f"verify:{jid}", app.verify_open, jid)
            st.rerun()
        vt = app.worker.latest_for_key(f"verify:{jid}")
        if vt and vt.active:
            v2.info("Verificando...")
        elif vt and vt.status == "done":
            (v2.warning if vt.result["closed"] else v2.success)(vt.result["reason"])
        elif vt and vt.status == "error":
            v2.error(vt.error)
        elif r.get("closed"):
            v2.warning("Esta posición parece cerrada.")

        st.markdown("#### Siguiente paso")
        row = actions()
        row.link_button("Ver la posición y postularme", r["url"], type="primary", icon=":material/open_in_new:")
        cv_busy = (t := app.worker.latest_for_key(f"cv:{jid}")) is not None and t.active
        cv_label = "Volver a preparar el CV" if app.get_tailored_cv(jid) else "CV para esta posición"
        if row.button(cv_label, key=f"cvtop{jid}", disabled=cv_busy, icon=":material/description:"):
            app.worker.submit_call("Preparando CV", f"cv:{jid}", app.tailor_cv, jid)
            st.rerun()
        if row.button("Carta de presentación", key=f"carta{r['match_id']}", icon=":material/edit_note:"):
            st.session_state["letter_match_id"] = r["match_id"]
            st.switch_page("views/4_Carta.py")
        if row.button("Preparar entrevista", key=f"int{jid}", icon=":material/forum:"):
            st.session_state["interview_job"] = jid
            st.switch_page("views/8_Entrevista.py")

        # ---- empresa
        st.divider()
        research = app.get_company_research(r["company"])
        state = task_box(app, f"company:{jid}", f"Investigando {r['company'] or 'la empresa'}")
        if research:
            with st.container(border=True):
                render_research(research)
        if state != "busy" and r["company"]:
            if st.button("Actualizar investigación" if research else "Averiguar más sobre la empresa", key=f"co{jid}",
                         icon=":material/apartment:"):
                app.worker.submit_call(f"Investigando {r['company']}", f"company:{jid}", app.research_company, jid)
                st.rerun()
        elif not r["company"]:
            st.caption("La posición no indica la empresa: no se puede investigar.")

        # ---- CV a medida
        tailored = app.get_tailored_cv(jid)
        state = task_box(app, f"cv:{jid}", "Preparando tu CV para esta posición")
        if tailored:
            with st.container(border=True):
                st.markdown(f"#### :material/description: CV para esta posición")
                st.markdown(f"**{tailored.get('headline', '')}**")
                if tailored.get("notes_for_user"):
                    st.markdown("\n".join(f"- {n}" for n in tailored["notes_for_user"]))
                st.download_button("Descargar CV en Word", cv_to_docx(tailored), key=f"dlcv{jid}", icon=":material/download:",
                                   file_name=f"CV_{(r['company'] or 'posicion').replace(' ', '_')}.docx",
                                   mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                st.caption("Revísalo antes de enviarlo. Se arma solo con datos de tu CV.")
