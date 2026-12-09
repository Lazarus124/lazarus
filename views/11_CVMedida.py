import streamlit as st

from lazarus.documents import cv_to_docx
from lazarus.ui import actions, chips, page, section, task_box, watch_tasks

app = page("CV a medida", "Adaptá tu CV a una postulación puntual que traigas vos: pegá el link o el texto.")

if not app.active_cv():
    st.info("Subí tu CV en **Mi CV** para poder adaptarlo a una postulación.", icon=":material/description:")
    st.stop()

# ------------------------------------------------------------ la postulación
section("La postulación", "work")
mode = st.radio("Cómo la traés", ["link", "texto"], horizontal=True, label_visibility="collapsed",
                format_func={"link": "Tengo el link", "texto": "Pegar el texto"}.get)

job_id = st.session_state.get("cvmedida_job")

if mode == "link":
    url = st.text_input("Link de la postulación",
                        placeholder="https://www.linkedin.com/jobs/view/… o el link de cualquier portal")
    key = f"cvm_url:{url.strip()}"
    watch_tasks(app, [key])
    state = task_box(app, key, "Leyendo la postulación")
    t = app.worker.latest_for_key(key)
    if state == "done" and t and t.result:
        job_id = st.session_state["cvmedida_job"] = t.result
    if state != "busy" and st.button("Analizar la postulación", type="primary", disabled=not url.strip()):
        app.worker.submit_call("Leyendo la postulación", key, app.add_job_from_url, url.strip())
        st.rerun()
    if state != "done":
        st.caption("Lazarus lee la postulación y la compara con tu CV. Los links de LinkedIn usan Bright Data; "
                   "los demás, Firecrawl.")
else:
    c1, c2 = st.columns(2)
    title = c1.text_input("Título (opcional)", placeholder="Ej.: Analista de ciberseguridad")
    company = c2.text_input("Empresa (opcional)")
    text = st.text_area("Texto de la postulación", height=240,
                        placeholder="Pegá acá la descripción completa de la vacante (requisitos, tareas, etc.).")
    key = "cvm_text"
    watch_tasks(app, [key])
    state = task_box(app, key, "Revisando la postulación")
    t = app.worker.latest_for_key(key)
    if state == "done" and t and t.result:
        job_id = st.session_state["cvmedida_job"] = t.result
    if state != "busy" and st.button("Analizar la postulación", type="primary",
                                     disabled=len(text.strip()) < 50):
        app.worker.submit_call("Revisando la postulación", key, app.add_job_from_text,
                               text.strip(), title.strip(), company.strip())
        st.rerun()
    st.caption("El texto se analiza con el asistente de IA y se compara con tu CV. No usa Bright Data ni Firecrawl.")

if not job_id:
    st.stop()

# ------------------------------------------------------------ CV adaptado
job = app.job_detail(job_id)
section("Tu CV adaptado", "tune")
with st.container(border=True):
    st.markdown(f"**{job['title'] or 'Posición'}** · {job['company'] or '—'}")
    if job.get("skills_required"):
        st.caption("La postulación pide: " + ", ".join(job["skills_required"][:12]))

watch_tasks(app, [f"cvm_tailor:{job_id}"])
tailored = app.get_tailored_cv(job_id)
state = task_box(app, f"cvm_tailor:{job_id}", "Preparando tu CV para esta postulación")
if tailored:
    with st.container(border=True):
        st.markdown(f"#### :material/description: {tailored.get('headline', 'CV a medida')}")
        if tailored.get("summary"):
            st.write(tailored["summary"])
        if tailored.get("notes_for_user"):
            st.markdown("**Sugerencias**\n" + "\n".join(f"- {n}" for n in tailored["notes_for_user"]))
        st.download_button("Descargar CV en Word", cv_to_docx(tailored), icon=":material/download:",
                           file_name=f"CV_{(job['company'] or 'posicion').replace(' ', '_')}.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        st.caption("Revisalo antes de enviarlo. Se arma solo con datos reales de tu CV.")
if state != "busy":
    row = actions()
    if row.button("Volver a generar" if tailored else "Generar CV a medida", type="primary", icon=":material/tune:"):
        app.worker.submit_call("Preparando CV", f"cvm_tailor:{job_id}", app.tailor_cv, job_id)
        st.rerun()
    if row.button("Otra postulación", icon=":material/refresh:"):
        st.session_state.pop("cvmedida_job", None)
        st.rerun()

# ------------------------------------------------------------ ¿me postulé?
track = app.db.one("SELECT status FROM job_tracking WHERE job_id = ?", (job_id,))
applied = bool(track and track["status"] == "aplicado")
if st.button("Marcada como «me postulé» — tocá para quitar" if applied else "Ya me postulé a esta posición",
             type="primary" if applied else "secondary", icon=":material/send:", key=f"applied_{job_id}"):
    app.set_status(job_id, None if applied else "aplicado")
    st.toast("Quité la marca." if applied else "La marqué en «Mis postulaciones».", icon=":material/check_circle:")
    st.rerun()
if applied:
    st.caption("Queda registrada en **Mis postulaciones**, con una copia de este CV en tu carpeta de aplicaciones.")

# ------------------------------------------------------------ chequeo ATS
section("¿Pasa el filtro ATS?", "fact_check",
        "Simula cómo un sistema ATS lee tu CV frente a esta postulación: puntaje, keywords que faltan y qué ajustar.")
watch_tasks(app, [f"ats:{job_id}"])
ats = app.get_ats_check(job_id)
state = task_box(app, f"ats:{job_id}", "Chequeando compatibilidad con ATS")
if ats:
    verdict = {"strong": ("Fuerte", "green"), "medium": ("Media", "orange"), "weak": ("Débil", "red")}.get(
        ats.get("verdict"), ("", "gray"))
    with st.container(border=True):
        st.markdown(f"#### Compatibilidad ATS: **{ats['ats_score']}/100** · :{verdict[1]}[{verdict[0]}]")
        st.progress(min(int(ats.get("ats_score", 0)), 100) / 100)
        if ats.get("missing_keywords"):
            st.markdown("**Keywords que faltan:** " + chips(ats["missing_keywords"], "red"))
        if ats.get("present_keywords"):
            st.markdown("**Keywords presentes:** " + chips(ats["present_keywords"], "green"))
        if ats.get("formatting_issues"):
            st.markdown("**Formato que puede trabar el ATS**\n" + "\n".join(f"- {x}" for x in ats["formatting_issues"]))
        if ats.get("suggestions"):
            st.markdown("**Sugerencias**\n" + "\n".join(f"- {x}" for x in ats["suggestions"]))
if state != "busy":
    if st.button("Volver a chequear ATS" if ats else "Chequear ATS", icon=":material/fact_check:"):
        app.worker.submit_call("Chequeando ATS", f"ats:{job_id}", app.ats_check, job_id)
        st.rerun()

# ------------------------------- aplicar lo que SÍ tenés (de las keywords que faltan) al CV a medida
tailor_busy = (app.worker.latest_for_key(f"cvm_tailor:{job_id}") or None) and \
    app.worker.latest_for_key(f"cvm_tailor:{job_id}").active
if ats and ats.get("missing_keywords") and not tailor_busy:
    section("¿Tenés algo de esto? Sumalo a tu CV", "playlist_add_check",
            "Marcá solo lo que realmente tengas. Lazarus lo incorpora con tus palabras al CV a medida; "
            "no inventa experiencia ni datos que no aportes.")
    previos = {e["item"]: e for e in app.get_cv_extras(job_id)}
    with st.form(f"apply_ats_{job_id}"):
        elegidos = []
        for kw in ats["missing_keywords"]:
            c1, c2 = st.columns([1, 2], vertical_alignment="center")
            tengo = c1.checkbox(kw, value=kw in previos, key=f"have_{job_id}_{kw}")
            detalle = c2.text_input(f"detalle {kw}", value=previos.get(kw, {}).get("detail", ""),
                                    key=f"det_{job_id}_{kw}", label_visibility="collapsed",
                                    placeholder=f"¿Dónde o cuándo usaste {kw}? (opcional)")
            if tengo:
                elegidos.append({"item": kw, "detail": detalle.strip()})
        if st.form_submit_button("Aplicar y regenerar el CV", type="primary", icon=":material/check:"):
            app.set_cv_extras(job_id, elegidos)
            app.set_setting(f"ats_check.{job_id}", "")  # el puntaje anterior quedó viejo
            app.worker.submit_call("Regenerando tu CV con lo que confirmaste", f"cvm_tailor:{job_id}",
                                   app.tailor_cv, job_id)
            st.rerun()
    if app.get_cv_extras(job_id):
        st.caption("Ya incorporaste experiencia confirmada. Después de regenerar, volvé a chequear el ATS "
                   "para ver el nuevo puntaje.")
