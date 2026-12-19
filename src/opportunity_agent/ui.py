import os
from typing import Any

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")
st.set_page_config(page_title="Opportunity Agent", layout="wide")
st.title("Opportunity Agent")
st.caption("Evidence-based job and freelance matching · deterministic baseline · optional free-tier LLM")


def _load_stored_profile() -> dict[str, Any] | None:
    try:
        response = requests.get(f"{API_URL}/profile", timeout=5)
        if response.ok:
            return response.json()
    except requests.RequestException:
        pass
    return None


def _source_line(source: dict[str, Any]) -> str:
    if source.get("url"):
        return str(source["url"])
    return f"{source.get('provider') or ''}:{source.get('company') or ''}:{source.get('board_or_slug') or ''}"


def _parse_sources(raw: str) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("https://"):
            sources.append({"company": "Unknown", "url": line})
            continue
        parts = [p.strip() for p in line.split(":")]
        parts += [""] * (3 - len(parts))
        sources.append({"provider": parts[0] or None, "company": parts[1] or "Unknown",
                        "board_or_slug": parts[2]})
    return sources


stored = _load_stored_profile()
saved = (stored or {}).get("profile") or {}
with st.sidebar:
    st.header("Your profile")
    if stored:
        st.caption("Loaded your saved search profile.")
    headline = st.text_input("Headline", saved.get("headline", "Applied AI/ML Engineer"), key="headline")
    skills_raw = st.text_area(
        "Skills (comma-separated)",
        ", ".join(saved.get("skills") or ["Python", "PyTorch", "TensorFlow", "NLP", "computer vision", "RAG", "LLMs", "FastAPI", "Docker", "MLflow"]),
        key="skills",
    )
    experience = st.text_area(
        "Experience summary",
        saved.get("experience", "Project-based AI/ML work; deep learning, computer vision, NLP, RAG and agentic applications."),
        key="experience",
    )
    roles_raw = st.text_input(
        "Preferred roles",
        ", ".join(saved.get("preferred_roles") or ["AI/ML Engineer", "Data Scientist", "Applied Scientist"]),
        key="preferred_roles",
    )
    locations_raw = st.text_input(
        "Locations", ", ".join(saved.get("location_preferences") or ["India", "Remote"]), key="locations",
    )
    work_types_raw = st.text_input(
        "Preferred work types",
        ", ".join(saved.get("preferred_work_types") or ["full-time", "contract", "freelance"]),
        key="work_types",
    )
    min_score = st.slider(
        "Minimum match score", 0.0, 1.0, float(saved.get("minimum_match_score", 0.25)), 0.05, key="min_score",
    )
    sources_raw = st.text_area(
        "Discovery sources (one per line: provider:company:slug, or a board URL)",
        "\n".join(_source_line(s) for s in (stored or {}).get("sources") or []),
        key="discovery_sources",
        help="Saved with your profile and fetched on every discovery run.",
    )
    profile: dict[str, Any] = {"headline": headline, "skills": [x.strip() for x in skills_raw.split(",") if x.strip()],
           "experience": experience, "preferred_roles": [x.strip() for x in roles_raw.split(",") if x.strip()],
           "location_preferences": [x.strip() for x in locations_raw.split(",") if x.strip()],
           "preferred_work_types": [x.strip() for x in work_types_raw.split(",") if x.strip()],
           "minimum_match_score": min_score}
    if st.button("Save profile and sources"):
        try:
            r = requests.put(f"{API_URL}/profile", json={"profile": profile, "sources": _parse_sources(sources_raw)}, timeout=15)
            if r.ok: st.success("Profile saved. Discovery runs will reuse it.")
            else: st.error(r.text)
        except requests.RequestException as e: st.error(str(e))
left, right = st.columns(2)
with left:
    st.subheader("Add opportunity")
    with st.form("manual_opportunity"):
        title = st.text_input("Title")
        company = st.text_input("Company")
        url = st.text_input("HTTPS URL")
        kind = st.selectbox("Type", ["job", "freelance", "contract", "internship"])
        location = st.text_input("Location", "Remote")
        description = st.text_area("Description", height=180)
        submitted = st.form_submit_button("Save opportunity")
        if submitted:
            payload: dict[str, Any] = {"title": title, "company": company or "Unknown", "url": url, "description": description,
                       "opportunity_type": kind, "location": location, "source": "manual", "skills": []}
            try:
                r = requests.post(f"{API_URL}/opportunities", json=payload, timeout=15)
                if r.ok: st.success(r.json())
                else: st.error(r.text)
            except requests.RequestException as e: st.error(str(e))
with right:
    st.subheader("Discover from public ATS boards")
    with st.form("ingest"):
        provider = st.selectbox("Provider", ["greenhouse", "lever"])
        company_name = st.text_input("Display company name")
        slug = st.text_input("Board token / company slug")
        ingest_submit = st.form_submit_button("Fetch public listings")
        if ingest_submit:
            try:
                ingest_payload: dict[str, Any] = {"provider": provider, "company": company_name, "board_or_slug": slug}
                r = requests.post(f"{API_URL}/ingest", json=ingest_payload, timeout=60)
                if r.ok: st.success(r.json())
                else: st.error(r.text)
            except requests.RequestException as e: st.error(str(e))
st.divider()


def _mark(opportunity_id: int, state: str | None) -> None:
    try:
        r = requests.patch(f"{API_URL}/opportunities/{opportunity_id}/mark", json={"state": state}, timeout=15)
        if r.ok:
            if state == "dismissed":
                st.session_state["ranked_rows"] = [
                    row for row in st.session_state.get("ranked_rows", [])
                    if row["opportunity"]["id"] != opportunity_id
                ]
            st.success("Saved." if state else "Mark cleared.")
        else: st.error(r.text)
    except requests.RequestException as e: st.error(str(e))


def _show_rows(rows: list[dict[str, Any]]) -> None:
    if not rows: st.info("No opportunities yet. Add one or ingest a public board.")
    for row in rows:
        op, match = row["opportunity"], row["match"]
        with st.expander(f"{match['score']:.0%} · {op['title']} — {op['company']} · {op['opportunity_type']}"):
            st.markdown(f"[{op['title']}]({op['url']})")
            mark_cols = st.columns(3)
            if mark_cols[0].button("Shortlist", key=f"short_{op['id']}"): _mark(op["id"], "shortlisted")
            if mark_cols[1].button("Dismiss", key=f"dismiss_{op['id']}"): _mark(op["id"], "dismissed")
            if mark_cols[2].button("Clear mark", key=f"clear_{op['id']}"): _mark(op["id"], None)
            st.write(match["rationale"])
            st.write("Matched skills:", ", ".join(match["matched_skills"]) or "None detected")
            st.write("Potential gaps:", ", ".join(match["missing_skills"]) or "None listed")
            if match["risks"]: st.warning(" · ".join(match["risks"]))
            st.caption(match["recommended_action"])
            status = st.selectbox(
                "Pipeline status",
                ["saved", "applied", "screening", "interview", "offer", "rejected", "withdrawn"],
                key=f"app_status_{op['id']}",
            )
            if st.button("Save to pipeline", key=f"app_save_{op['id']}"):
                try:
                    r = requests.post(f"{API_URL}/applications", json={"opportunity_id": op["id"], "status": status}, timeout=15)
                    if r.ok: st.success("Saved to your pipeline.")
                    else: st.error(r.text)
                except requests.RequestException as e: st.error(str(e))
            if st.button("Draft application", key=f"draft_{op['id']}"):
                try:
                    r = requests.post(f"{API_URL}/applications/draft", json={"opportunity_id": op["id"], "profile": profile}, timeout=60)
                    if r.ok:
                        body = r.json()
                        st.caption(f"Draft ({body['source']}): {body['subject']}")
                        st.text_area("Draft", body["draft"], height=220, key=f"draft_text_{op['id']}")
                    else: st.error(r.text)
                except requests.RequestException as e: st.error(str(e))


if st.button("Rank all opportunities", type="primary"):
    try:
        response = requests.post(f"{API_URL}/rank", params={"limit": 500}, json=profile, timeout=60)
        response.raise_for_status()
        st.session_state["ranked_rows"] = response.json()
        st.session_state["results_caption"] = "Ranked opportunities (dismissed listings excluded)"
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
st.subheader("Application pipeline")
if st.button("Show pipeline"):
    try:
        apps = requests.get(f"{API_URL}/applications", timeout=15).json()
        opps = {o["id"]: o for o in requests.get(f"{API_URL}/opportunities", timeout=15).json()}
        if not apps: st.info("No applications tracked yet. Rank opportunities and save one to the pipeline.")
        for app in apps:
            opp = opps.get(app["opportunity_id"], {})
            label = f"{opp.get('title', 'Opportunity')} — {opp.get('company', '')}".strip(" —")
            st.write(f"**{app['status']}** · {label}" + (f" · applied {app['applied_at']}" if app.get("applied_at") else ""))
            if app.get("notes"): st.caption(app["notes"])
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
if st.button("Run discovery now (saved profile + sources)"):
    try:
        response = requests.post(f"{API_URL}/discovery/run", json={}, timeout=120)
        response.raise_for_status()
        body = response.json()
        st.session_state["discovery_sources"] = body["sources"]
        st.session_state["ranked_rows"] = body["results"]
        st.session_state["results_caption"] = "Discovery results (dismissed listings excluded)"
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
# Results persist in session state so they survive button reruns (marks,
# pipeline saves, draft edits) instead of vanishing after the fetching click.
if st.session_state.get("discovery_sources"):
    for source_result in st.session_state["discovery_sources"]:
        st.write(source_result)
if st.session_state.get("ranked_rows") is not None:
    st.subheader("Results")
    if st.session_state.get("results_caption"): st.caption(st.session_state["results_caption"])
    _show_rows(st.session_state["ranked_rows"])
