"""ResearchIQ Streamlit frontend (Phase 1 placeholder)."""

import streamlit as st


def main() -> None:
    st.set_page_config(page_title="ResearchIQ", page_icon="🔎")
    st.title("ResearchIQ")
    st.write(
        "A lightweight AI-powered research platform that gathers web sources "
        "and generates structured, source-supported reports."
    )
    st.text_input("Research topic", placeholder="e.g. Solid-state batteries")
    st.button("Research", disabled=True, help="Coming in a later phase.")


main()
