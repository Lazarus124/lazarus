import streamlit as st

from lazarus import __version__, usage
from lazarus.claude_client import MODELS, health
from lazarus.secrets import scheme
from lazarus.services import BD_SOURCES, SOURCE_LABELS
from lazarus.ui import SERVICE_LABELS, actions, claude_panel, page, section

app = page("Configuración", "Conexiones, asistente de IA y preferencias de Lazarus.")

# ------------------------------------------------------------------ conexiones
section("Conexiones", "hub")
if scheme() == "dpapi":
    st.caption(":material/lock: Las claves se guardan cifradas en esta computadora. Solo tu usuario de Windows puede leerlas.")
else:
    st.warning("En este sistema las claves se guardan sin cifrar.", icon=":material/lock_open:")

CONNECTIONS = (
    ("brightdata", "Bright Data", "Busca en LinkedIn, Indeed y Glassdoor.", "https://brightdata.com/cp/setting/users", None),
    ("firecrawl", "Firecrawl", "Busca en portales de empleo de la región.", "https://www.firecrawl.dev/app/api-keys", None),
    ("youtube", "YouTube", "El tutor Lazarus recomienda videos con vistas, duración y fecha. "
     "Sin esta clave, Lazarus busca videos en la web con Firecrawl.",
     "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
     "Activa la API «YouTube Data API v3» y crea una clave en Credenciales."),
)
for name, label, what, url, how in CONNECTIONS:
    src = app.key_source(name)
    with st.container(border=True):
        c1, c2 = st.columns([3, 2], vertical_alignment="top")
        badge = ":green-badge[:material/check: Conectado]" if src else (
            ":gray-badge[Opcional]" if name == "youtube" else ":red-badge[:material/close: Falta conectar]")
        c1.markdown(f"**{label}** {badge}  \n:gray[{what}]")
        with c2, actions("right"):
            if src and st.button("Probar", key=f"test_{name}", icon=":material/network_check:"):
                st.session_state[f"keytest_{name}"] = app.test_key(name)
            if src == "interfaz" and st.button("Quitar", key=f"del_{name}", icon=":material/delete:"):
                app.delete_key(name)
                st.session_state.pop(f"keytest_{name}", None)
                st.rerun()
        res = st.session_state.get(f"keytest_{name}")
        if res:
            (st.success if res["ok"] else st.warning if res["ok"] is None else st.error)(res["message"])
        with st.expander("Cambiar la clave" if src else "Conectar", icon=":material/key:", expanded=not src and name != "youtube"):
            st.caption(f"Consigue tu clave en [{url.split('/')[2]}]({url})." + (f" {how}" if how else ""))
            with st.form(f"key_{name}", clear_on_submit=True, border=False):
                a, b = st.columns([4, 1], vertical_alignment="bottom")
                value = a.text_input("Clave", type="password", placeholder="Pega la clave aquí")
                if b.form_submit_button("Guardar", use_container_width=True, type="primary") and value:
                    try:
                        app.save_key(name, value)
                        st.session_state[f"keytest_{name}"] = app.test_key(name)
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"No pude guardar la clave: {exc}")

# ---------------------------------------------------------------------- claude
section("Asistente de IA (Claude)", "smart_toy")
h = health(app.cfg["claude"]["binary"])
if h["ok"]:
    claude_panel(app, key="config")
else:
    st.error("Falta instalar Claude.", icon=":material/cancel:")
    st.link_button("Cómo instalar Claude Code", "https://code.claude.com/docs/en/setup", icon=":material/download:")

with st.container(border=True):
    st.markdown("**Modelo de IA**")
    st.caption("Qué modelo de Claude usa Lazarus. Los modelos más potentes consumen más del límite de uso "
               "de tu suscripción. Sonnet es el recomendado para el uso diario.")
    OTHER = "__otro__"
    current = app.cfg["claude"].get("model") or "sonnet"
    bulk = app.cfg["claude"].get("bulk_model") or ""
    with st.form("modelo"):
        options = list(MODELS) + [OTHER]
        label = lambda k: "Otro (escribir el identificador)" if k == OTHER else MODELS[k]
        choice = st.selectbox("Modelo principal", options, index=options.index(current if current in MODELS else OTHER),
                              format_func=label,
                              help="Se usa para leer el CV, explicar coincidencias, cartas, entrevistas y el tutor.")
        bulk_opts = [""] + options
        bulk_choice = st.selectbox(
            "Modelo para revisar vacantes", bulk_opts,
            index=bulk_opts.index(bulk if bulk in MODELS or not bulk else OTHER),
            format_func=lambda k: "El mismo que el modelo principal" if k == "" else label(k),
            help="La revisión hace una consulta por cada vacante encontrada: es lo que más consume. "
                 "Haiku la hace bien y gasta mucho menos.")
        custom = st.text_input("Identificador de modelo (solo para «Otro»)",
                               value="" if current in MODELS else current, placeholder="claude-sonnet-5-5")
        custom_bulk = st.text_input("Identificador para revisar vacantes (solo para «Otro»)",
                                    value="" if bulk in MODELS or not bulk else bulk, placeholder="claude-haiku-5-5")
        if st.form_submit_button("Guardar modelo", type="primary"):
            main = custom.strip() if choice == OTHER else choice
            second = custom_bulk.strip() if bulk_choice == OTHER else bulk_choice
            if not main:
                st.error("Escribe el identificador del modelo.")
            else:
                app.set_setting("claude.model", main)
                app.set_setting("claude.bulk_model", second)
                st.toast("Modelo guardado.", icon=":material/check_circle:")
                st.rerun()
    st.caption(f"En uso: **{app.cfg['claude']['model']}**"
               + (f" · revisión de vacantes: **{app.cfg['claude']['bulk_model']}**" if app.cfg["claude"].get("bulk_model") else "")
               + ". Usa «Probar conexión» para confirmar que tu plan incluye ese modelo.")

# ------------------------------------------------------------------------- uso
section("Uso del plan este mes", "data_usage")
with st.container(border=True):
    for service, s in usage.status(app.db, app.cfg).items():
        st.progress(min(s["ratio"], 1.0), text=f"{SERVICE_LABELS[service]}: {s['ratio']:.0%} usado")

# ------------------------------------------------------------ aplicaciones
section("Carpeta de aplicaciones", "folder", "Al marcar Me postulé, Lazarus guarda aquí una copia del CV (y de la carta, "
        "si la escribiste) con el nombre de la empresa y la posición.")
with st.form("apps_dir"):
    a, b = st.columns([4, 1], vertical_alignment="bottom")
    new_dir = a.text_input("Carpeta", str(app.applications_dir()))
    if b.form_submit_button("Guardar", use_container_width=True):
        app.set_setting("applications_dir", new_dir.strip())
        st.toast("Carpeta guardada.", icon=":material/check_circle:")

# ------------------------------------------------------------------ apariencia
section("Apariencia", "contrast")
st.markdown("Lazarus usa el modo claro u oscuro de Windows. Para elegirlo a mano, abre el menú **⋮** "
            "(arriba a la derecha), entra a **Settings** y elige **Light** (claro), **Dark** (oscuro) o **System** (el de Windows).")

# -------------------------------------------------------------------- avanzado
with st.expander("Avanzado", icon=":material/tune:"):
    st.markdown("**Fuentes de Bright Data**")
    st.caption("Identificador de cada buscador de Bright Data (\"dataset_id\", empieza con gd_). "
               "Se copia del panel de Bright Data. Vacío = esa fuente queda apagada.")
    with st.form("datasets"):
        values = {s: st.text_input(SOURCE_LABELS[s], app.cfg["brightdata"]["datasets"].get(s, ""), placeholder="gd_...")
                  for s in BD_SOURCES}
        if st.form_submit_button("Guardar"):
            for s, v in values.items():
                app.set_setting(f"dataset.{s}", v)
            st.success("Guardado.")

    st.markdown("**Ubicación de Claude**")
    if h["ok"]:
        st.caption(f"Versión {h['version']} · {h['path']}")
    if h.get("warning"):
        st.warning(h["warning"])
    with st.form("claude_path"):
        path = st.text_input("Ruta del programa (opcional)", app.get_setting("claude.binary") or "",
                             placeholder=r"C:\Users\usuario\.local\bin\claude.exe",
                             help="Déjalo vacío para que Lazarus la encuentre solo.")
        if st.form_submit_button("Guardar ruta"):
            app.set_setting("claude.binary", path or "claude")
            st.session_state.pop("claude_health", None)
            st.rerun()

    st.markdown("**Diagnóstico detallado**")
    debug = st.toggle("Guardar el detalle completo de cada consulta a Claude", value=app.log.debug,
                      help="Solo para resolver un problema. Incluye el texto de tu CV. Desactívalo al terminar.")
    if debug != app.log.debug:
        app.log.debug = debug
        st.rerun()

    st.caption(f"Lazarus {__version__} · Datos en {app.cfg['paths']['data']}")
