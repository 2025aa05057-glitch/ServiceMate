"""ServiceMate chat UI. Run with:  streamlit run app.py

Sidebar: choose a synthetic customer and the SESSION DATE (the business date the
assistant believes it is), start a fresh session, or reset the demo database.
The debug panel shows the route, intents, tool calls and token use of the last turn,
which is useful for the evidence screenshots in the report.
"""
from datetime import date

import streamlit as st

from agent.conversation import ServiceMate
from config import settings
from database.db import connect
from database.seed import ensure_seeded, reset_database

st.set_page_config(page_title="ServiceMate", page_icon="⚡")
st.title("⚡ ServiceMate")
st.caption("Electricity customer-service assistant (synthetic data only)")

ensure_seeded()
with connect() as conn:
    customers = [row[0] for row in conn.execute("SELECT customer_id FROM customers ORDER BY customer_id")]

with st.sidebar:
    customer_id = st.selectbox("Customer ID (synthetic)", customers)
    session_date = st.date_input("Session date", value=date(2026, 11, 15))
    new_session = st.button("Start a fresh session")
    show_debug = st.checkbox("Show debug panel", value=True)
    st.caption(f"LLM: {settings.llm_provider} / {settings.model_name}  \nNLU: {settings.nlu_method}  \n"
               f"Orchestration: {settings.orchestration}  \nReplies: {settings.response_mode}")
    if st.button("Reset demo database"):
        reset_database()
        st.session_state.clear()
        st.rerun()

key = f"{customer_id}|{session_date.isoformat()}"
if new_session or st.session_state.get("bot_key") != key:
    try:
        bot = ServiceMate(customer_id, session_date.isoformat(), resume=not new_session)
    except Exception as exc:  # e.g. missing API key
        st.error(f"Could not start ServiceMate: {exc}")
        st.stop()
    st.session_state.bot = bot
    st.session_state.bot_key = key
    st.session_state.chat = bot.history() or []
    st.session_state.chat.append({"role": "assistant", "content": bot.opening_message()})
    st.session_state.pop("last", None)

bot = st.session_state.bot
for message in st.session_state.chat:
    st.chat_message(message["role"]).write(message["content"])

if prompt := st.chat_input("How can I help you today?"):
    st.session_state.chat.append({"role": "user", "content": prompt})
    st.chat_message("user").write(prompt)
    with st.spinner("Thinking..."):
        result = bot.handle(prompt)
    st.session_state.chat.append({"role": "assistant", "content": result.reply})
    st.chat_message("assistant").write(result.reply)
    st.session_state.last = result

if show_debug and st.session_state.get("last"):
    with st.expander("Debug: last turn", expanded=False):
        st.json(st.session_state.last.to_dict())
