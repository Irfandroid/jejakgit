"""Streamlit dashboard: chat with citations, regret list, evolution timeline."""
from __future__ import annotations

import os

import httpx
import pandas as pd
import streamlit as st

st.set_page_config(page_title="JejakGit", page_icon="🏺", layout="wide")

API = st.sidebar.text_input("API base", os.environ.get("JEJAKGIT_API", "http://localhost:8000"))
API_KEY = st.sidebar.text_input("API key", os.environ.get("JEJAKGIT_API_KEY", ""),
                                type="password")
st.sidebar.caption("Demo read-only. Jawaban dibatasi hash dari hasil retrieval.")
st.sidebar.markdown("---")
st.sidebar.markdown("**Alur:** BM25 → LLM → validator sitasi")


def _headers():
    return {"X-API-Key": API_KEY}


def get(path: str, **params):
    return httpx.get(f"{API}{path}", params=params or None, headers=_headers(),
                     timeout=30).raise_for_status().json()


def ask(question: str, k: int):
    return httpx.post(f"{API}/ask", json={"question": question, "k": k},
                      headers=_headers(), timeout=300).raise_for_status().json()


st.title("🏺 JejakGit")
st.caption("Arkeolog kode: telusuri jejak commit, ungkap alasan di balik arsitektur.")

try:
    stats = get("/stats")
except Exception as e:
    st.error(f"API tidak terjangkau di {API}: {e}")
    st.stop()

c1, c2, c3, c4 = st.columns(4)
c1.metric("Commit", stats["commits"])
c2.metric("File change", stats["files"])
c3.metric("Kandidat regret", stats["regrets"])
c4.metric("Enriched", stats["enrichment"].get("enriched", 0))
st.caption(f"Rentang: {str(stats['first'])[:10]} → {str(stats['last'])[:10]} · "
           f"{stats['authors']} author")

tab_ask, tab_regret, tab_time = st.tabs(["Tanya", "Kandidat regret", "Timeline"])

with tab_ask:
    if "history" not in st.session_state:
        st.session_state.history = []
    with st.form("ask", clear_on_submit=True):
        question = st.text_input("Pertanyaan", placeholder="kenapa Content-Length UTF-8 diperbaiki?")
        k = st.slider("Commit konteks", 3, 12, 6)
        submitted = st.form_submit_button("Tanya")
    if submitted and question.strip():
        with st.spinner("Mencari commit dan menyusun jawaban..."):
            try:
                st.session_state.history.insert(0, (question, ask(question, k)))
            except Exception as e:
                st.error(f"Gagal: {e}")
    for q, res in st.session_state.history:
        st.markdown(f"**Q:** {q}")
        snap = res.get("snapshot")
        if snap:
            st.caption(f"Snapshot: {snap['repository_id']} @ {snap['ref']} · "
                       f"{str(snap['commit_sha'])[:7]}")
        st.markdown(res["answer"])
        if res.get("degraded"):
            st.info("Jawaban ekstraktif: endpoint LLM tidak tersedia.")
        if res.get("invalid"):
            st.warning(f"{len(res['invalid'])} sitasi ditolak validator: {res['invalid']}")
        if res.get("sources"):
            with st.expander(f"Sumber ({len(res['sources'])} commit)"):
                st.dataframe(pd.DataFrame([
                    {"hash": s["hash"][:7], "tanggal": s["timestamp"][:10],
                     "intent": s["intent"], "subject": s["subject"], "skor": s["score"]}
                    for s in res["sources"]]), use_container_width=True, hide_index=True)
        st.divider()

with tab_regret:
    rows = get("/regrets")
    if not rows:
        st.info("Tidak ada kandidat regret pada rentang ini.")
    else:
        df = pd.DataFrame(rows)
        df["trigger"] = df["trigger_hash"].str[:7]
        df["fix"] = df["fix_hash"].str[:7]
        st.dataframe(df[["trigger", "fix", "canonical_path", "hours_delta",
                         "trigger_size", "trigger_subject"]],
                     use_container_width=True, hide_index=True)
        st.caption("Kandidat (heuristik SZZ-like): fix dalam 48 jam setelah commit pemicu "
                   "pada file yang sama. Hanya trigger terdekat yang ditandai.")

with tab_time:
    data = get("/timeline")
    months = pd.DataFrame(data["months"])
    hot = pd.DataFrame(data["regrets"])
    if months.empty:
        st.info("Belum ada commit.")
    else:
        merged = months.merge(hot, on="month", how="left").fillna({"regrets": 0})
        merged = merged.set_index("month")
        st.bar_chart(merged, height=420)
        st.caption("Batang = commit per bulan. Garis = kandidat regret pada bulan itu.")

    st.divider()
    st.subheader("Co-change: file yang berubah bersamaan")
    path = st.text_input("Path file", placeholder="src/requests/models.py")
    if path.strip():
        try:
            partners = get("/cochange", path=path.strip())["cochanged"]
        except Exception as e:
            st.error(f"Gagal: {e}")
            partners = []
        if partners:
            st.dataframe(pd.DataFrame([{"file": r["path"], "commit bersama": r["together"]}
                                       for r in partners]),
                         use_container_width=True, hide_index=True)
        else:
            st.info("Tidak ada file lain yang berubah bersamaan pada path ini.")
