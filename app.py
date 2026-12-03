"""Lazarus: punto de entrada. Define el menú y los nombres de las páginas."""
import os

import streamlit as st

from lazarus import config, lifecycle

if os.getenv("LAZARUS_LAUNCHER") == "1" and not lifecycle.watchdog_running():
    # Instalado: al cerrar todas las pestañas, Lazarus termina solo (con sus procesos hijos).
    lifecycle.start_watchdog(float(config.load().get("app", {}).get("auto_close_minutes", 3)))

pages = {
    "Tu búsqueda": [
        st.Page("views/0_Inicio.py", title="Inicio", icon=":material/home:", default=True),
        st.Page("views/1_CV.py", title="Mi CV", icon=":material/description:"),
        st.Page("views/2_Buscar.py", title="Buscar empleo", icon=":material/travel_explore:"),
        st.Page("views/3_Vacantes.py", title="Vacantes recomendadas", icon=":material/work:"),
        st.Page("views/9_Seguimiento.py", title="Mis postulaciones", icon=":material/bookmark:"),
    ],
    "Prepárate": [
        st.Page("views/4_Carta.py", title="Carta de presentación", icon=":material/edit_note:"),
        st.Page("views/8_Entrevista.py", title="Preparar entrevista", icon=":material/forum:"),
        st.Page("views/5_Mercado.py", title="Qué pide el mercado", icon=":material/insights:"),
        st.Page("views/10_Tutor.py", title="Tutor Lazarus", icon=":material/school:"),
    ],
    "Ajustes": [
        st.Page("views/6_Configuracion.py", title="Configuración", icon=":material/settings:"),
        st.Page("views/7_Corridas.py", title="Actividad y diagnóstico", icon=":material/monitoring:"),
    ],
}
st.navigation(pages).run()
