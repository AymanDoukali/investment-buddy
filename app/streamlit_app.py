import streamlit as st

st.set_page_config(page_title="Investment Buddy", layout="wide")

pg = st.navigation(
    [
        st.Page("pages/portefeuille.py", title="Portefeuille", icon="📊"),
        st.Page("pages/donnees_brutes.py", title="Données brutes", icon="🗂️"),
        st.Page("pages/synchronisation.py", title="Synchronisation", icon="🔄"),
    ]
)
pg.run()
