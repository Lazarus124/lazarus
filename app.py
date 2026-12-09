"""Lazarus: punto de entrada. Define el menú y los nombres de las páginas."""
import streamlit as st

pages = {
    "Tu búsqueda": [
        st.Page("views/0_Inicio.py", title="Inicio", icon=":material/home:", default=True),
        st.Page("views/1_CV.py", title="Mi CV", icon=":material/description:"),
        st.Page("views/2_Buscar.py", title="Buscar empleo", icon=":material/travel_explore:"),
        st.Page("views/3_Vacantes.py", title="Vacantes recomendadas", icon=":material/work:"),
        st.Page("views/9_Seguimiento.py", title="Mis postulaciones", icon=":material/bookmark:"),
    ],
    "Prepárate": [
        st.Page("views/11_CVMedida.py", title="CV a medida", icon=":material/tune:"),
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
