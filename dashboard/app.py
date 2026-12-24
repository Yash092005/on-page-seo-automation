"""Streamlit trend dashboard over stored SEO job results."""

from __future__ import annotations

import os
import json
import urllib.request
import urllib.error

import streamlit as st

from onpage_seo.config import load_settings
from onpage_seo.dashboard_auth import dashboard_credentials_configured, verify_dashboard_login
from onpage_seo.storage import open_store
from onpage_seo.trends import detect_regressions
from datetime import datetime


def _format_timestamp(value):
    if not value:
        return "—"

    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo:
            dt = dt.astimezone()
        return dt.strftime("%d %b %Y, %I:%M %p")
    except (ValueError, TypeError):
        return str(value)


def _require_login() -> bool:
    if st.session_state.get("authenticated"):
        return True
    if not dashboard_credentials_configured():
        st.error(
            "Dashboard auth is not configured. Set DASHBOARD_USER and DASHBOARD_PASSWORD."
        )
        st.stop()
        return False

    st.title("SEO Intelligence Platform")
    st.caption("Sign in required")
    username = st.text_input("Username")
    password = st.text_input("Password", type="password")
    if st.button("Sign in"):
        if verify_dashboard_login(username, password):
            st.session_state.authenticated = True
            st.session_state.dash_user = username
            st.rerun()
        st.error("Invalid credentials")
    st.stop()
    return False


def main() -> None:
    st.set_page_config(page_title="On-page SEO", layout="wide")
    settings = load_settings()
    _require_login()
    store = open_store(settings.database_url)
    drop_points = int(os.environ.get("ONPAGE_SEO_REGRESSION_POINTS", "5"))

    st.title("SEO Intelligence Dashboard")
    st.caption(
        "Monitor website SEO performance, track ranking signals, "
        "identify regressions, and manage optimization suggestions."
    )
    st.divider()

    # Run a new SEO audit through the backend API
    st.subheader("Run New SEO Audit")
    st.caption("Enter a client website URL to start a fresh SEO audit.")

    api_url = os.environ.get("ONPAGE_SEO_API_URL", "").rstrip("/")
    api_token = os.environ.get("ONPAGE_SEO_API_TOKEN", "")

    with st.form("run_seo_audit_form"):
        target_url = st.text_input(
            "Website URL",
            placeholder="https://example.com"
        )
        max_pages = st.number_input(
            "Maximum pages to crawl",
            min_value=1,
            max_value=50,
            value=5,
            step=1
        )
        start_audit = st.form_submit_button(
            "Start SEO Audit",
            type="primary"
        )

    if start_audit:
        if not api_url or not api_token:
            st.error(
                "Audit API is not configured. Please contact the administrator.")
        elif not target_url.strip():
            st.warning("Please enter a website URL.")
        else:
            try:
                payload = {
                    "urls": [target_url.strip()],
                    "max_pages": int(max_pages),
                    "render_mode": "auto",
                    "ignore_robots": False,
                    "fail_fast": False,
                    "reuse_completed": False,
                    "sync": False,
                }
                request = urllib.request.Request(
                    f"{api_url}/jobs",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Authorization": f"Bearer {api_token}",
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=30) as response:
                    result = json.loads(response.read().decode("utf-8"))

                st.session_state["active_seo_job_id"] = result["job_id"]
                st.success("SEO audit queued successfully!")
                st.info(f"Job ID: {result['job_id']}")

            except Exception as exc:
                st.error(f"Could not start audit: {exc}")

    active_job_id = st.session_state.get("active_seo_job_id")

    if active_job_id:
        st.divider()
        st.write("**Latest Audit Status**")
        st.code(active_job_id)

        if st.button("Check Audit Status"):
            try:
                request = urllib.request.Request(
                    f"{api_url}/jobs/{active_job_id}",
                    headers={"Authorization": f"Bearer {api_token}"},
                    method="GET",
                )
                with urllib.request.urlopen(request, timeout=30) as response:
                    job = json.loads(response.read().decode("utf-8"))

                status = job.get("status", "unknown")
                st.write(f"Status: **{status.upper()}**")

                if status == "completed":
                    st.success(
                        "Audit completed! Results are available in URL History.")
                    if job.get("summary"):
                        st.json(job["summary"])
                elif status == "failed":
                    st.error("Audit failed. Check the job details.")
                    if job.get("summary"):
                        st.json(job["summary"])
                else:
                    st.info("Audit is still processing. Check again shortly.")

            except Exception as exc:
                st.error(f"Could not fetch audit status: {exc}")

    st.divider()

    if not settings.database_url:
        st.warning(
            "DATABASE_URL is not set — using in-memory store for this process "
            "(history will be empty unless jobs ran in this same process)."
        )

    urls = store.list_urls(limit=200)
    jobs = store.list_recent_jobs(limit=15)

    completed_jobs = sum(job.status == "completed" for job in jobs)
    failed_jobs = sum(job.status == "failed" for job in jobs)

    latest_record = None

    for url in urls:
        history = store.url_score_history(url, limit=50)
        if history:
            candidate = history[-1]
            if (
                latest_record is None
                or str(candidate.get("created_at") or "")
                > str(latest_record.get("created_at") or "")
            ):
                latest_record = candidate

    latest_score = (
        latest_record.get("overall_score")
        if latest_record
        else None
    )

    st.subheader("Performance Overview")

    k1, k2, k3, k4 = st.columns(4)

    k1.metric("Tracked URLs", len(urls))
    k2.metric("Recent Jobs", len(jobs))
    k3.metric("Completed Jobs", completed_jobs)
    k4.metric(
        "Latest SEO Score",
        f"{latest_score:.0f}/100" if latest_score is not None else "N/A",
    )

    st.divider()

    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("Recent jobs")
        if not jobs:
            st.info("No jobs stored yet. Run `onpage-seo batch` or the Job API.")
        else:
            st.dataframe(
                [
                    {
                        "job_id": job.id,
                        "status": job.status,
                        "created_at": _format_timestamp(job.created_at),
                        "rules_version": job.rules_version,
                    }
                    for job in jobs
                ],
                use_container_width=True,
            )

    with col_b:
        st.subheader("Regressions")
        regressions = []
        for url in urls:
            history = store.url_score_history(url, limit=20)
            result = detect_regressions(history, drop_points=drop_points)
            if result and result.get("regressed"):
                regressions.append({"url": url, **result})
        if regressions:
            st.error(
                f"{len(regressions)} URL(s) dropped ≥ {drop_points} points")
            st.dataframe(regressions, use_container_width=True)
        else:
            st.success(
                f"No regressions (≥ {drop_points} point drops) detected")

    st.subheader("URL history")
    if not urls:
        st.info("No audited URLs yet.")
        return

    selected = st.selectbox("URL", urls)
    history = store.url_score_history(selected, limit=50)
    if len(history) < 2:
        st.warning("Need at least two runs of this URL to show a trend.")
    regression = detect_regressions(history, drop_points=drop_points)
    if regression and regression.get("regressed"):
        st.error(
            f"Regression: {regression['previous_score']} → {regression['latest_score']} "
            f"(Δ {regression['delta']})"
        )
    elif regression:
        st.caption(
            f"Latest change: {regression['previous_score']} → {regression['latest_score']} "
            f"(Δ {regression['delta']})"
        )

    chart_rows = [
        {"created_at": _format_timestamp(row["created_at"]),
            "overall_score": row["overall_score"]}
        for row in history
    ]
    if chart_rows:
        st.line_chart(chart_rows, x="created_at", y="overall_score")
        st.dataframe(
            [
                {
                    "created_at": _format_timestamp(row["created_at"]),
                    "job_id": row["job_id"],
                    "score": row["overall_score"],
                    "failed_checks": ", ".join(row.get("failed_checks") or []),
                }
                for row in history
            ],
            use_container_width=True,
        )

    st.subheader("Suggestion queue (P4)")
    pending = store.list_suggestions(status="pending", limit=50)
    approved = store.list_suggestions(status="approved", limit=50)
    st.caption(f"Pending: {len(pending)} · Approved: {len(approved)}")
    from onpage_seo.cms import apply_suggestion, approve_suggestion, reject_suggestion

    actor = st.text_input(
        "Actor", value=st.session_state.get("dash_user") or "dashboard")

    if pending:
        st.dataframe(
            [
                {
                    "id": row["id"],
                    "url": row["url"],
                    "field": row["field"],
                    "proposed": (row.get("payload_json") or {}).get("value"),
                    "before": (row.get("before_json") or {}).get("value"),
                }
                for row in pending
            ],
            use_container_width=True,
        )
        pending_id = st.number_input(
            "Pending suggestion id", min_value=1, step=1, value=int(pending[0]["id"])
        )
        c1, c2 = st.columns(2)
        if c1.button("Approve"):
            try:
                approve_suggestion(store, int(pending_id), actor=actor)
                st.success(f"Approved #{pending_id}")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        if c2.button("Reject"):
            try:
                reject_suggestion(store, int(pending_id),
                                  actor=actor, reason="dashboard reject")
                st.success(f"Rejected #{pending_id}")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    else:
        st.info(
            "No pending suggestions. LLM-accepted drafts appear here after jobs run.")

    if approved:
        st.markdown("**Approved (apply)**")
        st.dataframe(
            [
                {
                    "id": row["id"],
                    "url": row["url"],
                    "field": row["field"],
                    "proposed": (row.get("payload_json") or {}).get("value"),
                }
                for row in approved
            ],
            use_container_width=True,
        )
        approved_id = st.number_input(
            "Approved suggestion id", min_value=1, step=1, value=int(approved[0]["id"])
        )
        live_locked = settings.cms_dry_run_default
        if live_locked:
            st.caption("ONPAGE_SEO_CMS_DRY_RUN=1 — apply is dry-run only")
        dry = True if live_locked else st.checkbox("Dry-run apply", value=True)
        if st.button("Apply"):
            try:
                result = apply_suggestion(
                    store,
                    int(approved_id),
                    actor=actor,
                    settings=settings,
                    dry_run=dry,
                )
                if result.get("error"):
                    st.error(result["error"])
                else:
                    st.success("Apply recorded" +
                               (" (dry-run)" if dry else ""))
                st.json(result)
            except ValueError as exc:
                st.error(str(exc))

    if st.button("Sign out"):
        st.session_state.authenticated = False
        st.rerun()


if __name__ == "__main__":
    main()
