"""Piezas compartidas de la UI de Streamlit."""
from __future__ import annotations

import os
import time
from pathlib import Path

import streamlit as st

from . import config, fx, lifecycle, usage
from .claude_client import ClaudeAuthError, LoginProcess, auth_status, resolve_binary, test_call
from .db import fmt_local
from .services import Lazarus, run_id_of


# Nombres para el usuario: sin términos técnicos ni nombres de proveedores donde no hacen falta.
SERVICE_LABELS = {"brightdata": "LinkedIn, Indeed y Glassdoor", "firecrawl": "Portales de empleo"}
SENIORITY = {"intern": "Practicante", "junior": "Junior", "mid": "Semi senior", "senior": "Senior",
             "lead": "Líder", "unknown": "Sin dato", None: "Sin dato"}
# Nivel con años de experiencia, para quien no conoce los términos de la industria.
LEVEL_LABELS = {"intern": "Practicante · sin experiencia", "junior": "Junior · 0 a 2 años",
                "mid": "Semi senior · 2 a 5 años", "senior": "Senior · 5 a 8 años",
                "lead": "Líder · más de 8 años", "unknown": "Sin dato", None: "Sin dato"}
TRACK_LABELS = {"favorito": "Favorita", "aplicado": "Me postulé", "no_me_gusta": "No me gusta", "no_mostrar": "Oculta",
                "eliminada": "Eliminada"}
TRACK_ICONS = {"favorito": ":material/star:", "aplicado": ":material/send:", "no_me_gusta": ":material/thumb_down:",
               "no_mostrar": ":material/visibility_off:", "eliminada": ":material/delete:"}

# ------------------------------------------------------------- sistema de diseño
# Una sola paleta, una escala tipográfica y los mismos componentes en todas las páginas.
BRAND = "#C2582B"
CHART_COLORS = ["#C2582B", "#E8A07A", "#7A3214", "#F4CDB3", "#8C8C8C", "#4A4A4A"]
OK, BAD = "#2E7D4F", "#C62828"

_CSS = """
<style>
.lz-head { margin: -0.5rem 0 1.4rem 0; }
.lz-head p.lz-eyebrow { color: #C2582B; font-size: .74rem !important; font-weight: 700 !important; letter-spacing: .09em;
              text-transform: uppercase; margin: 0 0 .35rem 0 !important; line-height: 1.2 !important; }
.lz-head p.lz-title { font-size: 2.05rem !important; font-weight: 750 !important; line-height: 1.15 !important;
              margin: 0 !important; letter-spacing: -.015em; }
.lz-head p.lz-sub { opacity: .68; font-size: 1rem !important; line-height: 1.5 !important; margin: .5rem 0 0 0 !important;
              max-width: 52rem; }
/* Títulos de sección: un solo tamaño en toda la app */
[data-testid="stMain"] h3 { font-size: 1.12rem !important; font-weight: 700 !important; padding: .9rem 0 .15rem 0 !important; }
[data-testid="stMain"] h4 { font-size: 1rem !important; font-weight: 700 !important; padding: .2rem 0 0 0 !important; }
/* Tarjetas: mismo radio en todo */
[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stExpander"] details { border-radius: .75rem !important; }
/* Tarjeta de marca */
.st-key-hero, [class*="st-key-brand"] { background: rgba(194, 88, 43, .08); border: 1px solid rgba(194, 88, 43, .38);
    border-radius: .75rem; padding: 1.3rem 1.5rem; }
[class*="st-key-step_"] { border-top: 3px solid #C2582B !important; }
p.kicker { color: #C2582B; font-size: .74rem; font-weight: 700; letter-spacing: .09em; text-transform: uppercase; margin: .6rem 0 .2rem 0; }
[data-testid="stMain"] [data-testid="stMarkdownContainer"] a { color: #C2582B; text-decoration-color: rgba(194, 88, 43, .4); }
/* Indicadores */
.lz-stat { padding-bottom: .3rem; }
p.lz-stat-label { font-size: .8rem !important; opacity: .65; margin: 0 !important; line-height: 1.3 !important; }
p.lz-stat-value { font-size: 1.5rem !important; font-weight: 700 !important; line-height: 1.25 !important; margin: .15rem 0 0 0 !important; }
p.lz-stat-sub { font-size: .8rem !important; opacity: .65; margin: .1rem 0 0 0 !important; line-height: 1.3 !important; }
</style>
"""


def header(title: str, subtitle: str | None = None, eyebrow: str | None = None) -> None:
    """Encabezado igual en todas las páginas: grupo, título y una línea que explica la página."""
    import html
    parts = ['<div class="lz-head">']
    if eyebrow:
        parts.append(f'<p class="lz-eyebrow">{html.escape(eyebrow)}</p>')
    parts.append(f'<p class="lz-title">{html.escape(title)}</p>')
    if subtitle:
        parts.append(f'<p class="lz-sub">{html.escape(subtitle)}</p>')
    st.markdown("".join(parts) + "</div>", unsafe_allow_html=True)


def section(title: str, icon: str | None = None, caption: str | None = None) -> None:
    st.markdown(f"### {f':material/{icon}: ' if icon else ''}{title}")
    if caption:
        st.caption(caption)


def chips(items, color: str = "orange", empty: str = "—") -> str:
    """Lista de etiquetas con el estilo de la marca (para st.markdown)."""
    items = [str(x).replace("[", "(").replace("]", ")") for x in (items or []) if str(x).strip()]
    return " ".join(f":{color}-badge[{x}]" for x in items) if items else empty


def stats(items: list[tuple]) -> None:
    """Fila de indicadores en tarjetas: (etiqueta, valor) o (etiqueta, valor, detalle)."""
    import html
    cols = st.columns(len(items))
    for col, item in zip(cols, items):
        label, value, sub = (list(item) + [None])[:3]
        with col.container(border=True, height="stretch"):
            st.markdown(f'<div class="lz-stat"><p class="lz-stat-label">{html.escape(str(label))}</p>'
                        f'<p class="lz-stat-value">{html.escape(str(value))}</p>'
                        + (f'<p class="lz-stat-sub">{html.escape(str(sub))}</p>' if sub else "") + "</div>",
                        unsafe_allow_html=True)


def actions(align: str = "left"):
    """Fila de botones, uno al lado del otro."""
    return st.container(horizontal=True, horizontal_alignment=align, gap="small", vertical_alignment="center")


def brand_chart(chart):
    """Aplica la tipografía y los colores de la marca a un gráfico de Altair."""
    return (chart.configure(font="Manrope").configure_range(category=CHART_COLORS)
            .configure_axis(grid=False, labelFontSize=12, titleFontSize=12, titleFontWeight=500)
            .configure_view(strokeWidth=0).configure_legend(orient="top", title=None, labelFontSize=12, offset=4))


def open_folder(path) -> bool:
    """Abre una carpeta en el Explorador de Windows. Devuelve False en otros sistemas."""
    Path(path).mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(path))  # noqa: S606 - carpeta local del usuario
        return True
    return False


def tracking_buttons(app: Lazarus, job_id: int, current: str | None, key: str) -> None:
    """Botones para marcar una posición: favorita, me postulé, no me gusta, ocultar."""
    row = actions()
    for status in ("favorito", "aplicado", "no_me_gusta", "no_mostrar"):
        active = current == status
        if row.button(TRACK_LABELS[status], icon=TRACK_ICONS[status], key=f"tr_{status}_{key}",
                      type="primary" if active else "secondary",
                      help="Toca otra vez para quitar la marca" if active else None):
            res = app.set_status(job_id, None if active else status)
            if res.get("files"):
                st.session_state[f"saved_{job_id}"] = res["files"]
            st.rerun()


FRESHNESS = {None: "Cualquier fecha", "day": "Últimas 24 horas", "3days": "Últimos 3 días",
             "week": "Última semana", "month": "Último mes"}


def age_label(posted_on: str | None) -> str:
    """'hoy', 'ayer', 'hace 5 días'… desde una fecha AAAA-MM-DD."""
    if not posted_on:
        return "Sin fecha"
    from datetime import date
    try:
        days = (date.today() - date.fromisoformat(posted_on)).days
    except ValueError:
        return "Sin fecha"
    return "Hoy" if days <= 0 else "Ayer" if days == 1 else f"Hace {days} días" if days < 31 else f"Hace {days // 30} meses"


EMPLOYMENT = {"full_time": "Tiempo completo", "part_time": "Part time", "contract": "Por proyecto",
              "internship": "Pasantía", "unknown": "Sin dato", None: "Sin dato"}
MODALITY = {"remote": "Remoto", "hybrid": "Híbrido", "onsite": "Presencial", "unknown": "Sin dato", None: "Sin dato"}
RUN_KINDS = {"search": "Búsqueda", "analyze": "Revisión de vacantes", "explain": "Explicaciones",
             "cv_profile_edit": "Corrección del perfil del CV",
             "cv_recalculate": "Recálculo de afinidad", "resume_source": "Recuperación de resultados",
             "cover_letter": "Carta", "cv_upload": "Carga de CV", "cv_activate": "Cambio de CV",
             "settings": "Configuración", "key_test": "Prueba de conexión",
             "company_research": "Investigación de empresa", "tailor_cv": "CV a medida",
             "job_from_url": "Posición desde un link", "interview_prep": "Guía de entrevista",
             "interview_feedback": "Práctica de entrevista", "verify_open": "Verificar posición",
             "tracking": "Seguimiento", "interview_stage": "Preparación de etapa",
             "learning_plan": "Plan de estudio", "tutor_chat": "Chat con el tutor"}
RUN_STATUS = {"ok": "Correcta", "error": "Con error", "running": "En curso"}


@st.cache_resource
def get_app() -> Lazarus:
    from .worker import Worker

    app = Lazarus(config.load())
    app.worker = Worker(app)
    app.worker.resume_pending()  # retoma ofertas sin revisar de sesiones anteriores
    return app


ASSETS = Path(__file__).parent / "assets"
ICON = str(ASSETS / "icon.png")


# Grupo del menú de cada página (se muestra arriba del título).
GROUPS = {"Mi CV": "Tu búsqueda", "Buscar empleo": "Tu búsqueda", "Vacantes recomendadas": "Tu búsqueda",
          "Mis postulaciones": "Tu búsqueda", "Carta de presentación": "Prepárate", "Preparar entrevista": "Prepárate",
          "Qué pide el mercado": "Prepárate", "Tutor Lazarus": "Prepárate", "Configuración": "Ajustes",
          "Actividad y diagnóstico": "Ajustes"}


def page(title: str, subtitle: str | None = None, show_title: bool = True) -> Lazarus:
    st.set_page_config(page_title=f"Lazarus · {title}", page_icon=ICON, layout="wide")
    st.logo(ICON, icon_image=ICON, size="large")
    st.markdown(_CSS, unsafe_allow_html=True)
    app = get_app()
    sidebar(app)
    retry_prompt(app)
    if show_title:
        header(title, subtitle, GROUPS.get(title))
    return app


def sidebar(app: Lazarus) -> None:
    with st.sidebar:
        cv = app.active_cv()
        st.caption("CV activo")
        st.write(cv["filename"] if cv else "Sin CV")
        st.caption("Uso del plan este mes")
        for service, label in SERVICE_LABELS.items():
            s = usage.status(app.db, app.cfg)[service]
            st.progress(min(s["ratio"], 1.0), text=f"{label}: {s['ratio']:.0%}")
            if s["blocked"]:
                st.error(f"{label}: se agotó el plan del mes.")
            elif s["warn"]:
                st.warning(f"{label}: queda poco plan este mes.")
        if app.log.debug:
            st.warning("Diagnóstico detallado activo. Desactívalo en Configuración al terminar.")
        work_status(app)
        auth = st.session_state.get("claude_auth")
        if auth is None and resolve_binary(app.cfg["claude"]["binary"]):
            auth = st.session_state["claude_auth"] = auth_status(app.cfg["claude"]["binary"])
        if st.session_state.get("claude_login") or (auth and not auth["logged_in"]):
            st.divider()
            claude_panel(app, key="sidebar")
        st.divider()
        if st.button("Cerrar Lazarus", icon=":material/power_settings_new:", use_container_width=True):
            close_dialog(app)


@st.dialog("Cerrar Lazarus")
def close_dialog(app: Lazarus) -> None:
    """Cierra el servidor y todos los procesos que abrió (Claude incluido): no quedan procesos huérfanos."""
    worker = getattr(app, "worker", None)
    running = worker.active() if worker else []
    if running:
        st.warning(f"Hay {len(running)} tareas en curso. Si cierras ahora se interrumpen; las vacantes sin revisar "
                   "se retoman la próxima vez que abras Lazarus.", icon=":material/warning:")
    else:
        st.write("Se cierra Lazarus y todos los procesos que abrió.")
    row = actions()
    if row.button("Cerrar ahora", type="primary", icon=":material/power_settings_new:"):
        lifecycle.shutdown("botón Cerrar Lazarus")
        st.success("Lazarus se cerró. Ya puedes cerrar esta pestaña.", icon=":material/check_circle:")
        st.stop()
    if row.button("Cancelar"):
        st.rerun()


@st.fragment(run_every=3)
def work_status(app: Lazarus) -> None:
    """Estado del trabajo en segundo plano. Se actualiza solo cada 3 segundos."""
    worker = getattr(app, "worker", None)
    if not worker:
        return
    for t in worker.active():
        st.divider()
        st.caption("Trabajando en segundo plano")
        label = t.params.get("keyword") or t.params.get("label") or f"búsqueda {t.search_id}"
        if t.total:
            st.progress(t.done / t.total, text=f"{t.stage} ({label}): {t.done} de {t.total}")
        else:
            st.progress(0.0, text=f"{t.stage} ({label})...")
    recent = [t for t in worker.tasks.values() if t.status == "error" and t.finished and time.time() - t.finished < 600]
    for t in recent[-1:]:
        st.error(f"{t.stage}: {(t.error or '')[:300]}" + (f"\n\nCódigo de referencia: {t.run_id[:8]}" if t.run_id else ""))
        if t.auth_error:
            st.session_state["claude_auth"] = {"supported": True, "logged_in": False, "email": None}


def task_box(app: Lazarus, key: str, busy_text: str) -> str | None:
    """Muestra el estado de una tarea en segundo plano. Devuelve "busy", "error", "done" o None."""
    t = app.worker.latest_for_key(key)
    if not t:
        return None
    if t.active:
        st.info(f"{busy_text}... Puedes seguir usando Lazarus.", icon=":material/hourglass_top:")
        return "busy"
    if t.status == "error":
        st.error(f"No se pudo completar: {t.error}" + (f" (código de referencia {t.run_id[:8]})" if t.run_id else ""))
        if t.auth_error:
            st.session_state["claude_auth"] = {"supported": True, "logged_in": False, "email": None}
        return "error"
    return "done"


@st.fragment(run_every=3)
def watch_tasks(app: Lazarus, keys: list[str]) -> None:
    """Actualiza la página cuando termina una tarea en segundo plano de esta página."""
    busy = {k for k in keys if (t := app.worker.latest_for_key(k)) and t.active}
    prev = st.session_state.get("_watch_busy", set())
    st.session_state["_watch_busy"] = busy
    if prev - busy:
        st.rerun(scope="app")


def render_research(r: dict) -> None:
    st.markdown(f"#### :material/apartment: Sobre la empresa")
    st.caption(f"Investigado el {fmt_local(r.get('created_at'), '%Y-%m-%d')}")
    if r.get("ambiguity"):
        st.warning(r["ambiguity"])
    st.write(r.get("summary", ""))
    rows = [("Qué hace", r.get("what_they_do")), ("Tamaño y ubicaciones", r.get("size_and_locations")),
            ("Cultura y opiniones de empleados", r.get("culture_and_reviews"))]
    for label, text in rows:
        if text:
            st.markdown(f"**{label}:** {text}")
    for label, items in (("Productos y tecnología", r.get("products_and_tech")), ("Noticias recientes", r.get("recent_news")),
                         ("Señales de alerta", r.get("red_flags")), ("Preguntas para la entrevista", r.get("questions_to_ask"))):
        if items:
            st.markdown(f"**{label}**\n" + "\n".join(f"- {x}" for x in items))
    if r.get("sources"):
        st.caption("Fuentes: " + " · ".join(f"[{s['title'] or s['url']}]({s['url']})" for s in r["sources"][:8]))


PERIOD_LABELS = {"month": "mensual", "year": "anual"}
CONFIDENCE = {"high": ("Confianza alta", "green"), "medium": ("Confianza media", "orange"),
              "low": ("Confianza baja", "red")}


def render_salary(app: Lazarus, r: dict, key) -> None:
    """Remuneración bruta sugerida, con selector de moneda y conversión."""
    src = (r.get("currency") or "USD").upper()
    period = PERIOD_LABELS.get(r.get("period"), "mensual")
    label, color = CONFIDENCE.get(r.get("confidence"), CONFIDENCE["low"])
    st.caption(f"Investigado el {fmt_local(r.get('created_at'), '%Y-%m-%d')} · :{color}[{label}]")
    options = list(dict.fromkeys([src, "USD", *fx.CURRENCIES]))
    a, b = st.columns([1, 2], vertical_alignment="bottom")
    dst = a.selectbox("Ver en moneda", options, key=f"salary_ccy_{key}",
                      format_func=lambda c: f"{c} · {fx.CURRENCIES.get(c, c)}")
    table = None
    if dst != src:
        try:
            table = fx.rates(app.db)
        except fx.FxError as exc:
            b.warning(f"{exc}. Se muestran los montos en {src}.")
            dst = src
    conv = (lambda v: fx.convert(v, src, dst, table)) if table else (lambda v: v)
    if table and conv(1) is None:
        b.warning(f"No hay cotización para {dst}. Se muestran los montos en {src}.")
        dst, conv = src, (lambda v: v)
    stats([("Sugerido para pedir", fx.fmt_money(conv(r.get("ask")), dst)),
           ("Rango bajo", fx.fmt_money(conv(r.get("range_low")), dst)),
           ("Mediana", fx.fmt_money(conv(r.get("range_mid")), dst)),
           ("Rango alto", fx.fmt_money(conv(r.get("range_high")), dst))])
    note = f"Montos **brutos** en período {period}"
    if dst != src:
        note += (f", convertidos desde {src} con la cotización oficial de referencia "
                 f"({(table or {}).get('updated') or 'sin fecha'}). Original: {fx.fmt_money(r.get('ask'), src)} sugerido")
        if "ARS" in (src, dst):
            note += ". En Argentina el tipo de cambio del mercado (MEP, blue) puede ser bastante distinto al oficial"
    st.caption(note + ".")
    if r.get("summary"):
        st.write(r["summary"])
    if r.get("ask_reasoning"):
        st.markdown(f"**Por qué ese monto:** {r['ask_reasoning']}")
    if r.get("negotiation_tips"):
        st.markdown("**Cómo plantearlo en la entrevista**\n" + "\n".join(f"- {t}" for t in r["negotiation_tips"]))
    if r.get("caveats"):
        st.markdown("**A tener en cuenta**\n" + "\n".join(f"- {t}" for t in r["caveats"]))
    points = r.get("data_points") or []
    if points:
        titles = {s["url"]: s["title"] for s in r.get("sources", [])}
        rows = [{"Fuente": "Vacantes que encontraste" if p["source_url"] == "vacantes" else (titles.get(p["source_url"]) or p["source_url"]),
                 "Enlace": None if p["source_url"] == "vacantes" else p["source_url"],
                 "Fecha": p.get("date") or "Sin fecha",
                 "Monto": " a ".join(fx.fmt_money(v, p.get("currency") or "") for v in (p.get("amount_low"), p.get("amount_high"))
                                     if v is not None) or "—",
                 "Período": PERIOD_LABELS.get(p.get("period"), p.get("period") or "—"),
                 "Últimos 6 meses": "Sí" if p.get("recent") else "No",
                 "Nota": p.get("note") or ""} for p in points]
        st.markdown("**Datos usados**")
        st.dataframe(rows, hide_index=True, use_container_width=True,
                     column_config={"Enlace": st.column_config.LinkColumn("Enlace", display_text="Abrir")})
    st.caption("Es una referencia para negociar, no una oferta. Verifica las cifras en las fuentes.")


def claude_panel(app: Lazarus, key: str = "main") -> bool:
    """Estado de la sesión de Claude con botón para iniciar sesión. Devuelve True si hay sesión."""
    binary = app.cfg["claude"]["binary"]
    login: LoginProcess | None = st.session_state.get("claude_login")
    if login and not login.done:
        st.info("Se abrió el navegador. Inicia sesión con tu cuenta de Claude y aprueba el acceso. "
                "Después vuelve a esta pestaña.")
        for url in login.urls()[:1]:
            st.link_button("Si el navegador no se abrió, haz clic aquí", url)
        row = actions()
        if row.button("Ya aprobé el acceso", key=f"done_{key}", type="primary"):
            st.rerun()
        if row.button("Cancelar", key=f"cancel_{key}"):
            login.cancel()
            st.session_state.pop("claude_login", None)
            st.rerun()
        return False
    if login and login.done:
        st.session_state.pop("claude_login", None)
        st.session_state.pop("claude_auth", None)
        if login.returncode != 0:
            st.error("No se completó el inicio de sesión. " + " ".join(login.lines[-3:]))

    status = st.session_state.get("claude_auth") or auth_status(binary)
    st.session_state["claude_auth"] = status
    if status["logged_in"]:
        who = f" como {status['email']}" if status.get("email") else ""
        st.success(f"Sesión iniciada{who}.", icon=":material/check_circle:")
        row = actions()
        test = row.button("Probar conexión", key=f"test_{key}", icon=":material/network_check:")
        if row.button("Iniciar sesión de nuevo", key=f"relogin_{key}", icon=":material/login:"):
            _start_login(binary)
        if test:
            with st.spinner("Probando..."):
                r = test_call(binary, model=app.cfg["claude"].get("model"))
            (st.success if r["ok"] else st.error)(r["message"])
            if not r["ok"] and "auth" in r["message"].lower():
                st.session_state["claude_auth"] = {**status, "logged_in": False}
        return True
    st.warning("No hay una sesión activa de Claude.", icon=":material/key_off:")
    if not status.get("supported", True):
        st.caption(status.get("detail", ""))
    if st.button("Iniciar sesión en Claude", key=f"login_{key}", type="primary"):
        _start_login(binary)
    return False


def _start_login(binary: str) -> None:
    try:
        st.session_state["claude_login"] = LoginProcess(binary)
        st.session_state.pop("claude_auth", None)
        st.rerun()
    except Exception as exc:  # noqa: BLE001
        st.error(f"No pude iniciar el inicio de sesión: {exc}")


def show_error(exc: BaseException, what: str) -> None:
    rid = run_id_of(exc)
    if isinstance(exc, ClaudeAuthError) or isinstance(exc.__cause__, ClaudeAuthError):
        st.error(f"**{what}** — la sesión de Claude venció.")
        st.session_state["claude_auth"] = {"supported": True, "logged_in": False, "email": None}
        claude_panel(get_app(), key="error")
        return
    msg = f"**{what}** — {exc}"
    if rid:
        msg += f"\n\nCódigo de referencia: `{rid[:8]}`. El detalle está en **Actividad y diagnóstico**."
        st.session_state["selected_run"] = rid
    st.error(msg)


def run_note(run_id: str | None) -> None:
    if run_id:
        st.caption(f"Código de referencia: `{run_id[:8]}`")


# ------------------------------------------------------------ reintentos con confirmación
def fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} millones de tokens"
    if n >= 1000:
        return f"{round(n / 1000):,} mil tokens".replace(",", ".")
    return f"{n} tokens"


def ask_retry(kind: str, **data) -> None:
    """Pide confirmación antes de un reintento que consume tokens o plan. Se muestra en el próximo ciclo."""
    st.session_state["retry_request"] = {"kind": kind, **data}


def retry_prompt(app: Lazarus) -> None:
    """Muestra el aviso de reintento pendiente, si hay uno. Llamar una vez por página."""
    req = st.session_state.pop("retry_request", None)
    if req:
        _retry_dialog(app, req)


@st.dialog("¿Quieres reintentar?", width="medium")
def _retry_dialog(app: Lazarus, req: dict) -> None:
    kind = req["kind"]
    model = app.claude.model_for("extract_job") if hasattr(app.claude, "model_for") else ""
    if kind == "analysis":
        est = app.analysis_estimate(req["search_id"])
        if not est["jobs"]:
            st.info("No quedan vacantes pendientes de revisar.")
            return
        how = "según tus últimas revisiones" if est["measured"] else "estimado por el largo de las vacantes"
        st.markdown(f"**{est['jobs']} vacantes** no se pudieron revisar. Reintentar usa Claude "
                    f"({model}) una vez por vacante: cerca de **{fmt_tokens(est['tokens'])}** ({how}).")
        st.caption("Si fallaron por un límite de uso de tu plan de Claude, conviene esperar antes de reintentar.")
    elif kind == "sources":
        names = req["labels"]
        est = app.estimate(req["sources"], req["params"].get("max_pages"), max(1, len(req["params"].get("zones") or [])))
        plan = app.cfg["usage"]
        cost = []
        if est["brightdata"]:
            cost.append(f"hasta {est['brightdata'] / plan['brightdata_monthly']:.1%} del plan de LinkedIn, Indeed y Glassdoor")
        if est["firecrawl"]:
            cost.append(f"hasta {est['firecrawl'] / plan['firecrawl_monthly']:.1%} del plan de portales")
        st.markdown(f"Fallaron estas fuentes: **{', '.join(names)}**. Buscar de nuevo en ellas"
                    + (f" usa {' y '.join(cost)}" if cost else " no usa tus planes de búsqueda")
                    + ", y Claude revisará las vacantes nuevas que aparezcan.")
    else:  # repeat
        st.markdown("Esta búsqueda ya se hizo hace poco y se usaron esos resultados **sin consumo**. "
                    "Buscar de nuevo consulta otra vez las fuentes y Claude revisa las vacantes nuevas.")
    row = actions()
    if row.button("Sí, reintentar", type="primary", icon=":material/refresh:"):
        if kind == "analysis":
            app.retry_failed_analysis(req["search_id"])
            app.worker.submit_analysis(req["search_id"])
        else:
            params = dict(req["params"], force=True)
            if kind == "sources":
                params["sources"] = req["sources"]
            st.session_state["search_task"] = app.worker.submit_search(**params)
        st.rerun()
    if row.button("No, dejarlo así"):
        st.rerun()
