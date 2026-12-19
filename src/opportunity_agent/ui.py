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


def _save_sources(sources: list[dict[str, Any]]) -> None:
    try:
        r = requests.put(f"{API_URL}/profile", json={"profile": profile, "sources": sources}, timeout=15)
        if r.ok: st.success("Sources updated.")
        else: st.error(r.text)
    except requests.RequestException as e: st.error(str(e))


EXAMPLE_PROFILES: list[dict[str, Any]] = [
    {
        "label": "ML Engineer (India / Remote)",
        "session": {
            "headline": "Applied AI/ML Engineer",
            "skills": "Python, PyTorch, NLP, RAG, LLMs, FastAPI",
            "experience": "Built ML and LLM applications; RAG and agentic systems.",
            "preferred_roles": "AI/ML Engineer, Data Scientist",
            "locations": "India, Remote",
            "work_types": "full-time, contract",
            "min_score": 0.25,
            "discovery_sources": "",
        },
    },
    {
        "label": "Freelance Data Scientist (Remote)",
        "session": {
            "headline": "Freelance Data Scientist",
            "skills": "Python, pandas, SQL, machine learning, dashboards",
            "experience": "Delivered analytics and ML projects for clients; clear stakeholder reporting.",
            "preferred_roles": "Data Scientist, Analytics Engineer",
            "locations": "Remote",
            "work_types": "freelance, contract",
            "min_score": 0.25,
            "discovery_sources": "",
        },
    },
]

stored = _load_stored_profile()
saved = (stored or {}).get("profile") or {}
if stored is None:
    st.info(
        "No saved profile yet. Load an example below (or fill in the sidebar), "
        "add at least one discovery source, then click **Save profile and sources**."
    )
    example_cols = st.columns(len(EXAMPLE_PROFILES))
    for i, example in enumerate(EXAMPLE_PROFILES):
        if example_cols[i].button(f"Load example: {example['label']}", key=f"example_{i}"):
            for key, value in example["session"].items():
                if value is not None:
                    st.session_state[key] = value
            st.rerun()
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
    st.subheader("Manage sources")
    current_sources = (stored or {}).get("sources") or _parse_sources(sources_raw)
    if not current_sources:
        st.caption("No saved sources yet — add one below or paste lines above and save your profile.")
    for i, src in enumerate(current_sources):
        src_cols = st.columns([3, 1])
        src_cols[0].write(_source_line(src))
        if src_cols[1].button("Remove", key=f"src_del_{i}"):
            _save_sources([s for j, s in enumerate(current_sources) if j != i])
    with st.form("add_source"):
        new_provider = st.selectbox("Provider", ["greenhouse", "lever", "auto (from URL)"])
        new_company = st.text_input("Company")
        new_slug = st.text_input("Board slug / token")
        new_url = st.text_input("Board URL (for auto-detect)")
        if st.form_submit_button("Add source"):
            if new_provider == "auto (from URL)":
                new_source: dict[str, Any] = {"company": new_company or "Unknown", "url": new_url}
            else:
                new_source = {"provider": new_provider, "company": new_company or "Unknown",
                              "board_or_slug": new_slug}
            _save_sources([*current_sources, new_source])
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


def _set_draft(opportunity_id: int, data: dict[str, Any]) -> None:
    # Drop editor widget state so the text fields re-seed from the new draft.
    st.session_state.pop(f"draft_subject_{opportunity_id}", None)
    st.session_state.pop(f"draft_body_{opportunity_id}", None)
    st.session_state[f"draft_data_{opportunity_id}"] = {
        "id": data.get("id"), "subject": data.get("subject", ""),
        "body": data.get("body", data.get("draft", "")), "source": data.get("source", "manual"),
    }


def _generate_draft(opportunity_id: int) -> None:
    try:
        r = requests.post(f"{API_URL}/applications/draft", json={"opportunity_id": opportunity_id, "profile": profile}, timeout=60)
        if r.ok: _set_draft(opportunity_id, r.json())
        else: st.error(r.text)
    except requests.RequestException as e: st.error(str(e))


def _save_draft(opportunity_id: int, subject: str, body: str) -> None:
    draft_id = (st.session_state.get(f"draft_data_{opportunity_id}") or {}).get("id")
    try:
        if draft_id:
            r = requests.patch(f"{API_URL}/applications/drafts/{draft_id}", json={"subject": subject, "body": body}, timeout=15)
        else:
            r = requests.post(f"{API_URL}/applications/drafts", json={"opportunity_id": opportunity_id, "subject": subject, "body": body, "source": "manual"}, timeout=15)
        if r.ok:
            _set_draft(opportunity_id, r.json())
            st.success("Draft saved.")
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
            draft_data = st.session_state.get(f"draft_data_{op['id']}")
            draft_cols = st.columns(2)
            if draft_cols[0].button("Draft application", key=f"draft_{op['id']}"):
                try:
                    existing = requests.get(f"{API_URL}/applications/drafts", params={"opportunity_id": op["id"]}, timeout=15)
                    existing.raise_for_status()
                    saved_drafts = existing.json()
                    if saved_drafts:
                        _set_draft(op["id"], saved_drafts[0])
                    else:
                        _generate_draft(op["id"])
                except requests.RequestException as e: st.error(str(e))
                draft_data = st.session_state.get(f"draft_data_{op['id']}")
            if draft_cols[1].button("Regenerate draft", key=f"redraft_{op['id']}"):
                _generate_draft(op["id"])
                draft_data = st.session_state.get(f"draft_data_{op['id']}")
            if draft_data:
                subject_key, body_key = f"draft_subject_{op['id']}", f"draft_body_{op['id']}"
                if subject_key not in st.session_state: st.session_state[subject_key] = draft_data["subject"]
                if body_key not in st.session_state: st.session_state[body_key] = draft_data["body"]
                st.caption(f"Draft ({draft_data.get('source', 'saved')}) — edit, then save")
                new_subject = st.text_input("Subject", key=subject_key)
                new_body = st.text_area("Draft", height=220, key=body_key)
                if st.button("Save draft", key=f"save_draft_{op['id']}"):
                    _save_draft(op["id"], new_subject, new_body)


if st.button("Rank all opportunities", type="primary"):
    try:
        response = requests.post(f"{API_URL}/rank", params={"limit": 500}, json=profile, timeout=60)
        response.raise_for_status()
        st.session_state["ranked_rows"] = response.json()
        st.session_state["results_page"] = 0
        st.session_state["results_caption"] = "Ranked opportunities (dismissed listings excluded)"
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
st.subheader("Application pipeline")
try:
    apps = requests.get(f"{API_URL}/applications", timeout=15)
    apps.raise_for_status()
    opps = {o["id"]: o for o in requests.get(f"{API_URL}/opportunities", params={"limit": 500}, timeout=15).json()}
    if not apps.json(): st.info("No applications tracked yet. Rank opportunities and save one to the pipeline.")
    for app in apps.json():
        opp = opps.get(app["opportunity_id"], {})
        label = f"{opp.get('title', 'Opportunity')} — {opp.get('company', '')}".strip(" —")
        st.write(f"**{label}**" + (f" · applied {app['applied_at']}" if app.get("applied_at") else ""))
        status_options = ["saved", "applied", "screening", "interview", "offer", "rejected", "withdrawn"]
        new_status = st.selectbox(
            "Status", status_options,
            index=status_options.index(app["status"]) if app["status"] in status_options else 0,
            key=f"pipe_status_{app['id']}",
        )
        new_notes = st.text_area("Notes", value=app.get("notes", ""), height=70, key=f"pipe_notes_{app['id']}")
        pipe_cols = st.columns(2)
        if pipe_cols[0].button("Save changes", key=f"pipe_save_{app['id']}"):
            try:
                r = requests.patch(f"{API_URL}/applications/{app['id']}", json={"status": new_status, "notes": new_notes}, timeout=15)
                if r.ok: st.success("Pipeline updated.")
                else: st.error(r.text)
            except requests.RequestException as e: st.error(str(e))
        if pipe_cols[1].button("Remove from pipeline", key=f"pipe_del_{app['id']}"):
            try:
                r = requests.delete(f"{API_URL}/applications/{app['id']}", timeout=15)
                if r.ok: st.rerun()
                else: st.error(r.text)
            except requests.RequestException as e: st.error(str(e))
except requests.RequestException as e: st.error(f"API unavailable: {e}")
st.subheader("Shortlist")
try:
    shortlisted = requests.get(f"{API_URL}/opportunities", params={"user_state": "shortlisted", "limit": "500"}, timeout=15)
    shortlisted.raise_for_status()
    if not shortlisted.json(): st.info("Nothing shortlisted yet. Use Shortlist on a result above.")
    for opp in shortlisted.json():
        st.markdown(f"- [{opp['title']}]({opp['url']}) — {opp['company']}")
except requests.RequestException as e: st.error(f"API unavailable: {e}")
if st.button("Run discovery now (saved profile + sources)"):
    try:
        response = requests.post(f"{API_URL}/discovery/run", json={}, timeout=120)
        response.raise_for_status()
        body = response.json()
        st.session_state["discovery_sources"] = body["sources"]
        st.session_state["ranked_rows"] = body["results"]
        st.session_state["results_page"] = 0
        st.session_state["results_caption"] = "Discovery results (dismissed listings excluded)"
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
st.subheader("Today's digest")
if st.button("Show today's digest"):
    try:
        r = requests.get(f"{API_URL}/digest", timeout=30)
        r.raise_for_status()
        st.session_state["digest"] = r.json()
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
digest = st.session_state.get("digest")
if digest:
    metrics = st.columns(3)
    metrics[0].metric("New in last 24h", digest["new_listings_24h_count"])
    metrics[1].metric("Shortlisted", digest["shortlisted_count"])
    metrics[2].metric("Tracked applications", sum(digest["applications_by_status"].values()))
    if digest["top_matches"]:
        st.write("Top matches for your saved profile:")
        for match in digest["top_matches"]:
            st.write(f"- {match['score']:.0%} · {match['title']} — {match['company']}")
    if digest["new_listings_24h"]:
        st.write("Newest listings:")
        for listing in digest["new_listings_24h"][:5]:
            st.markdown(f"- [{listing['title']}]({listing['url']}) — {listing['company']}")
    if digest["applications_by_status"]:
        st.caption("Pipeline: " + ", ".join(f"{k} {v}" for k, v in sorted(digest["applications_by_status"].items())))
    if digest["last_successful_run"]:
        st.caption(f"Last successful discovery: {digest['last_successful_run']['created_at']}")
st.subheader("Discovery history")
if st.button("Show discovery history"):
    try:
        r = requests.get(f"{API_URL}/discovery/history", params={"limit": 20}, timeout=15)
        r.raise_for_status()
        st.session_state["discovery_history"] = r.json()
    except requests.RequestException as e: st.error(f"API unavailable: {e}")
for event in st.session_state.get("discovery_history", []):
    data = event["event_data"]
    if event["event_type"] == "discovery_failed":
        st.write(f"{event['created_at']} · failed ({data.get('error', 'unknown error')})")
    else:
        st.write(
            f"{event['created_at']} · {data.get('sources', 0)} source(s), "
            f"{data.get('ranked', 0)} ranked, {data.get('explanations', 0)} explanations"
        )
        for source_result in data.get("source_results", []):
            st.caption(source_result)
# Results persist in session state so they survive button reruns (marks,
# pipeline saves, draft edits) instead of vanishing after the fetching click.
if st.session_state.get("discovery_sources"):
    for source_result in st.session_state["discovery_sources"]:
        st.write(source_result)
if st.session_state.get("ranked_rows") is not None:
    st.subheader("Results")
    if st.session_state.get("results_caption"): st.caption(st.session_state["results_caption"])
    all_rows = st.session_state["ranked_rows"]
    filter_cols = st.columns(3)
    search_text = filter_cols[0].text_input("Search title/company", key="results_search")
    selected_types = filter_cols[1].multiselect(
        "Opportunity types", ["job", "freelance", "contract", "internship"],
        default=["job", "freelance", "contract", "internship"], key="results_types",
    )
    results_min_score = filter_cols[2].slider("Minimum score shown", 0.0, 1.0, 0.0, 0.05, key="results_min_score")
    filtered_rows = [
        row for row in all_rows
        if row["opportunity"]["opportunity_type"] in selected_types
        and row["match"]["score"] >= results_min_score
        and search_text.lower() in f"{row['opportunity']['title']} {row['opportunity']['company']}".lower()
    ]
    page_size = st.selectbox("Results per page", [5, 10, 25], index=1, key="results_page_size")
    page_count = max(1, -(-len(filtered_rows) // page_size))
    page = min(st.session_state.get("results_page", 0), page_count - 1)
    nav_cols = st.columns(3)
    if nav_cols[0].button("Previous page", key="results_prev", disabled=page <= 0):
        page = max(0, page - 1)
    if nav_cols[1].button("Next page", key="results_next", disabled=page >= page_count - 1):
        page = min(page_count - 1, page + 1)
    st.session_state["results_page"] = page
    start = page * page_size
    st.caption(f"Showing {start + 1 if filtered_rows else 0}–{min(start + page_size, len(filtered_rows))} of {len(filtered_rows)} filtered results (page {page + 1}/{page_count})")
    _show_rows(filtered_rows[start:start + page_size])
