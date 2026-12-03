import pandas as pd
import streamlit as st

from lazarus.services import BD_SOURCES, COUNTRY_NAMES, SOURCE_LABELS, WEB
from lazarus.sources.public_sources import SOURCES as PUBLIC_SOURCES
from lazarus.search_filters import PORTAL_KINDS, SECTORS
from lazarus.db import fmt_local
from lazarus.languages import LEVEL_LABELS as LANG_LEVEL_LABELS, LEVELS as LANG_LEVELS, NAMES as LANG_NAMES, from_cv
from lazarus.ui import FRESHNESS, LEVEL_LABELS, actions, ask_retry, fmt_tokens, page, section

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

# ------------------------------------------------------------- plantillas de búsqueda
# Cada filtro tiene una clave fija: una plantilla guarda esos valores y los vuelve a cargar.
# «Publicadas: última semana» se guarda como período relativo: se cuenta desde el día en que buscas.
PRESET_KEYS = ["f_keyword", "f_location", "f_country", "f_zones", "f_incl_loc", "f_sector", "f_level", "f_fresh",
               "f_work", "f_lang_on", "f_lang_es", "f_lang_en", "f_lang_pt", "f_agencies", "f_government",
               "f_specialists", "f_public_limit", "f_max_pages", "portal_scope", "f_title_filter"]


def preset_values() -> dict:
    values = {k: st.session_state[k] for k in PRESET_KEYS if k in st.session_state}
    values.update({k: v for k, v in st.session_state.items() if isinstance(k, str) and k.startswith("src_")})
    term = (st.session_state.get("f_keyword") or "").strip().lower()
    if term and f"related_{term}" in st.session_state:
        values["related"] = st.session_state[f"related_{term}"]
    return values


pending_preset = st.session_state.pop("_apply_preset", None)
if pending_preset:  # se aplica antes de dibujar los filtros
    related_saved = pending_preset.pop("related", None)
    for k, v in pending_preset.items():
        st.session_state[k] = v
    term = (pending_preset.get("f_keyword") or "").strip().lower()
    if term and related_saved is not None:
        st.session_state[f"related_{term}"] = related_saved
        st.session_state[f"related_extra_{term}"] = related_saved

presets = app.presets()
if presets:
    with st.container(border=True):
        a, b, c = st.columns([3, 1, 1], vertical_alignment="bottom")
        chosen_preset = a.selectbox("Plantilla de búsqueda", list(presets), index=None,
                                    placeholder="Elige una plantilla para cargar sus filtros",
                                    help="Carga los filtros guardados. Los períodos como «Última semana» se "
                                         "cuentan desde hoy, no desde el día en que guardaste la plantilla.")
        if b.button("Cargar", icon=":material/upload:", disabled=not chosen_preset, use_container_width=True):
            st.session_state["_apply_preset"] = dict(presets[chosen_preset]["values"])
            st.toast(f"Plantilla «{chosen_preset}» cargada.", icon=":material/check_circle:")
            st.rerun()
        if c.button("Eliminar", icon=":material/delete:", disabled=not chosen_preset, use_container_width=True):
            app.delete_preset(chosen_preset)
            st.rerun()


def default(key: str, value):
    """Valor inicial de un filtro sin pisar lo que eligió el usuario o una plantilla."""
    st.session_state.setdefault(key, value)
    return key


# ------------------------------------------------------------------ qué busca
section("Qué buscas", "manage_search")
box = st.container(border=True)
with box:
    a, b = st.columns([2, 1])
    keyword = a.text_input("Puesto o palabras clave", placeholder="Ejemplo: soporte cloud junior",
                           key=default("f_keyword", ""))
    sector = b.selectbox("Área del trabajo", list(SECTORS), format_func=SECTORS.get, key=default("f_sector", "general"),
                         help="Con un área elegida, Lazarus interpreta el puesto dentro de esa área (por ejemplo, "
                              "SOC en Tecnología es ciberseguridad) y oculta las vacantes de otras áreas.")


def related_box(term: str, area: str) -> list[str]:
    """Analiza el puesto y propone puestos similares (por ejemplo, SOC → Security Analyst)."""
    term = term.strip()
    if not term:
        return []
    failed = st.session_state.setdefault("related_failed", set())
    info = app.related_titles(term, sector=area)
    if not info["ai"] and (term, area) not in failed:
        try:
            with st.spinner("Analizando el puesto para buscar también posiciones similares..."):
                info = app.related_titles(term, use_ai=True, sector=area)
        except Exception:  # noqa: BLE001 - sin sesión de Claude se usan solo las equivalencias locales
            failed.add((term, area))
    if info.get("meaning"):
        st.caption(f":material/psychology: {info['meaning']}")
    key = f"related_{term.lower()}"
    extra = st.session_state.get(f"related_extra_{term.lower()}") or []
    options = list(dict.fromkeys(info["titles"] + list(extra) + list(st.session_state.get(key) or [])))
    default(key, info["titles"])
    picked = st.multiselect(
        "Puestos similares que también se buscan", options, key=key, accept_new_options=True,
        placeholder="Agrega otros nombres del puesto",
        help="Las empresas publican el mismo trabajo con nombres distintos. LinkedIn, Indeed y los portales "
             "los buscan en una sola consulta (no aumenta el consumo). Quita los que no te interesen o escribe otros.")
    if (term, area) in failed and not info["titles"]:
        st.caption("No pude analizar el puesto con Claude. Puedes escribir nombres similares a mano.")
    return picked


with box:
    related = related_box(keyword, sector)
c1, c2 = box.columns(2)
location = c1.text_input("Ciudad o región", placeholder="Ejemplo: Buenos Aires, Guadalajara o Bogotá",
                         key=default("f_location", ""))
country = c2.selectbox("País", list(COUNTRIES), format_func=COUNTRIES.get, key=default("f_country", ""))
zones_text = box.text_area("Zonas o localidades (opcional, una por línea)", height=90,
                           placeholder="CABA\nZona Norte\nZona Oeste", key=default("f_zones", ""),
                           help="Escribe las alternativas donde puedes trabajar. Si indicas zonas, se filtra por ellas; "
                                "la ciudad se usa como contexto. Hasta 10 zonas por búsqueda.")
zones = list(dict.fromkeys(z.strip() for z in zones_text.splitlines() if z.strip()))
include_location = box.checkbox("Incluir la ciudad o zona en las palabras de búsqueda", key=default("f_incl_loc", True),
                                help="Además del filtro de ubicación del portal, agrega la ubicación al texto que se busca.")
profile = (app.active_cv() or {}).get("profile") or {}
cv_level = profile.get("seniority")
level_opts = (["auto"] if cv_level else []) + ["intern", "junior", "mid", "senior", "lead", "any"]
if st.session_state.get("f_level") not in level_opts:
    st.session_state.pop("f_level", None)
c1, c2 = box.columns(2)
level_choice = c1.selectbox(
    "Nivel de experiencia", level_opts, key=default("f_level", level_opts[0]),
    format_func=lambda k: f"Según mi CV ({LEVEL_LABELS[cv_level]})" if k == "auto" else "Cualquier nivel" if k == "any" else LEVEL_LABELS[k],
    help="Lazarus pide a LinkedIn posiciones de ese nivel. En todas las fuentes oculta las que piden más "
         "experiencia de la que tienes.")
level = cv_level if level_choice == "auto" else None if level_choice == "any" else level_choice
freshness = c2.selectbox("Publicadas", list(FRESHNESS), format_func=FRESHNESS.get, key=default("f_fresh", "month"),
                         help="LinkedIn filtra por fecha al buscar. En las demás fuentes Lazarus filtra con la fecha "
                              "que aparece en cada posición. El período se cuenta desde el día en que buscas.")
WORK_OPTS = {"remote": "Remoto", "hybrid": "Híbrido", "onsite": "Presencial", "part_time": "Part time"}
work = box.pills("Modalidad y jornada", list(WORK_OPTS), selection_mode="multi", format_func=WORK_OPTS.get,
                 key=default("f_work", []),
                 help="Elige una o varias. Sin selección, busca todo. «Part time» se combina con las demás: "
                      "por ejemplo, Remoto + Part time = remotos de medio tiempo.") or []
modalities = [w for w in work if w != "part_time"]
part_time = "part_time" in work
if modalities != ["remote"]:
    box.caption("Indica una ciudad o zona: esta búsqueda incluye trabajo presencial o híbrido. "
                "Solo se mostrarán las ofertas cuya ubicación coincida, además de las remotas si las incluyes. "
                "Las zonas se comparan por su nombre; agrega localidades concretas si el portal no usa el nombre de tu zona.")

# Idioma que pide el puesto: oculta vacantes que exigen un idioma o un nivel que no tienes.
mine_cv = from_cv(profile.get("languages"))
lang_on = box.toggle("Filtrar por idioma que pide el puesto", key=default("f_lang_on", True),
                     help="Oculta las vacantes que exigen como obligatorio un idioma que no manejas o un nivel mayor "
                          "al tuyo. Los idiomas «deseables» no ocultan la vacante. Los niveles salen de tu CV; "
                          "puedes ajustarlos.")
my_languages = None
if lang_on:
    cols = box.columns(3)
    my_languages = {}
    for col, code in zip(cols, ("es", "en", "pt")):
        my_languages[code] = col.selectbox(
            f"Mi {LANG_NAMES[code].lower()}", LANG_LEVELS, format_func=LANG_LEVEL_LABELS.get,
            key=default(f"f_lang_{code}", mine_cv.get(code, "none")))
    box.caption("Las vacantes que exigen otros idiomas (francés, alemán...) también se ocultan.")

# ---------------------------------------------------------------- dónde buscar
section("Dónde buscar", "travel_explore")
where = st.container(border=True)
include_agencies = where.checkbox("Incluir consultoras de empleo", key=default("f_agencies", True))
include_government = where.checkbox("Incluir portales gubernamentales", key=default("f_government", False),
                                    help="Busca también en bolsas públicas de empleo del país elegido. "
                                         "Solo se pueden leer las ofertas accesibles públicamente.")
prefer_specialists = where.checkbox("Priorizar portales especializados en el área elegida", key=default("f_specialists", True),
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
    if col.checkbox(SOURCE_LABELS[s], disabled=not ok, key=default(f"src_{s}", ok), help=status[s]["why"] or None) and ok:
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
        if cols[index % 3].checkbox(SOURCE_LABELS[source], disabled=not ok,
                                   key=default(f"src_{source}", ok), help=status[source]["why"] or None) and ok:
            chosen.append(source)
    public_limit = st.slider("Máximo de vacantes por portal conectado", 5, 50, step=5, key=default("f_public_limit", 25),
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
    max_pages = b.slider("Cuántas ofertas leer de los portales", 5, 50, step=5,
                         key=default("f_max_pages", app.cfg["firecrawl"]["max_scrapes"]),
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
title_filter = st.checkbox(
    "Ahorrar consumo de Claude: no revisar vacantes que no tienen relación con el puesto", key=default("f_title_filter", True),
    help="Antes de enviar cada vacante a Claude, Lazarus descarta las que no mencionan el puesto ni los puestos "
         "similares en el título, ni el término buscado en la descripción. Desmárcalo si buscas algo muy general.")
force = st.checkbox("Buscar de nuevo aunque hice esta misma búsqueda hace poco", value=False)
with st.popover("Guardar estos filtros como plantilla", icon=":material/bookmark_add:"):
    st.caption("Guarda todos los filtros de esta página para lanzar la misma búsqueda otro día. "
               "Los períodos («Última semana») se cuentan desde el día en que buscas.")
    preset_name = st.text_input("Nombre de la plantilla", placeholder="Ejemplo: SOC remoto semanal",
                                value=keyword.strip()[:40])
    if st.button("Guardar plantilla", type="primary", icon=":material/save:"):
        try:
            saved = app.save_preset(preset_name, preset_values())
            st.toast(f"Plantilla «{saved}» guardada.", icon=":material/check_circle:")
        except ValueError as exc:
            st.error(str(exc))
row = actions()
go = row.button("Buscar", type="primary", icon=":material/search:")
if parts:
    row.caption("Esta búsqueda usa " + " y ".join(parts) + ".")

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
    st.session_state["search_task"] = app.worker.submit_search(
        keyword=keyword, location=location, country=country, sources=chosen, force=force,
        all_portals=all_portals, max_pages=max_pages, level=level,
        freshness=freshness, modalities=modalities, part_time=part_time, zones=zones,
        include_location_in_query=include_location, strict_location=True, sector=sector,
        include_agencies=include_agencies, include_government=include_government,
        prefer_specialists=prefer_specialists, public_limit=public_limit,
        related_titles=related, title_filter=title_filter, languages=my_languages)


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
                st.session_state["claude_auth"] = {"supported": True, "logged_in": False, "email": None}
                st.page_link("views/0_Inicio.py", label="Iniciar sesión en Claude", icon=":material/key:")
        elif any(r["status"] == "pending" for r in t.results.values()):
            st.info("Ya puedes ver las vacantes encontradas. Algunas fuentes siguen preparando resultados.")
        elif any(r["status"] == "error" for r in t.results.values()):
            st.warning("Búsqueda terminada con algunas fuentes sin resultados por un error.")
        else:
            st.success("Búsqueda terminada.")
        if t.summary.get("reused"):
            st.write("Uso los resultados de la misma búsqueda que hiciste hace poco (sin consumo).")
        for s, r in t.results.items():
            if r["status"] == "ok":
                msg = f"{SOURCE_LABELS[s]}: {r['found']} ofertas ({r['new']} nuevas)."
                if r["found"] == 0:
                    msg += why_empty(r.get("diag", {}))
                if r.get("diag", {}).get("other_area"):
                    msg += f" Se descartaron {r['diag']['other_area']} de otra área (sin enviarlas a Claude)."
                if r.get("discarded"):
                    msg += f" {r['discarded']} ya las habías eliminado: no se vuelven a mostrar."
                if r.get("diag", {}).get("off_topic"):
                    msg += (f" Se descartaron {r['diag']['off_topic']} sin relación con el puesto, "
                            "sin enviarlas a Claude.")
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
            st.write(f"Revisión: {a['ok']} ofertas útiles, {a['not_job']} páginas que no eran ofertas, "
                     f"{a['duplicates']} repetidas, {a['failed']} que no se pudieron revisar."
                     + (f" Consumo de Claude: {fmt_tokens(a['tokens'])}." if a.get("tokens") else ""))
        if not t.active and t.kind == "search":
            failed_sources = [s for s, r in t.results.items() if r["status"] == "error"]
            retry = actions()
            if failed_sources and retry.button("Reintentar las fuentes con error", icon=":material/refresh:",
                                               key=f"retry_src_{t.id}"):
                ask_retry("sources", params=t.params, sources=failed_sources,
                          labels=[SOURCE_LABELS[s] for s in failed_sources])
                st.rerun(scope="app")
            if t.search_id and app.analysis_estimate(t.search_id)["jobs"] and retry.button(
                    "Reintentar las vacantes sin revisar", icon=":material/refresh:", key=f"retry_an_{t.id}"):
                ask_retry("analysis", search_id=t.search_id)
                st.rerun(scope="app")
            if t.summary.get("reused") and retry.button("Buscar de nuevo de todos modos", icon=":material/refresh:",
                                                        key=f"retry_rep_{t.id}"):
                ask_retry("repeat", params=t.params)
                st.rerun(scope="app")
        if not t.active and t.search_id:
            st.session_state["search_id"] = t.search_id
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
               "la misma búsqueda; no inicia otra en el proveedor ni usa más plan. Se recuerdan solo las dos "
               "búsquedas más recientes. Al recuperar, las vacantes nuevas se revisan y aparecen en Vacantes.")
    for pending in pending_searches:
        with st.container(border=True):
            st.write(f"**{SOURCE_LABELS.get(pending['source'], pending['source'])} · {pending['keyword']}** · "
                     f"{pending['location'] or pending['country'] or 'Cualquier país'} · "
                     f":gray[{fmt_local(pending['created_at'])}]")
            busy = any(t.active and t.search_id == pending["id"] for t in app.worker.active())
            if st.button("Volver a consultar resultados", key=f"resume_{pending['id']}_{pending['source']}",
                         disabled=busy, icon=":material/refresh:"):
                st.session_state["search_task"] = app.worker.submit_resume(pending["id"], pending["source"])
                st.rerun()
