import streamlit as st

from lazarus.ui import TRACK_ICONS, TRACK_LABELS, actions, age_label, open_folder, page, tracking_buttons

app = page("Mis postulaciones", "Las posiciones que marcaste en Vacantes recomendadas. Las favoritas y las postuladas "
           "aparecen primero en Preparar entrevista.")

folder = app.applications_dir()
with st.container(border=True):
    c1, c2 = st.columns([4, 1], vertical_alignment="center")
    c1.markdown(f"**:material/folder: Copias de tus postulaciones**  \n:gray[{folder}]")
    open_it = c2.button("Abrir carpeta", icon=":material/folder_open:", use_container_width=True)
if open_it:
    if not open_folder(folder):
        st.info("La carpeta solo se puede abrir desde Windows.")

STATUSES = [s for s in app.TRACK_STATUSES if s != "eliminada"]  # las eliminadas se gestionan en Vacantes
tabs = st.tabs([f"{TRACK_ICONS[s]} {TRACK_LABELS[s]} ({len(app.tracked([s]))})" for s in STATUSES])
for tab, status in zip(tabs, STATUSES):
    with tab:
        rows = app.tracked([status])
        if not rows:
            st.info("Todavía no hay posiciones aquí.", icon=":material/inbox:")
        for r in rows:
            jid = r["job_id"]
            title = f"{r['title'] or 'Posición'} · {r['company'] or '—'}" + (" · Cerrada" if r["closed"] else "")
            with st.expander(title, icon=TRACK_ICONS[status]):
                meta = []
                if r["score"] is not None:
                    meta.append(f"Afinidad {r['score']}")
                if r["applied_at"]:
                    meta.append(f"Te postulaste: {age_label(r['applied_at'][:10]).lower()} ({r['applied_at'][:10]})")
                if meta:
                    st.caption(" · ".join(meta))
                tracking_buttons(app, jid, r["status"], key=f"seg_{status}_{jid}")
                notes = st.text_area("Notas", r["notes"], key=f"notes_{jid}_{status}",
                                     placeholder="Contacto, fecha de la entrevista, salario conversado…")
                row = actions()
                if row.button("Guardar notas", key=f"sn_{jid}_{status}", icon=":material/save:"):
                    app.save_notes(jid, notes)
                    st.toast("Notas guardadas.", icon=":material/check_circle:")
                row.link_button("Ver la posición", r["url"], icon=":material/open_in_new:")
                if row.button("Preparar entrevista", key=f"pi_{jid}_{status}", icon=":material/forum:"):
                    st.session_state["interview_job"] = jid
                    st.switch_page("views/8_Entrevista.py")
                if r["files"]:
                    st.markdown("**Copias guardadas**\n" + "\n".join(f"- :gray[{f}]" for f in r["files"]))
