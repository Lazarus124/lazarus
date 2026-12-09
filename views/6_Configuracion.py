import os
import sys
import threading
from pathlib import Path

import streamlit as st

from lazarus import __version__, llm, usage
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

# ---------------------------------------------------------------- asistente de IA
section("Asistente de IA", "smart_toy",
        "Elige qué asistente usa Lazarus para leer el CV, analizar vacantes y escribir cartas. "
        "Cada uno usa su propia suscripción; no se paga API aparte.")

PROVIDER_LABELS = {
    "claude": "Claude  ·  suscripción de Claude Code",
    "codex": "ChatGPT (Codex)  ·  suscripción de ChatGPT Plus/Pro",
    "ollama": "Ollama (local)  ·  modelos en tu equipo, sin suscripción",
}
current = llm.provider(app.cfg)
choice = st.radio("Proveedor", list(PROVIDER_LABELS), index=list(PROVIDER_LABELS).index(current),
                  format_func=lambda k: PROVIDER_LABELS[k], key="provider_choice")
if choice != current:
    app.set_setting("llm.provider", choice)
    for k in ("llm_health", "llm_auth", "llm_login"):
        st.session_state.pop(k, None)
    st.rerun()

meta = llm.meta(app.cfg)
_prov = llm.provider(app.cfg)
_short = meta["label"].split(" (")[0]
h = st.session_state.get("llm_health")
if h is None:
    h = st.session_state["llm_health"] = llm.health(app.cfg)


def _recheck_ai():
    for k in ("llm_health", "llm_auth", "llm_login"):
        st.session_state.pop(k, None)
    st.rerun()


rc = actions()
if rc.button("Volver a comprobar", icon=":material/refresh:", key="recheck_ai",
             help="Vuelve a detectar el asistente. Útil si lo instalaste con Lazarus abierto."):
    _recheck_ai()
if os.getenv("LAZARUS_LAUNCHER") == "1" and rc.button("Reiniciar Lazarus", icon=":material/restart_alt:", key="restart_ai",
            help="Cierra y vuelve a abrir Lazarus para tomar un PATH actualizado (p. ej. tras instalar el CLI)."):
    import subprocess
    subprocess.Popen([sys.executable, str(Path(app.cfg["paths"]["root"]) / "launcher.py")],
                     close_fds=True)
    st.info("Reiniciando Lazarus… se abrirá en una pestaña nueva en unos segundos.")
    threading.Timer(1.5, lambda: os._exit(0)).start()
    st.stop()

if _prov == "ollama":
    if h["ok"]:
        st.success(f"Conectado a Ollama en {h.get('path')}.", icon=":material/check_circle:")
        if h.get("models"):
            st.caption("Modelos instalados: " + ", ".join(h["models"][:12]))
        else:
            st.warning("No hay modelos descargados. En una terminal: `ollama pull llama3.1` (o el que prefieras).")
        if st.button("Probar conexión", key="test_ollama", icon=":material/network_check:"):
            with st.spinner("Probando…"):
                r = llm.test_call(app.cfg)
            (st.success if r["ok"] else st.error)(r["message"])
    else:
        st.error("No se encontró Ollama corriendo.", icon=":material/cancel:")
        if h.get("error"):
            st.caption(h["error"])
        st.link_button("Instalar Ollama", meta["install_url"], icon=":material/download:")
        st.caption("Después de instalarlo, dejá corriendo `ollama serve` y descargá un modelo: `ollama pull llama3.1`. "
                   "Luego usá «Volver a comprobar».")
elif h["ok"]:
    claude_panel(app, key="config")
else:
    st.error(f"No se encontró {meta['install_name']} en este equipo.", icon=":material/cancel:")
    if h.get("error"):
        st.caption(h["error"])
    st.link_button(f"Instalar {meta['install_name']}", meta["install_url"], icon=":material/download:")
    st.markdown(f"**¿Ya lo instalaste?** Indicá la ruta del programa. En una terminal ejecutá "
                f"`where {_prov}` (o en PowerShell `Get-Command {_prov} | Select-Object Source`) y pegá la ruta completa.")
    with st.form("ai_binary_inline"):
        current_bin = app.get_setting(f"{_prov}.binary") or ""
        path = st.text_input(f"Ruta de {_short}", current_bin,
                             placeholder=(r"C:\Users\tu_usuario\AppData\Roaming\npm\codex.cmd" if _prov == "codex"
                                          else r"C:\Users\tu_usuario\.local\bin\claude.exe"))
        if st.form_submit_button("Guardar ruta y comprobar", type="primary"):
            app.set_setting(f"{_prov}.binary", path.strip() or _prov)
            _recheck_ai()
    st.caption("Tip: si recién instalaste el CLI con Lazarus abierto, cerralo del todo (o usá «Reiniciar Lazarus») "
               "y volvé a abrirlo; o fijá la ruta de arriba.")

# Modelo del proveedor activo
_prov = llm.provider(app.cfg)
if _prov == "claude":
    PRESETS = ["sonnet", "opus", "haiku"]
    PRESET_LABELS = {"sonnet": "Sonnet — equilibrado (recomendado)",
                     "opus": "Opus — máxima calidad, más lento",
                     "haiku": "Haiku — rápido y económico"}
    current_model = (app.get_setting("claude.model") or app.cfg["claude"].get("model") or "sonnet").strip()
    current_analysis = (app.get_setting("claude.analysis_model") or app.cfg["claude"].get("analysis_model") or "haiku").strip()
    with st.form("claude_model"):
        st.markdown("**Modelo de Claude**")
        idx = PRESETS.index(current_model) if current_model in PRESETS else 0
        sel = st.selectbox("Modelo principal (cartas, explicaciones, entrevistas…)", PRESETS, index=idx,
                           format_func=lambda m: PRESET_LABELS[m])
        custom = st.text_input("…o un identificador específico (opcional)",
                               "" if current_model in PRESETS else current_model,
                               placeholder="dejar vacío para usar el de arriba",
                               help="Tiene prioridad si lo completás. Ej.: claude-sonnet-4-5")
        aidx = PRESETS.index(current_analysis) if current_analysis in PRESETS else PRESETS.index("haiku")
        asel = st.selectbox("Modelo para analizar vacantes (alto volumen, conviene el más económico)",
                            PRESETS, index=aidx, format_func=lambda m: PRESET_LABELS[m],
                            help="Se usa para leer cada vacante durante la búsqueda. Haiku ahorra tokens.")
        if st.form_submit_button("Guardar modelos", type="primary"):
            app.set_setting("claude.model", custom.strip() or sel)
            app.set_setting("claude.analysis_model", asel)
            st.rerun()
    st.caption(f"Principal: **{current_model}**"
               + ("" if current_model in PRESETS else " (personalizado)")
               + f"  ·  Análisis: **{current_analysis}**")
elif _prov == "codex":
    current_model = (app.get_setting("codex.model") or app.cfg["codex"].get("model") or "").strip()
    current_analysis = (app.get_setting("codex.analysis_model") or app.cfg["codex"].get("analysis_model") or "").strip()
    with st.form("codex_model"):
        st.markdown("**Modelo de ChatGPT**")
        model = st.text_input("Modelo principal (opcional)", current_model, placeholder="(por defecto de tu cuenta)",
                              help="Vacío = modelo por defecto de tu plan de ChatGPT. Ej.: gpt-5.2-codex")
        analysis = st.text_input("Modelo para analizar vacantes (opcional)", current_analysis,
                                 placeholder="(usa el principal)",
                                 help="Un modelo más económico para leer cada vacante. Vacío = usa el principal.")
        if st.form_submit_button("Guardar modelos", type="primary"):
            app.set_setting("codex.model", model.strip())
            app.set_setting("codex.analysis_model", analysis.strip())
            st.rerun()
    st.caption(f"Principal: **{current_model or 'por defecto'}**  ·  Análisis: **{current_analysis or 'igual al principal'}**")
else:  # ollama
    o = app.cfg.get("ollama", {})
    current_host = (app.get_setting("ollama.host") or o.get("host") or "http://localhost:11434").strip()
    current_model = (app.get_setting("ollama.model") or o.get("model") or "llama3.1").strip()
    current_analysis = (app.get_setting("ollama.analysis_model") or o.get("analysis_model") or "").strip()
    with st.form("ollama_model"):
        st.markdown("**Ollama (modelos locales)**")
        host = st.text_input("Servidor de Ollama", current_host, help="Por defecto http://localhost:11434")
        model = st.text_input("Modelo principal", current_model, placeholder="llama3.1",
                              help="Tiene que estar descargado: en una terminal `ollama pull <modelo>`. Ej.: llama3.1, qwen2.5, mistral.")
        analysis = st.text_input("Modelo para analizar vacantes (opcional)", current_analysis, placeholder="(usa el principal)",
                                 help="Un modelo más chico/rápido para leer cada vacante. Vacío = usa el principal.")
        if st.form_submit_button("Guardar", type="primary"):
            app.set_setting("ollama.host", host.strip() or "http://localhost:11434")
            app.set_setting("ollama.model", model.strip() or "llama3.1")
            app.set_setting("ollama.analysis_model", analysis.strip())
            st.session_state.pop("llm_health", None)
            st.rerun()
    st.caption(f"Servidor: **{current_host}**  ·  Modelo: **{current_model}**"
               + (f"  ·  Análisis: **{current_analysis}**" if current_analysis else ""))
    st.info("Los modelos locales chicos pueden fallar al devolver JSON válido en tareas complejas. "
            "Si ves errores de formato, probá un modelo más grande o volvé a Claude/ChatGPT para esas tareas.",
            icon=":material/info:")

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

    prov = llm.provider(app.cfg)
    prov_short = meta["label"].split(" (")[0]
    st.markdown(f"**Ubicación de {prov_short}**")
    if h["ok"]:
        st.caption(f"Versión {h['version']} · {h['path']}")
    if h.get("warning"):
        st.warning(h["warning"])
    with st.form("ai_path"):
        path = st.text_input("Ruta del programa (opcional)", app.get_setting(f"{prov}.binary") or "",
                             placeholder=(r"C:\Users\usuario\AppData\Roaming\npm\codex.cmd" if prov == "codex"
                                          else r"C:\Users\usuario\.local\bin\claude.exe"),
                             help="Déjalo vacío para que Lazarus lo encuentre solo.")
        if st.form_submit_button("Guardar ruta"):
            app.set_setting(f"{prov}.binary", path or ("codex" if prov == "codex" else "claude"))
            st.session_state.pop("llm_health", None)
            st.rerun()

    st.markdown("**Diagnóstico detallado**")
    debug = st.toggle("Guardar el detalle completo de cada consulta al asistente de IA", value=app.log.debug,
                      help="Solo para resolver un problema. Incluye el texto de tu CV. Desactívalo al terminar.")
    if debug != app.log.debug:
        app.log.debug = debug
        st.rerun()

    st.caption(f"Lazarus {__version__} · Datos en {app.cfg['paths']['data']}")
