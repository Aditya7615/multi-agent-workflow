import json
import os
import urllib.error
import urllib.request

import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")


def api(method: str, path: str, payload: dict | None = None) -> dict | list:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        f"{API_URL}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(exc.read().decode()) from exc


st.set_page_config(page_title="Multi-Agent Workflow", layout="wide")
st.title("Multi-Agent Support Triage")
st.caption("Supervisor + classifier + responder + human approval with logged handoffs")

with st.sidebar:
    st.subheader("New Ticket")
    with st.form("new_ticket"):
        ticket_id = st.text_input("Ticket ID (optional)")
        subject = st.text_input("Subject")
        body = st.text_area("Body")
        tier = st.selectbox("Customer tier", ["free", "pro", "enterprise"])
        submitted = st.form_submit_button("Submit ticket")
    if submitted:
        if not subject.strip() or not body.strip():
            st.error("Subject and body are required")
        else:
            payload = {"subject": subject, "body": body, "customer_tier": tier}
            if ticket_id.strip():
                payload["ticket_id"] = ticket_id.strip()
            try:
                result = api("POST", "/tickets", payload)
                st.session_state["last_result"] = result
                st.success(f"Status: {result['status']} ({result['thread_id']})")
            except Exception as exc:
                st.error(str(exc))

runs = api("GET", "/tickets")
pending = [item for item in runs if item["status"] == "awaiting_approval"]

left, right = st.columns([1.2, 1])
with left:
    st.subheader("Pending Human Approvals")
    if not pending:
        st.info("No runs are awaiting approval")
    else:
        selected = st.selectbox("Thread", [item["thread_id"] for item in pending])
        trace = api("GET", f"/tickets/{selected}/trace")
        st.json({"approval_reason": trace.get("approval_reason"), "classification": trace.get("classification")})
        st.write("Draft reply")
        st.write((trace.get("draft") or {}).get("body", ""))
        note = st.text_input("Reviewer note")
        approve, reject = st.columns(2)
        with approve:
            if st.button("Approve", type="primary"):
                result = api("POST", f"/tickets/{selected}/decision", {"decision": "approve", "reviewer": "streamlit-user", "note": note})
                st.success(result["status"])
                st.rerun()
        with reject:
            if st.button("Reject"):
                result = api("POST", f"/tickets/{selected}/decision", {"decision": "reject", "reviewer": "streamlit-user", "note": note})
                st.warning(result["status"])
                st.rerun()

with right:
    st.subheader("Handoff Trace")
    result = st.session_state.get("last_result")
    if result:
        st.json({"thread_id": result["thread_id"], "status": result["status"], "handoffs": result["handoffs"]})
    else:
        st.info("Submit a ticket to see its handoff trace")

st.subheader("All Runs")
st.dataframe(runs, use_container_width=True)
