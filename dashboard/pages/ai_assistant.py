"""Streamlit-Seite für den KICAGEM KI-Assistenten."""

import streamlit as st
from api_client import APIClient

st.set_page_config(page_title="KICAGEM KI-Assistent", page_icon="🤖", layout="wide")
st.title("🤖 KICAGEM Gebäude- & Energie-Assistent (Ollama)")

client = APIClient()

if "chat_messages" not in st.session_state:
    st.session_state.chat_messages = []

if st.sidebar.button("Chat-Verlauf löschen", use_container_width=True):
    st.session_state.chat_messages = []
    st.rerun()

# Schnell-Buttons für typische Aufgaben
cols = st.columns(3)
presets = [
    "Vergleiche alle Räume hinsichtlich CO₂.",
    "Erstelle einen Tagesbericht für Gebäude A.",
    "Wo besteht aktuell Optimierungspotenzial?",
]
selected_preset = None
for col, text in zip(cols, presets):
    if col.button(text, use_container_width=True):
        selected_preset = text

for msg in st.session_state.chat_messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

prompt = st.chat_input("Frage zu Raumklima, Auffälligkeiten, Prognosen oder Berichten stellen...")
user_input = selected_preset or prompt

if user_input:
    st.session_state.chat_messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    with st.chat_message("assistant"):
        with st.spinner("Analysiere Sensordaten mit gemma4:e2b..."):
            response = client.session.post(
                f"{client.base_url}/api/chat",
                json={"messages": st.session_state.chat_messages},
                timeout=90,
            )
            if not response.ok:
                st.error(f"API-Fehler ({response.status_code}): {response.text}")
                st.stop()
            reply = response.json()["reply"]
            st.markdown(reply)

    st.session_state.chat_messages.append({"role": "assistant", "content": reply})