import streamlit as st

from lazarus.db import fmt_local
from lazarus.letters import to_docx_bytes
from lazarus.ui import actions, page, run_note, section, show_error

app = page("Carta de presentación", "Lazarus escribe una carta para cada posición solo con datos de tu CV. Revísala antes de enviarla.")

rows = app.ranking()
if not rows:
    st.info("Todavía no hay posiciones recomendadas. Empieza en **Buscar empleo**.", icon=":material/search:")
    st.stop()

options = {r["match_id"]: f"{r['score']} · {r['title']} · {r['company'] or '—'}" for r in rows}
keys = list(options)
default = st.session_state.get("letter_match_id", keys[0])
c1, c2 = st.columns([3, 1])
mid = c1.selectbox("Posición", keys, index=keys.index(default) if default in keys else 0, format_func=options.get)
st.session_state["letter_match_id"] = mid

langs = {None: "El de la posición", "es": "Español", "pt": "Portugués", "en": "Inglés"}
lang = c2.selectbox("Idioma", list(langs), format_func=langs.get)

letters = app.letters_for(mid)
if st.button("Volver a escribir la carta" if letters else "Escribir la carta", type="secondary" if letters else "primary", icon=":material/auto_awesome:"):
    with st.spinner("Escribiendo la carta..."):
        try:
            res = app.generate_letter(mid, lang)
            st.session_state[f"letter_{mid}"] = res["letter_id"]
            run_note(res["run_id"])
        except Exception as exc:  # noqa: BLE001
            show_error(exc, "No se pudo generar la carta")

letters = app.letters_for(mid)
if letters:
    section("Tu carta", "edit_note", "Puedes editarla aquí. Guarda los cambios antes de descargarla.")
    current_id = st.session_state.get(f"letter_{mid}", letters[0]["id"])
    current = next((x for x in letters if x["id"] == current_id), letters[0])
    body = st.text_area("Carta", current["body_md"], height=420, key=f"body_{current['id']}", label_visibility="collapsed")
    row = actions()
    if row.button("Guardar cambios", icon=":material/save:"):
        app.save_letter(current["id"], body)
        st.toast("Cambios guardados.", icon=":material/check_circle:")
    row.download_button("Descargar en Word", to_docx_bytes(body), file_name=f"carta_{mid}.docx", icon=":material/download:",
                        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    st.caption(":material/info: Se escribe solo con datos de tu CV, pero puede tener errores.")
    if len(letters) > 1:
        with st.expander(f"Versiones anteriores ({len(letters) - 1})", icon=":material/history:"):
            for x in letters[1:]:
                st.markdown(f"**{fmt_local(x['created_at'])} · {x['language']}**")
                st.text(x["body_md"])
