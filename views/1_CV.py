import streamlit as st

from lazarus.db import fmt_local
from lazarus.ui import LEVEL_LABELS, SENIORITY, actions, chips, page, run_note, section, show_error, stats

app = page("Mi CV", "Lazarus lee tu CV para encontrar posiciones a tu medida. Tu CV solo se comparte con el asistente de IA.")


def uploader(key: str) -> None:
    up = st.file_uploader("Tu CV en PDF o Word", type=["pdf", "docx"], key=f"up_{key}")
    if st.button("Leer mi CV", type="primary", icon=":material/auto_awesome:", disabled=not up, key=f"read_{key}"):
        with st.spinner("Leyendo tu CV..."):
            try:
                res = app.upload_cv(up.name, up.getvalue())
                st.session_state["cv_done"] = res["run_id"]
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                show_error(exc, "No se pudo leer el CV")


cv = app.active_cv()
if rid := st.session_state.pop("cv_done", None):
    st.success("Listo. Lazarus usará este CV.", icon=":material/check_circle:")
    run_note(rid)

if not cv:
    with st.container(key="brand_upload"):
        st.markdown("#### :material/upload_file: Sube tu CV para empezar")
        st.caption("Lazarus entiende tu nivel, tus habilidades y los puestos que tuviste. Con eso ordena las posiciones por afinidad.")
        uploader("first")
    st.stop()

cvs = app.list_cvs()
p = cv["profile"] or {}

# ---------------------------------------------------------------- CV en uso
with st.container(border=True):
    c1, c2 = st.columns([3, 2], vertical_alignment="center")
    c1.markdown(f"#### :material/description: {cv['filename']}")
    c1.caption(f"En uso desde el {fmt_local(cv['created_at'], '%Y-%m-%d')}" + (f" · {len(cvs)} versiones guardadas" if len(cvs) > 1 else ""))
    with c2, actions("right"):
        with st.popover("Subir otra versión", icon=":material/upload:"):
            uploader("new")

if not p:
    st.warning("Lazarus todavía no entendió este CV. Vuelve a subirlo.")
    st.stop()

# ---------------------------------------------------------------- lo que entendió
section("Lo que Lazarus entendió", "psychology")
level = p.get("seniority")
stats([("Nivel", SENIORITY.get(level, "Sin dato"), LEVEL_LABELS.get(level, "").split(" · ")[-1] if level else None),
       ("Años de experiencia", p.get("years_experience") if p.get("years_experience") is not None else "—"),
       ("Habilidades", len(p.get("skills", []))),
       ("Idiomas", len(p.get("languages", [])))])

with st.container(border=True):
    st.markdown("**Resumen**")
    st.write(p.get("summary") or "—")
    st.markdown("**Habilidades**")
    st.markdown(chips(p.get("skills")))
    c1, c2 = st.columns(2)
    c1.markdown("**Idiomas**")
    c1.markdown(chips(p.get("languages"), "gray"))
    c2.markdown("**Puestos**")
    c2.markdown(chips(p.get("roles"), "gray"))
with st.expander("Corregir mi perfil", icon=":material/edit:"):
    st.caption("Guarda los cambios de tu perfil y recalcula la afinidad cuando lo necesites. "
               "Estos cambios no modifican el PDF o Word que subiste.")
    with st.form(f"edit_profile_{cv['id']}"):
        summary = st.text_area("Resumen de tu perfil", value=p.get("summary", ""))
        skills = st.text_area("Habilidades (una por línea)", value="\n".join(p.get("skills", [])), height=150)
        a, b = st.columns(2)
        languages = a.text_area("Idiomas (uno por línea)", value="\n".join(p.get("languages", [])))
        roles = b.text_area("Puestos (uno por línea)", value="\n".join(p.get("roles", [])))
        levels = [None, "intern", "junior", "mid", "senior", "lead"]
        seniority = a.selectbox("Tu nivel", levels, index=levels.index(p.get("seniority")) if p.get("seniority") in levels else 0,
                               format_func=lambda k: LEVEL_LABELS.get(k, "Sin dato"))
        years = b.number_input("Tus años de experiencia", min_value=0.0, max_value=100.0,
                               value=float(p.get("years_experience") or 0), step=0.5)
        unknown_years = b.checkbox("No indicar años de experiencia", value=p.get("years_experience") is None)
        if st.form_submit_button("Guardar perfil", type="primary"):
            try:
                res = app.save_cv_profile(cv["id"], {"summary": summary, "skills": skills.splitlines(),
                    "languages": languages.splitlines(), "roles": roles.splitlines(), "seniority": seniority,
                    "years_experience": None if unknown_years else years})
                st.session_state["profile_saved"] = True
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    if app.get_setting(f"cv_affinity_pending.{cv['id']}") == "1":
        st.info("Tu perfil está guardado. La afinidad de las vacantes anteriores todavía no se recalculó.")
    st.caption("Recalcular usa el último perfil guardado; primero guarda cualquier cambio pendiente del formulario.")
    if st.button("Recalcular afinidad", icon=":material/refresh:"):
        try:
            res = app.recalculate_affinity(cv["id"])
            st.session_state["affinity_recalculated"] = res["matches"]
            st.rerun()
        except Exception as exc:
            show_error(exc, "No se pudo recalcular la afinidad")

if "profile_saved" in st.session_state:
    st.session_state.pop("profile_saved")
    st.success("Perfil actualizado. Puedes recalcular la afinidad cuando lo necesites.")
if "affinity_recalculated" in st.session_state:
    st.success(f"Se recalculó la afinidad de {st.session_state.pop('affinity_recalculated')} vacantes.")

with st.expander("Texto que Lazarus leyó de tu CV", icon=":material/article:"):
    with st.container(height=320, border=False):
        st.text(cv["text"])

# ---------------------------------------------------------------- versiones
if len(cvs) > 1:
    section("Versiones de tu CV", "history")
    for c in cvs:
        with st.container(border=True):
            a, b = st.columns([4, 1], vertical_alignment="center")
            a.markdown(f"**{c['filename']}**  \n:gray[Subido el {fmt_local(c['created_at'], '%Y-%m-%d a las %H:%M')}]")
            if c["active"]:
                b.markdown(":orange-badge[:material/check: En uso]")
            elif b.button("Usar esta", key=f"use_{c['id']}", use_container_width=True):
                app.activate_cv(c["id"])
                st.rerun()
