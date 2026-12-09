import pandas as pd
import streamlit as st

from lazarus.services import BD_SOURCES, COUNTRY_NAMES, SOURCE_LABELS, WEB
from lazarus.sources.public_sources import SOURCES as PUBLIC_SOURCES
from lazarus.search_filters import PORTAL_KINDS, SECTORS
from lazarus.ui import FRESHNESS, LEVEL_LABELS, actions, local_time, page, section

app = page("Buscar empleo", "Elige qué buscas y dónde. La búsqueda sigue en segundo plano aunque cambies de página.")
COUNTRIES = {"": "Cualquiera", **COUNTRY_NAMES}


def why_empty(diag: dict) -> str:
    """Explica en palabras simples por qué una fuente no trajo ofertas."""
    if not diag:
        return ""
    if diag.get("records", 0) == 0:
        return " La fuente no encontró resultados para esta búsqueda."
    parts = []
    if diag.get("errors"):
        parts.append(f"{diag['errors']} resultados con error ({', '.join(diag.get('error_samples', []))})")
    if diag.get("unmapped"):
        parts.append(f"{diag['unmapped']} resultados que Lazarus no pudo leer")
    return (" " + "; ".join(parts) + ". El detalle está en Actividad y diagnóstico.") if parts else ""

if not app.active_cv():
    st.info("Sube tu CV en **Mi CV** para ver qué posiciones te convienen después de buscar.", icon=":material/description:")

# ------------------------------------------------------------------ qué busca
section("Qué buscas", "manage_search")
box = st.container(border=True)
with box:
    keyword = st.text_input("Puesto o palabras clave", placeholder="Ejemplo: soporte cloud junior")
exp_a, exp_b = box.columns(2)
expand_titles = exp_a.checkbox("Incluir puestos similares", value=True,
    help="Busca también títulos equivalentes. Ej.: «SOC» incluye «security analyst» y «analista de seguridad».")
expand_ai = exp_b.checkbox("Sugerir más puestos con IA", value=False,
    help="El asistente de IA propone títulos relacionados. Usa una llamada extra al asistente (consume algo del plan).")
c1, c2 = box.columns(2)
location = c1.text_input("Ciudad o región", placeholder="Ejemplo: Buenos Aires, Guadalajara o Bogotá")
country = c2.selectbox("País", list(COUNTRIES), format_func=COUNTRIES.get)
zones_text = box.text_area("Zonas o localidades (opcional, una por línea)", height=90,
                           placeholder="CABA\nZona Norte\nZona Oeste",
                           help="Escribe las alternativas donde puedes trabajar. Si indicas zonas, se filtra por ellas; "
                                "la ciudad se usa como contexto. Hasta 10 zonas por búsqueda.")
zones = list(dict.fromkeys(z.strip() for z in zones_text.splitlines() if z.strip()))
include_location = box.checkbox("Incluir la ciudad o zona en las palabras de búsqueda", value=True,
                                help="Además del filtro de ubicación del portal, agrega la ubicación al texto que se busca.")
sector = box.selectbox("Área del trabajo", list(SECTORS), format_func=SECTORS.get)
cv_level = ((app.active_cv() or {}).get("profile") or {}).get("seniority")
level_opts = (["auto"] if cv_level else []) + ["intern", "junior", "mid", "senior", "lead", "any"]
c1, c2 = box.columns(2)
level_choice = c1.selectbox(
    "Nivel de experiencia", level_opts,
    format_func=lambda k: f"Según mi CV ({LEVEL_LABELS[cv_level]})" if k == "auto" else "Cualquier nivel" if k == "any" else LEVEL_LABELS[k],
    help="Lazarus pide a LinkedIn posiciones de ese nivel. En todas las fuentes oculta las que piden más "
         "experiencia de la que tienes.")
level = cv_level if level_choice == "auto" else None if level_choice == "any" else level_choice
freshness = c2.selectbox("Publicadas", list(FRESHNESS), index=list(FRESHNESS).index("month"),
                         format_func=FRESHNESS.get,
                         help="LinkedIn filtra por fecha al buscar. En las demás fuentes Lazarus filtra con la fecha "
                              "que aparece en cada posición.")
WORK_OPTS = {"remote": "Remoto", "hybrid": "Híbrido", "onsite": "Presencial", "part_time": "Part time"}
work = box.pills("Modalidad y jornada", list(WORK_OPTS), selection_mode="multi", format_func=WORK_OPTS.get,
                help="Elige una o varias. Sin selección, busca todo. «Part time» se combina con las demás: "
                     "por ejemplo, Remoto + Part time = remotos de medio tiempo.") or []
modalities = [w for w in work if w != "part_time"]
part_time = "part_time" in work
LANGS = {"es": "Español", "en": "Inglés", "pt": "Portugués"}
languages = box.multiselect("Idioma de la vacante", list(LANGS), format_func=LANGS.get, placeholder="Cualquiera",
                            help="Filtra por el idioma en que está escrita la publicación. Vacío = cualquiera. "
                                 "Las de idioma no detectado se muestran igual.")
if modalities != ["remote"]:
    box.caption("Indica una ciudad o zona: esta búsqueda incluye trabajo presencial o híbrido. "
                "Solo se mostrarán las ofertas cuya ubicación coincida, además de las remotas si las incluyes. "
                "Las zonas se comparan por su nombre; agrega localidades concretas si el portal no usa el nombre de tu zona.")

# ---------------------------------------------------------------- dónde buscar
section("Dónde buscar", "travel_explore")
where = st.container(border=True)
include_agencies = where.checkbox("Incluir consultoras de empleo", value=True)
include_government = where.checkbox("Incluir portales gubernamentales", value=False,
                                    help="Busca también en bolsas públicas de empleo del país elegido. "
                                         "Solo se pueden leer las ofertas accesibles públicamente.")
prefer_specialists = where.checkbox("Priorizar portales especializados en el área elegida", value=True,
                                    disabled=sector == "general",
                                    help="Consulta primero los portales de esa área y completa con portales generales. "
                                         "Si no hay portales especializados para el área, usa los generales.")
status = app.source_status(modalities, sector)
if not country:
    status["indeed"] = {"ok": False, "why": "Elige un país concreto para buscar en Indeed."}
chosen = []
cols = where.columns([1, 1, 1, 2])
for col, s in zip(cols, BD_SOURCES + [WEB]):
    ok = status[s]["ok"]
    if col.checkbox(SOURCE_LABELS[s], value=ok, disabled=not ok, key=f"src_{s}", help=status[s]["why"] or None) and ok:
        chosen.append(s)
off = [s for s in BD_SOURCES + [WEB] if not status[s]["ok"]]
if off:
    where.caption(" · ".join(f"{SOURCE_LABELS[s]}: {status[s]['why']}" for s in off))

with where.expander("Más portales conectados directamente", expanded=True, icon=":material/rss_feed:"):
    st.caption("No necesitan claves ni usan tu plan de portales de empleo. El CV se mantiene fuera de estas consultas. "
               "La revisión de las vacantes sigue usando Claude.")
    cols = st.columns(3)
    for index, source in enumerate(PUBLIC_SOURCES):
        ok = status[source]["ok"]
        compatibility_key = f"compatible_{source}"
        if compatibility_key in st.session_state and st.session_state[compatibility_key] != ok:
            st.session_state.pop(f"src_{source}", None)
        st.session_state[compatibility_key] = ok
        if cols[index % 3].checkbox(SOURCE_LABELS[source], value=ok, disabled=not ok,
                                   key=f"src_{source}", help=status[source]["why"] or None) and ok:
            chosen.append(source)
    public_limit = st.slider("Máximo de vacantes por portal conectado", 5, 50, 25, 5,
                            help="Limita cuántas vacantes de cada uno de estos portales se envían a revisión. "
                                 "Las fuentes remotas se activan cuando la modalidad elegida incluye Remoto.")

domains = app.list_domains()
active = [d for d in domains if d["enabled"]]
all_portals = st.session_state.get("portal_scope") == "todos"
in_country = app.selected_domains("" if all_portals else country, sector, include_agencies, include_government)
with where.expander(f"Portales de empleo de la región · se usarán {len(in_country)} de {len(active)} activos", icon=":material/language:"):
    a, b = st.columns(2)
    scope = a.radio("Qué portales usar", ["pais", "todos"], horizontal=False, key="portal_scope",
                    format_func=lambda k: f"Los de {COUNTRIES.get(country) or 'cualquier país'} y los regionales" if k == "pais"
                    else "Todos los portales activos")
    all_portals = scope == "todos"
    selected = app.selected_domains("" if all_portals else country, sector, include_agencies, include_government)
    st.caption("Se usarán: " + (", ".join(d["host"] for d in selected) or "ningún portal con estos filtros"))
    max_pages = b.slider("Cuántas ofertas leer de los portales", 5, 50, app.cfg["firecrawl"]["max_scrapes"], 5,
                         help="Límite por zona o ciudad. Más ofertas o más zonas usan más del plan mensual.")
    st.caption("Desmarca un portal para no usarlo nunca. Agrega los portales que conozcas al final de la lista.")
    df = pd.DataFrame(domains)[["id", "host", "country", "enabled", "is_base", "kind", "sector"]]
    df["country"] = df["country"].map(lambda c: COUNTRIES.get(c, c) if c else "Regional")
    df["kind"] = df["kind"].map(PORTAL_KINDS)
    df["sector"] = df["sector"].map(SECTORS)
    edited = st.data_editor(
        df, hide_index=True, use_container_width=True, disabled=["id", "host", "country", "is_base", "kind", "sector"],
        column_order=["enabled", "host", "country", "kind", "sector"],
        column_config={"enabled": st.column_config.CheckboxColumn("Usar"),
                       "host": st.column_config.TextColumn("Portal"),
                       "country": st.column_config.TextColumn("País"),
                       "kind": st.column_config.TextColumn("Tipo"), "sector": st.column_config.TextColumn("Área")},
        key="domains_editor")
    changed = {int(r.id): bool(r.enabled) for r in edited.itertuples()
               if bool(r.enabled) != bool(df.loc[df["id"] == r.id, "enabled"].iloc[0])}
    if changed and st.button("Guardar cambios de portales"):
        for domain_id, enabled in changed.items():
            app.set_domain_enabled(domain_id, enabled)
        st.rerun()

    with st.form("nuevo_portal", clear_on_submit=True):
        a, b, c = st.columns([3, 2, 1])
        host = a.text_input("Agregar un portal", placeholder="ejemplo.com.mx")
        new_country = b.selectbox("País del portal", list(COUNTRIES), format_func=lambda k: COUNTRIES[k] if k else "Regional")
        new_kind = st.selectbox("Tipo de portal", list(PORTAL_KINDS), format_func=PORTAL_KINDS.get)
        new_sector = st.selectbox("Área del portal", list(SECTORS), format_func=SECTORS.get)
        c.write("")
        if c.form_submit_button("Agregar") and host:
            try:
                app.add_domain(host, new_country, new_kind, new_sector)
                st.rerun()
            except ValueError:
                st.error("Escribe solo el dominio del portal, por ejemplo: ejemplo.com.mx")

    own = [d for d in domains if not d["is_base"]]
    if own:
        labels = {d["id"]: d["host"] for d in own}
        a, b = st.columns([3, 1])
        rm = a.selectbox("Quitar un portal que agregaste", list(labels), format_func=labels.get)
        if b.button("Quitar"):
            app.delete_domain(rm)
            st.rerun()

# ---------------------------------------------------------------------- buscar
est = app.estimate(chosen, max_pages, locations=max(1, len(zones)),
                   prefer_specialists=prefer_specialists and sector != "general")
plan = app.cfg["usage"]
parts = []
if any(s in BD_SOURCES for s in chosen):
    parts.append(f"hasta {est['brightdata'] / plan['brightdata_monthly']:.1%} del plan mensual de LinkedIn, Indeed y Glassdoor")
if WEB in chosen:
    parts.append(f"hasta {est['firecrawl'] / plan['firecrawl_monthly']:.1%} del plan mensual de portales")
direct_count = sum(s in PUBLIC_SOURCES for s in chosen)
if direct_count:
    st.caption(f"Los portales conectados pueden agregar hasta {public_limit * direct_count} vacantes para revisar con Claude. "
               "Algunos feeds solo incluyen publicaciones recientes. Las respuestas se reutilizan durante 1 a 6 horas.")
# Parámetros de la búsqueda actual (sin 'force'): sirven para buscar y para guardar la plantilla.
current_params = dict(
    keyword=keyword, location=location, country=country, sources=chosen,
    all_portals=all_portals, max_pages=max_pages, level=level,
    freshness=freshness, modalities=modalities, part_time=part_time, zones=zones,
    include_location_in_query=include_location, strict_location=True, sector=sector,
    include_agencies=include_agencies, include_government=include_government,
    prefer_specialists=prefer_specialists, public_limit=public_limit,
    expand_titles=expand_titles, expand_ai=expand_ai, languages=languages)

force = st.checkbox("Buscar de nuevo aunque hice esta misma búsqueda hace poco", value=False)
row = actions()
go = row.button("Buscar", type="primary", icon=":material/search:")
if parts:
    row.caption("Esta búsqueda usa " + " y ".join(parts) + ".")

with st.expander("Guardar esta búsqueda como plantilla", icon=":material/bookmark_add:"):
    pa, pb = st.columns([4, 1], vertical_alignment="bottom")
    preset_name = pa.text_input("Nombre de la plantilla", placeholder="Ej.: SOC remoto LATAM",
                                help="Guarda estos filtros para relanzar la búsqueda más adelante sin rearmarla.")
    if pb.button("Guardar", use_container_width=True, icon=":material/save:"):
        if not keyword.strip() or not chosen:
            st.warning("Completá el puesto y al menos una fuente antes de guardar la plantilla.")
        else:
            try:
                app.save_preset(preset_name, current_params)
                st.success(f"Plantilla «{preset_name.strip()}» guardada.")
            except ValueError as exc:
                st.warning(str(exc))

presets = app.list_presets()
if presets:
    with st.expander(f"Plantillas guardadas ({len(presets)})", icon=":material/bookmarks:"):
        st.caption("Activá «Monitorear» para revisar esa búsqueda cada tanto desde «Búsquedas monitoreadas».")
        for name, p in presets.items():
            c1, c2, c3, c4 = st.columns([4, 1.4, 1, 1], vertical_alignment="center")
            c1.markdown(f"**{name}** — {p.get('keyword', '')} · {p.get('location') or ''} "
                        f"{COUNTRIES.get(p.get('country') or '', '')} · {len(p.get('sources', []))} fuentes")
            monitored_now = app.is_monitored(name)
            if c2.toggle("Monitorear", value=monitored_now, key=f"mon_tgl_{name}") != monitored_now:
                app.set_monitored(name, not monitored_now)
                st.rerun()
            if c3.button("Buscar", key=f"preset_go_{name}", type="primary", icon=":material/search:",
                         use_container_width=True):
                st.session_state["search_task"] = app.worker.submit_search(**{**p, "force": False})
                st.rerun()
            if c4.button("Borrar", key=f"preset_del_{name}", icon=":material/delete:", use_container_width=True):
                app.delete_preset(name)
                st.rerun()

monitored = app.monitored_presets()
if monitored:
    section("Búsquedas monitoreadas", "notifications_active",
            "Las que marcaste para revisar cada tanto. «Revisar ahora» relanza la búsqueda (reutilizando resultados "
            "recientes) y marca la fecha de revisión.")
    for m in monitored:
        p = m["params"]
        with st.container(border=True):
            c1, c2 = st.columns([4, 1.2], vertical_alignment="center")
            c1.markdown(f"**{m['name']}** — {p.get('keyword', '')} · {p.get('location') or ''} "
                        f"{COUNTRIES.get(p.get('country') or '', '')}")
            last = local_time(m["last_checked"]) if m.get("last_checked") else None
            c1.caption(f"Última revisión: {last}" if last else "Sin revisar todavía")
            busy = any(t.kind in ("search", "resume") for t in app.worker.active())
            if c2.button("Revisar ahora", key=f"mon_go_{m['name']}", type="primary", icon=":material/refresh:",
                         use_container_width=True, disabled=busy):
                st.session_state["search_task"] = app.worker.submit_search(**{**p, "force": False})
                app.mark_monitor_checked(m["name"])
                st.rerun()

if go:
    if not keyword.strip() or not chosen:
        st.warning("Escribe un puesto y elige al menos un lugar donde buscar.")
        st.stop()
    if modalities != ["remote"] and not (location.strip() or zones):
        st.warning("Indica una ciudad o zona para buscar trabajo presencial o híbrido.")
        st.stop()
    if len(zones) > 10:
        st.warning("Busca hasta 10 zonas por vez.")
        st.stop()
    if WEB in chosen and not selected:
        st.warning("No hay portales de la región con esos filtros. Activa alguno o quita esa fuente.")
        st.stop()
    if force:
        # Repetir una búsqueda reciente vuelve a consumir plan y a analizar: pedir confirmación.
        st.session_state["retry_pending"] = {**current_params, "force": True}
        st.rerun()
    else:
        st.session_state["search_task"] = app.worker.submit_search(**current_params, force=False)

if st.session_state.get("retry_pending"):
    kw = st.session_state["retry_pending"]
    with st.container(border=True):
        st.warning("Vas a **repetir una búsqueda** marcando «Buscar de nuevo». Esto vuelve a consumir plan "
                   "(Bright Data / Firecrawl) y a analizar vacantes con el asistente de IA. "
                   "Sin marcar esa opción, Lazarus reutiliza los resultados recientes sin gastar de más.",
                   icon=":material/warning:")
        cc = actions()
        if cc.button("Sí, buscar de nuevo", type="primary", icon=":material/refresh:"):
            st.session_state["search_task"] = app.worker.submit_search(**st.session_state.pop("retry_pending"))
            st.rerun()
        if cc.button("Cancelar", icon=":material/close:"):
            st.session_state.pop("retry_pending", None)
            st.rerun()


@st.fragment(run_every=2)
def search_progress(task_id: str) -> None:
    """Avance de la búsqueda. La búsqueda sigue aunque cambie de página."""
    t = app.worker.get(task_id)
    if not t:
        return
    active_key = f"search_was_active_{task_id}"
    if t.active:
        st.session_state[active_key] = True
    elif st.session_state.pop(active_key, False):
        st.rerun(scope="app")
    with st.container(border=True):
        if t.active:
            st.markdown(f"**{t.stage}...** Puedes ir a otras páginas: la búsqueda sigue en segundo plano.")
            st.progress(t.done / t.total if t.total else 0.0, text=f"{t.done} de {t.total}" if t.total else None)
        elif t.status == "error":
            st.error(f"{t.stage}: {t.error}" + (f"\n\nCódigo de referencia: `{t.run_id[:8]}`" if t.run_id else ""))
            if t.auth_error:
                st.session_state["llm_auth"] = {"supported": True, "logged_in": False, "email": None}
                st.page_link("views/0_Inicio.py", label="Iniciar sesión en el asistente", icon=":material/key:")
        elif any(r["status"] == "pending" for r in t.results.values()):
            st.info("Ya puedes ver las vacantes encontradas. Algunas fuentes siguen preparando resultados.")
        elif any(r["status"] == "error" for r in t.results.values()):
            st.warning("Búsqueda terminada con algunas fuentes sin resultados por un error.")
        else:
            st.success("Búsqueda terminada.")
        if t.summary.get("reused"):
            st.write("Uso los resultados de la misma búsqueda que hiciste hace poco.")
        terms = t.summary.get("terms") or []
        if len(terms) > 1:
            st.caption("También se buscaron puestos similares: " + ", ".join(f"«{x}»" for x in terms[1:]) + ".")
        for s, r in t.results.items():
            if r["status"] == "ok":
                msg = f"{SOURCE_LABELS[s]}: {r['found']} ofertas ({r['new']} nuevas)."
                if r["found"] == 0:
                    msg += why_empty(r.get("diag", {}))
                st.markdown((":green[:material/check_circle:] " if r["found"] else ":orange[:material/warning:] ") + msg)
                for warning in r.get("diag", {}).get("warnings", []):
                    st.warning(warning)
            elif r["status"] == "skipped":
                st.markdown(f":gray[:material/skip_next:] {SOURCE_LABELS[s]}: {r['message']}")
            elif r["status"] == "pending":
                st.info(f"{SOURCE_LABELS[s]} sigue preparando resultados. "
                        f"Ya se guardaron {r.get('found', 0)} ofertas de esta fuente. "
                        "Puedes volver a consultarlos en «Resultados en preparación».")
                for warning in r.get("diag", {}).get("warnings", []):
                    st.warning(warning)
            else:
                st.markdown(f":red[:material/cancel:] {SOURCE_LABELS[s]}: no se pudo buscar ({r['message']})")
        a = t.summary.get("analysis")
        if a:
            extra = f", {a['skipped']} omitidas" if a.get("skipped") else ""
            st.write(f"Revisión: {a['ok']} ofertas útiles, {a['not_job']} páginas que no eran ofertas, "
                     f"{a['duplicates']} repetidas, {a['failed']} que no se pudieron revisar{extra}.")
        if not t.active and t.search_id:
            st.session_state["search_id"] = t.search_id
            sk = app.skipped_count(t.search_id)
            if sk:
                st.caption(f"{sk} vacantes quedaron fuera del análisis (sin coincidencia de skills con tu CV, "
                           "o por el tope de vacantes por búsqueda). No se pierden: puedes analizarlas igual.")
                skey = f"analyze_skipped_{t.search_id}"
                stask = app.worker.latest_for_key(skey)
                if stask and stask.active:
                    st.info("Analizando las omitidas en segundo plano…", icon=":material/hourglass_top:")
                elif st.button(f"Analizar también las {sk} omitidas", key=f"btn_skip_{t.id}",
                               icon=":material/playlist_add_check:"):
                    app.worker.submit_call("Analizando omitidas", skey, app.analyze_skipped, t.search_id)
                    st.rerun()
            row = actions()
            if row.button("Ver las vacantes recomendadas", type="primary", icon=":material/arrow_forward:", key=f"go_{t.id}"):
                st.switch_page("views/3_Vacantes.py")
            row.download_button("Descargar informe de esta búsqueda", app.export_search(t.search_id),
                               file_name=f"lazarus_busqueda_{t.search_id}.zip", mime="application/zip",
                               key=f"dl_{t.id}")


if st.session_state.get("search_task"):
    search_progress(st.session_state["search_task"])

pending_searches = app.pending_searches()
if pending_searches:
    section("Resultados en preparación", "hourglass_top")
    st.caption("Estas fuentes aceptaron la consulta, pero todavía no terminaron. Volver a consultar recupera "
               "la misma búsqueda; no inicia otra en el proveedor.")
    for pending in pending_searches:
        with st.container(border=True):
            st.write(f"**{SOURCE_LABELS[pending['source']]} · {pending['keyword']}** · "
                     f"{pending['location'] or pending['country'] or 'Cualquier país'}")
            busy = any(t.active and t.search_id == pending["id"] for t in app.worker.active())
            if st.button("Volver a consultar resultados", key=f"resume_{pending['id']}_{pending['source']}",
                         disabled=busy, icon=":material/refresh:"):
                st.session_state["search_task"] = app.worker.submit_resume(pending["id"], pending["source"])
                st.rerun()
