import streamlit as st

from lazarus import __version__, llm
from lazarus.ui import ICON, SERVICE_LABELS, claude_panel, page, task_box, watch_tasks

app = page("Inicio", show_title=False)

# ---------------------------------------------------------------- estado
PROV = llm.meta(app.cfg)            # proveedor de IA activo (Claude o ChatGPT/Codex)
PROV_SHORT = PROV["label"].split(" (")[0]
h = st.session_state.get("llm_health") or llm.health(app.cfg)
st.session_state["llm_health"] = h
auth = st.session_state.get("llm_auth") or {}
claude_ok = h["ok"] and auth.get("logged_in", True)
keys_ok = all(app.cfg["keys"][k] for k in SERVICE_LABELS)  # YouTube es opcional
cv = app.active_cv()
has_search = bool(app.searches(limit=1))

# ----------------------------------------------- asistente de primera ejecución (setup wizard)
PROV_OPTS = {
    "claude": "Claude  ·  suscripción de Claude Code",
    "codex": "ChatGPT (Codex)  ·  suscripción de ChatGPT Plus/Pro",
    "ollama": "Ollama (local)  ·  modelos en tu equipo, sin suscripción",
}

if not claude_ok:
    with st.container(key="hero"):
        hc1, hc2 = st.columns([1, 9], vertical_alignment="center")
        hc1.image(ICON, width=72)
        with hc2:
            st.markdown(f'<p class="kicker">LAZARUS · VERSIÓN {__version__}</p>', unsafe_allow_html=True)
            st.markdown("## Configuremos tu asistente de IA")
            st.write("Lazarus usa un asistente de IA para analizar vacantes y preparar tu CV. "
                     "Elegí uno y conectalo: es el único paso técnico y se hace una sola vez.")

    # Estado de los tres (se calcula una vez; «Volver a comprobar» lo refresca).
    wh = st.session_state.get("wiz_health")
    if wh is None:
        wh = {}
        for p in PROV_OPTS:
            c = {**app.cfg, "llm": {**app.cfg.get("llm", {}), "provider": p}}
            try:
                wh[p] = bool(llm.health(c)["ok"])
            except Exception:  # noqa: BLE001
                wh[p] = False
        st.session_state["wiz_health"] = wh
    legend = "     ".join(
        ((":green[:material/check_circle:]" if wh.get(p) else ":red[:material/cancel:]") + f" {name.split('  ·')[0]}")
        for p, name in PROV_OPTS.items()
    )
    st.markdown("**Detectado en tu equipo:**  " + legend)

    current = llm.provider(app.cfg)
    choice = st.radio("¿Cuál querés usar?", list(PROV_OPTS), index=list(PROV_OPTS).index(current),
                      format_func=lambda k: PROV_OPTS[k], key="wiz_provider")
    if choice != current:
        app.set_setting("llm.provider", choice)
        for k in ("llm_health", "llm_auth", "llm_login"):
            st.session_state.pop(k, None)
        st.rerun()

    st.divider()
    if choice == "ollama":
        if h["ok"]:
            st.success("Ollama está corriendo. ¡Listo!")
            if st.button("Continuar", type="primary", icon=":material/arrow_forward:"):
                st.session_state.pop("llm_health", None)
                st.rerun()
        else:
            st.markdown(":red[:material/cancel: No se encontró Ollama corriendo]")
            st.caption("Instalalo desde ollama.com, dejá corriendo `ollama serve` y descargá un modelo "
                       "(`ollama pull llama3.1`). Después tocá «Volver a comprobar».")
            st.link_button("Instalar Ollama", "https://ollama.com/download", icon=":material/download:")
            if st.button("Volver a comprobar", icon=":material/refresh:"):
                st.session_state.pop("llm_health", None)
                st.session_state.pop("wiz_health", None)
                st.rerun()
    elif not h["ok"]:
        ikey = "cli_install"
        watch_tasks(app, [ikey])
        istate = task_box(app, ikey, f"Instalando {PROV['install_name']} (puede tardar unos minutos)")
        itask = app.worker.latest_for_key(ikey)
        if istate == "done" and itask and itask.result:
            st.session_state.pop("llm_health", None)
            st.session_state.pop("wiz_health", None)
            st.rerun()
        st.markdown(f":red[:material/cancel: {PROV['install_name']} no está instalado]")
        if istate != "busy" and st.button(f"Instalar {PROV['install_name']}", type="primary", icon=":material/download:"):
            app.worker.submit_call(f"Instalando {PROV['install_name']}", ikey, app.install_cli)
            st.rerun()
        st.caption("Se instala en tu usuario con npm (requiere Node.js) y sin permisos de administrador.")
        st.link_button("Instrucciones manuales", PROV["install_url"])
    else:
        st.markdown(f":orange[:material/login: {PROV['install_name']} instalado — iniciá sesión con tu suscripción]")
        claude_panel(app, key="setup")
    if h.get("warning"):
        st.caption(h["warning"])
    st.caption(":material/verified_user: Lazarus nunca se postula por ti. Usa el enlace de cada posición para postularte.")
    st.stop()

STEPS = [
    ("cv", "Tu CV", "Súbelo en PDF o Word", "views/1_CV.py", bool(cv)),
    ("buscar", "Buscar", "Puesto, país y fuentes", "views/2_Buscar.py", has_search),
    ("vacantes", "Vacantes", "Afinidad y razones", "views/3_Vacantes.py", False),
    ("carta", "Carta", "Edítala y descárgala", "views/4_Carta.py", False),
    ("entrevista", "Entrevista", "Prepárate por etapas", "views/8_Entrevista.py", False),
]

if not h["ok"]:
    title, nxt, target, cta = "Falta instalar el asistente de IA", f"Instala {PROV['install_name']} para empezar.", None, None
elif not claude_ok:
    title, nxt, target, cta = "Conecta el asistente de IA", f"Inicia sesión en {PROV_SHORT} con el botón de abajo.", None, None
elif not keys_ok:
    title, nxt, target, cta = "Conecta las fuentes de empleo", "Pega tus claves en Configuración.", "views/6_Configuracion.py", "Ir a Configuración"
elif not cv:
    title, nxt, target, cta = "Sube tu CV para empezar", "Lazarus usa tu CV para encontrar posiciones a tu medida.", "views/1_CV.py", "Subir mi CV"
elif not has_search:
    title, nxt, target, cta = "Todo está listo para buscar", "Tu siguiente paso: haz tu primera búsqueda.", "views/2_Buscar.py", "Buscar empleo"
else:
    title, nxt, target, cta = "Todo está listo para buscar", "Tu siguiente paso: revisa tus vacantes recomendadas.", "views/3_Vacantes.py", "Ver vacantes"
next_key = next((k for k, *_, done in STEPS if not done), "vacantes")

# ------------------------------------------------------------------ hero
with st.container(key="hero"):
    c1, c2, c3 = st.columns([1, 6, 3], vertical_alignment="center")
    c1.image(ICON, width=72)
    with c2:
        st.markdown(f'<p class="kicker">LAZARUS · VERSIÓN {__version__}</p>', unsafe_allow_html=True)
        st.markdown(f"## {title}")
        st.write(nxt)
    if target and c3.button(cta, type="primary", icon=":material/work:", use_container_width=True):
        st.switch_page(target)

# ----------------------------------------------------------------- tarjetas
c1, c2, c3 = st.columns(3)
with c1.container(border=True, height="stretch"):
    st.markdown("**:material/smart_toy: Asistente de IA**")
    if not h["ok"]:
        st.markdown(f":red[:material/cancel: Falta instalar {PROV_SHORT}]")
        if PROV.get("npm"):
            ikey = "cli_install"
            watch_tasks(app, [ikey])
            istate = task_box(app, ikey, f"Instalando {PROV['install_name']} (puede tardar unos minutos)")
            itask = app.worker.latest_for_key(ikey)
            if istate == "done" and itask and itask.result:
                st.session_state.pop("llm_health", None)
                st.session_state.pop("llm_auth", None)
                st.success(f"{PROV['install_name']} instalado. Ahora iniciá sesión con tu suscripción.")
                st.rerun()
            if istate != "busy" and st.button(f"Instalar {PROV['install_name']}", type="primary",
                                               icon=":material/download:"):
                app.worker.submit_call(f"Instalando {PROV['install_name']}", ikey, app.install_cli)
                st.rerun()
            st.caption("Se instala en tu usuario con npm (requiere Node.js) y sin permisos de administrador.")
            st.link_button("Instrucciones manuales", PROV["install_url"])
        else:
            st.link_button(f"Instalar {PROV['install_name']}", PROV["install_url"])
    elif claude_ok:
        st.markdown(f":green[:material/check_circle: {PROV['label']} conectado]")
        with st.popover("Opciones", icon=":material/more_horiz:"):
            claude_panel(app, key="home")
            if st.button("Volver a comprobar"):
                st.session_state.pop("llm_health", None)
                st.session_state.pop("llm_auth", None)
                st.rerun()
    else:
        claude_panel(app, key="home")
    if h.get("warning"):
        st.caption(h["warning"])

with c2.container(border=True, height="stretch"):
    st.markdown("**:material/travel_explore: Fuentes de empleo**")
    for key in ("brightdata", "firecrawl"):
        ok = bool(app.cfg["keys"][key])
        st.markdown((":green[:material/check_circle:]" if ok else ":red[:material/cancel:]") + f" {SERVICE_LABELS[key]}")
    if not keys_ok:
        st.page_link("views/6_Configuracion.py", label="Conectar en Configuración", icon=":material/arrow_forward:")

with c3.container(border=True, height="stretch"):
    st.markdown("**:material/description: Tu CV**")
    if cv:
        st.markdown(f":green[:material/check_circle:] {cv['filename']}")
        st.page_link("views/1_CV.py", label="Cambiar CV", icon=":material/swap_horiz:")
    else:
        st.markdown(":orange[:material/upload_file:] Todavía no subiste tu CV")
        st.page_link("views/1_CV.py", label="Subir CV", icon=":material/arrow_forward:")

# ------------------------------------------------------------ cómo funciona
st.markdown('<p class="kicker">CÓMO FUNCIONA</p>', unsafe_allow_html=True)
cols = st.columns(len(STEPS))
for i, (col, (key, name, desc, path, done)) in enumerate(zip(cols, STEPS), start=1):
    with col.container(border=True, key=f"step_{key}", height="stretch"):
        head = f":green[:material/check_circle:] **{name}**" if done else f"**{i} · {name}**"
        if key == next_key and not done:
            head += " :orange-badge[Siguiente]"
        st.markdown(head)
        st.caption(desc)
        st.page_link(path, label="Abrir", icon=":material/arrow_forward:")

st.caption(":material/verified_user: Lazarus nunca se postula por ti. Usa el enlace de cada posición para postularte.")
