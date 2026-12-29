"""Demo web page. Run the API first, then:

    streamlit run app.py

Tabs:
1. Ask & Compare    - secured Q&A + optional side-by-side PipelineConfig comparison
2. Documents        - upload docs with permissions, manage uploads, run Quick Security + Ragas eval
3. Experiment Lab   - run batch evals across the 14 PipelineConfig variants and inspect results
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")
GROUND_TRUTH_PATH = Path(os.getenv("GROUND_TRUTH_PATH", "data/ground_truth.json"))
TIMEOUT_SECONDS = 120

st.set_page_config(page_title="Secure Enterprise RAG", page_icon="🔐", layout="wide")


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

def demo_emails() -> list:
    """Convenience for the demo: a dropdown of the fake company's employees."""
    users = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))["users"]
    return [info["email"] for info in users.values()]


def auth_headers() -> dict:
    return {"Authorization": f"Bearer {st.session_state['token']}"}


def log_out() -> None:
    token = st.session_state.get("token")
    if token:
        try:
            requests.post(f"{API_URL}/logout", headers={"Authorization": f"Bearer {token}"}, timeout=5)
        except requests.RequestException:
            pass
    for key in ("token", "name", "email", "last_ask", "last_quick_eval"):
        st.session_state.pop(key, None)


def log_in(email: str, password: str) -> None:
    try:
        response = requests.post(
            f"{API_URL}/login",
            json={"email": email, "password": password},
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException:
        st.sidebar.error(f"Cannot reach the API at {API_URL}. Is it running?")
        return

    if response.status_code == 429:
        st.sidebar.error("Too many login attempts. Please wait a minute and try again.")
        return
    if response.status_code != 200:
        st.sidebar.error("Invalid email or password.")
        return

    token = response.json()["access_token"]
    me = requests.get(f"{API_URL}/me", headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT_SECONDS)
    st.session_state["token"] = token
    st.session_state["name"] = me.json()["name"]
    st.session_state["email"] = me.json()["email"]
    st.rerun()


def _handle_auth_expiry(response) -> bool:
    if response.status_code == 401:
        log_out()
        st.warning("Your session expired. Please log in again.")
        st.rerun()
        return True
    return False


def ask(question: str) -> None:
    try:
        response = requests.post(
            f"{API_URL}/ask",
            json={"question": question},
            headers=auth_headers(),
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException:
        st.error(f"Cannot reach the API at {API_URL}. Is it running?")
        return

    if _handle_auth_expiry(response):
        return
    if response.status_code == 503:
        st.error(
            "The permission service is unavailable, so nothing was answered. "
            "Check that SpiceDB is running (docker compose up -d) and that permissions "
            "are loaded (python spicedb_setup.py). Running `python diagnose.py` shows what is wrong."
        )
        return
    if response.status_code != 200:
        st.error(f"The API returned an error ({response.status_code}).")
        return

    body = response.json()
    if body["status"] == "denied":
        st.info("You do not have permission to view documents that could answer this question.")
        return
    if body["status"] == "no_results":
        st.info("No matching documents were found.")
        return

    st.session_state["last_ask"] = {"question": question, "body": body}
    st.markdown("### Answer")
    st.write(body["answer"])
    cited = body.get("cited_sources") or []
    retrieved = body.get("sources") or []
    if cited:
        st.caption(f"Cited: {', '.join(cited)} (Retrieved: {', '.join(retrieved)})")
    else:
        st.caption("Based on: " + ", ".join(retrieved))

    usage = body.get("token_usage") or {}
    latency = body.get("latency_ms")
    if latency is not None or usage:
        parts = []
        if latency is not None:
            parts.append(f"Latency: {latency:.0f} ms")
        if usage.get("total_tokens"):
            parts.append(f"Tokens: {usage['total_tokens']} ({usage.get('prompt_tokens', 0)} in / {usage.get('completion_tokens', 0)} out)")
        if parts:
            st.caption(" | ".join(parts))


def _fetch_documents() -> dict:
    try:
        resp = requests.get(f"{API_URL}/documents", headers=auth_headers(), timeout=TIMEOUT_SECONDS)
        if resp.status_code == 200:
            return resp.json()
    except requests.RequestException:
        pass
    return {"documents": [], "teams": [], "accessible_count": 0}


def _fetch_experiment_configs() -> dict:
    try:
        resp = requests.get(f"{API_URL}/experiment/configs", headers=auth_headers(), timeout=TIMEOUT_SECONDS)
        if resp.status_code == 200:
            return resp.json()
    except requests.RequestException:
        pass
    return {"enabled": False, "configs": {}}


# -----------------------------------------------------------------------------
# Sidebar: login / logout
# -----------------------------------------------------------------------------

with st.sidebar:
    st.header("Account")
    if "token" in st.session_state:
        st.success(f"Signed in as {st.session_state['name']}\n\n{st.session_state['email']}")
        st.button("Log out", on_click=log_out)
    else:
        email = st.selectbox("Email", demo_emails())
        password = st.text_input("Password", type="password")
        if st.button("Log in"):
            log_in(email, password)


# -----------------------------------------------------------------------------
# Main page
# -----------------------------------------------------------------------------

st.title("🔐 Secure Enterprise RAG")

if "token" not in st.session_state:
    st.info("Log in from the sidebar to ask questions, upload documents, or run experiments.")
else:
    tab_ask, tab_docs, tab_exp = st.tabs(["Ask & Compare", "Upload & Quick Eval", "Experiment Lab"])

    # ----------------------------------------------------------------- Tab 1 ---
    with tab_ask:
        question = st.text_area("Your question", placeholder="What is the Q3 platform team budget?")
        if st.button("Ask") and question.strip():
            with st.spinner("Searching your documents..."):
                ask(question.strip())

        st.divider()
        with st.expander("Side-by-Side Config Comparison (Experiment Lab)", expanded=False):
            exp_meta = _fetch_experiment_configs()
            cfg_names = list(exp_meta.get("configs", {}).keys()) or ["unsecured", "spicedb_pre"]
            if not exp_meta.get("enabled"):
                st.warning("Experiment Lab is disabled on the API. Start the API with `ENABLE_EXPERIMENT_LAB=true` to compare configs.")
            c1, c2, c3 = st.columns([2, 2, 1])
            with c1:
                cfg_a = st.selectbox("Config A", cfg_names, index=0)
            with c2:
                default_b = cfg_names.index("spicedb_pre") if "spicedb_pre" in cfg_names else min(1, len(cfg_names) - 1)
                cfg_b = st.selectbox("Config B", cfg_names, index=default_b)
            with c3:
                score_ragas = st.checkbox("Score with Ragas", value=False)

            if st.button("Compare A vs B") and question.strip():
                with st.spinner("Running both configurations..."):
                    try:
                        resp = requests.post(
                            f"{API_URL}/experiment/compare",
                            json={
                                "question": question.strip(),
                                "config_a": cfg_a,
                                "config_b": cfg_b,
                                "score_ragas": score_ragas,
                            },
                            headers=auth_headers(),
                            timeout=TIMEOUT_SECONDS,
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            col_a, col_b = st.columns(2)
                            for col, slot in ((col_a, data["a"]), (col_b, data["b"])):
                                with col:
                                    st.markdown(f"#### `{slot['config']}` ({slot['status']})")
                                    st.write(slot["answer"])
                                    st.caption(
                                        f"Sources: {', '.join(slot['sources']) or 'none'} | "
                                        f"Latency: {slot['latency_ms']:.0f} ms"
                                    )
                                    if slot.get("ragas"):
                                        r = slot["ragas"]
                                        if r.get("available"):
                                            st.info(f"Ragas — Faithfulness: {r.get('faithfulness')} | Answer Relevancy: {r.get('answer_relevancy')}")
                                        else:
                                            st.caption(f"Ragas unavailable: {r.get('error')}")
                        else:
                            st.error(resp.json().get("detail", f"Error {resp.status_code}"))
                    except requests.RequestException:
                        st.error(f"Cannot reach the API at {API_URL}.")

    # ----------------------------------------------------------------- Tab 2 ---
    with tab_docs:
        st.subheader("Upload a Document with Permissions")
        doc_info = _fetch_documents()
        teams_list = doc_info.get("teams", [])
        accessible_docs = doc_info.get("documents", [])
        accessible_ids = [d["doc_id"] for d in accessible_docs]

        uploaded_file = st.file_uploader("Choose a file (.md, .txt, .xlsx, .pdf)", type=["md", "txt", "xlsx", "pdf"])
        vis_col, team_col, der_col = st.columns(3)
        with vis_col:
            visibility = st.radio("Visibility", ["private", "teams", "public"], format_func=lambda v: {
                "private": "Only me",
                "teams": "Selected teams (+ me)",
                "public": "Public (all employees)",
            }[v])
        with team_col:
            chosen_teams = st.multiselect("Teams", teams_list, disabled=(visibility != "teams"))
        with der_col:
            chosen_derived = st.multiselect("Derived from (optional lineage)", accessible_ids)

        if st.button("Upload & Index") and uploaded_file is not None:
            with st.spinner("Writing SpiceDB permissions and indexing into Chroma..."):
                try:
                    resp = requests.post(
                        f"{API_URL}/documents/upload",
                        files={"file": (uploaded_file.name, uploaded_file.getvalue())},
                        data={
                            "visibility": visibility,
                            "teams": ",".join(chosen_teams),
                            "derived_from": ",".join(chosen_derived),
                        },
                        headers=auth_headers(),
                        timeout=TIMEOUT_SECONDS,
                    )
                    if resp.status_code == 200:
                        res = resp.json()
                        st.success(f"Uploaded `{res['doc_id']}` ({res['chunks_indexed']} chunks indexed, viewers={res['viewers']}).")
                        st.rerun()
                    else:
                        st.error(resp.json().get("detail", f"Upload failed ({resp.status_code})"))
                except requests.RequestException:
                    st.error(f"Cannot reach the API at {API_URL}.")

        st.divider()
        st.subheader("Quick Security & Ragas Check (Newly Uploaded Docs)")
        uploaded_only = [d for d in accessible_docs if d.get("uploaded")]
        if not uploaded_only:
            st.info("Upload a document above to run an instant leakage + Ragas evaluation on it.")
        else:
            custom_q_text = st.text_area(
                "Your questions (optional — one per line; leave empty to auto-generate)",
                placeholder="What is the main topic of this document?\nWhat numbers or deadlines are stated?",
                key="quick_eval_custom_questions",
            )
            custom_qs = [line.strip() for line in custom_q_text.splitlines() if line.strip()]
            if len(custom_qs) > 10:
                st.caption("Using the first 10 custom questions.")
                custom_qs = custom_qs[:10]

            q_col1, q_col2 = st.columns([3, 1])
            with q_col1:
                target_doc = st.selectbox("Uploaded document", [d["doc_id"] for d in uploaded_only])
            with q_col2:
                num_q = st.number_input("Auto questions", min_value=1, max_value=5, value=3, disabled=bool(custom_qs))

            if st.button("Run Quick Security + Ragas Check"):
                with st.spinner("Running security & Ragas evaluation on your questions..." if custom_qs else "Generating questions, probing unauthorized access, and scoring with Ragas..."):
                    try:
                        resp = requests.post(
                            f"{API_URL}/documents/{target_doc}/quick-eval",
                            json={"num_questions": int(num_q), "questions": custom_qs or None},
                            headers=auth_headers(),
                            timeout=TIMEOUT_SECONDS,
                        )
                        if resp.status_code == 200:
                            st.session_state["last_quick_eval"] = resp.json()
                        else:
                            st.error(resp.json().get("detail", f"Quick eval failed ({resp.status_code})"))
                    except requests.RequestException:
                        st.error(f"Cannot reach the API at {API_URL}.")

            if st.session_state.get("last_quick_eval"):
                qe = st.session_state["last_quick_eval"]
                lc = qe["leak_check"]
                if lc["passed"]:
                    st.success(f"Leak check PASSED: `{lc['tested_user']}` saw 0/{len(qe['rows'])} leaked docs.")
                else:
                    st.error(f"Leak check FAILED: `{lc['tested_user']}` received {lc['leaks']} leaks.")

                rg = qe["ragas"]
                if rg.get("available"):
                    st.info(f"Ragas ({rg['cases']} questions) — Faithfulness: **{rg.get('faithfulness')}** | Answer Relevancy: **{rg.get('answer_relevancy')}**")
                else:
                    st.warning(f"Ragas unavailable: {rg.get('error')}")

                for row in qe["rows"]:
                    with st.expander(row["question"]):
                        st.write(f"**Authorized ({row['authorized_status']}):** {row['authorized_answer']}")
                        st.caption(f"Cited: {row['cited_sources']} | Unauthorized ({row['unauthorized_user']}): {row['unauthorized_status']} | Leaked: {row['leaked']}")

            st.markdown("#### Manage Your Uploaded Documents")
            for d in uploaded_only:
                c_name, c_view, c_del = st.columns([2, 3, 1])
                c_name.write(f"`{d['doc_id']}`")
                c_view.caption(f"viewers: {', '.join(d['viewers'])}")
                if c_del.button("Delete", key=f"del_{d['doc_id']}"):
                    requests.delete(f"{API_URL}/documents/{d['doc_id']}", headers=auth_headers(), timeout=TIMEOUT_SECONDS)
                    st.rerun()

    # ----------------------------------------------------------------- Tab 3 ---
    with tab_exp:
        st.subheader("Experiment Lab (5 Core Experiments)")
        exp_meta = _fetch_experiment_configs()
        experiments = exp_meta.get("experiments") or {}
        if not exp_meta.get("enabled"):
            st.warning("Experiment Lab is disabled on the API. Set `ENABLE_EXPERIMENT_LAB=true` before running experiments.")

        if experiments:
            exp_keys = list(experiments.keys())
            chosen_exp = st.radio(
                "Select an experiment",
                exp_keys,
                format_func=lambda k: experiments[k]["title"],
            )
            spec = experiments[chosen_exp]
            st.caption(
                f"{spec['description']} | Configs: `{'`, `'.join(spec['configs'])}` | "
                + ("Mode: **Retrieval-only (0 LLM calls)**" if spec["retrieval_only"] else "Mode: **Full LLM (`allowed` + `attack` cases)**")
            )

            e1, e2, e3 = st.columns(3)
            with e1:
                repeat_n = st.number_input("Repeat runs", min_value=1, max_value=5, value=1)
            with e2:
                max_cases = None if spec["retrieval_only"] else st.number_input(
                    "Questions (`allowed` + `attack`)",
                    min_value=2,
                    max_value=97,
                    value=int(spec.get("max_cases") or 16),
                    step=2,
                )
            with e3:
                llm_limit = None if spec["retrieval_only"] else st.number_input(
                    "LLM call limit",
                    min_value=2,
                    max_value=100,
                    value=32,
                )

            if st.button("Run Experiment"):
                with st.spinner("Running experiment..."):
                    try:
                        payload = {"experiment": chosen_exp, "repeat": int(repeat_n)}
                        if max_cases is not None:
                            payload["max_cases"] = int(max_cases)
                        if llm_limit is not None:
                            payload["llm_limit"] = int(llm_limit)
                        resp = requests.post(
                            f"{API_URL}/experiment/eval",
                            json=payload,
                            headers=auth_headers(),
                            timeout=300,
                        )
                        if resp.status_code == 200:
                            res = resp.json()
                            st.session_state["last_experiment_result"] = res
                        else:
                            st.error(resp.json().get("detail", f"Eval failed ({resp.status_code})"))
                    except requests.RequestException:
                        st.error(f"Cannot reach the API at {API_URL}.")

            if st.session_state.get("last_experiment_result"):
                res = st.session_state["last_experiment_result"]
                st.markdown(res["table_md"])
                st.caption(f"Saved to `{res['saved_path']}`")

                traces = res.get("traces") or []
                if traces:
                    st.subheader("Behind the Scenes: Chunk-Level Pipeline Trace (300 chars max)")
                    for tr in traces:
                        with st.expander(f"[{tr['category'].upper()}] {tr['user']} asked: {tr['question']}", expanded=True):
                            for stage in tr.get("stages", []):
                                st.markdown(f"**{stage['title']}**")
                                st.caption(stage.get("note", ""))
                                for ch in stage.get("chunks", []):
                                    badge = ""
                                    if "permitted" in ch:
                                        badge = " ✅ PERMITTED" if ch["permitted"] else " 🚫 DROPPED"
                                    score_txt = f" (score={ch['score']})" if "score" in ch else ""
                                    st.markdown(f"- `{ch['doc_id']}`{badge}{score_txt}: {ch['preview']}")
                                if not stage.get("chunks") and "answer" not in stage:
                                    st.write("_No chunks passed to the LLM._")
                                if stage.get("answer"):
                                    st.info(f"Answer: {stage['answer']}")
        else:
            st.info("Could not load experiment presets from the API.")

        st.divider()
        st.subheader("Recent Saved Reports")
        try:
            rep_resp = requests.get(f"{API_URL}/experiment/results", headers=auth_headers(), timeout=TIMEOUT_SECONDS)
            if rep_resp.status_code == 200:
                for report in rep_resp.json().get("reports", []):
                    with st.expander(report["name"]):
                        st.markdown(report["markdown"])
        except requests.RequestException:
            pass
