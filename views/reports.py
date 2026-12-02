"""Evidence-based feedback reports: auto-drafted from interview notes, reviewed and approved by the trainer."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from components.report_download import clear_pdf_cache
from components.ui import (
    category_badge,
    empty_state,
    flash,
    lines_to_list,
    list_to_lines,
    navigate,
    note,
    page_header,
    show_flash,
    status_badge,
)
from config.settings import get_settings
from src.ai_client import AIUnavailableError, get_ai_client
from src.assessment_service import get_assessment_bundle, list_assessments
from src.auth import current_trainer
from src.database import DatabaseError
from src.feedback_generator import (
    DevelopmentArea,
    FeedbackContent,
    Observation,
    PlanItem,
    ai_sample_questions,
    ai_star_structure,
    build_context,
    content_to_text,
    fairness_check,
    generate_ai_feedback,
    generate_template_feedback,
    template_sample_questions,
    template_star_structure,
)
from src.feedback_service import (
    approval_blockers,
    approve_report,
    create_actions_from_plan,
    get_report,
    list_reports,
    reopen_report,
    save_report,
)
from src.question_bank import STANDARD_QUESTIONS
from src.analytics import final_label, quiz_label
from src.report_service import build_reports_zip, pdf_for_bundle
from src.scoring import RUBRIC_BY_KEY

STATUS_FILTERS = ("Awaiting approval", "Approved", "All")
ACTION_DUE_DAYS = 14


def render() -> None:
    page_header("Feedback Reports",
                "Each report is drafted automatically from your interview notes. Read it, then approve it.")
    show_flash()
    assessments = list_assessments(limit=5000)
    if not assessments:
        empty_state("No assessments yet", "Save an HR mock interview first; its feedback report is drafted automatically.")
        st.button("Start a mock interview", on_click=navigate("HR Mock Interview"))
        return
    reports = {r["assessment_id"]: r for r in list_reports()}

    _bulk_download(assessments, reports)
    waiting = sum(1 for a in assessments if (reports.get(a["assessment_id"]) or {}).get("status") != "approved")
    status_filter = st.radio("Show", STATUS_FILTERS, horizontal=True, key="fr_filter",
                             format_func=lambda f: f"{f} ({waiting})" if f == "Awaiting approval" else f)

    def matches(a: dict) -> bool:
        status = (reports.get(a["assessment_id"]) or {}).get("status")
        return {"All": True, "Awaiting approval": status != "approved", "Approved": status == "approved"}[status_filter]

    options = [a for a in assessments if matches(a)]
    preselect = st.session_state.get("fr_assessment_id")
    if preselect and preselect not in [a["assessment_id"] for a in options]:
        options = [a for a in assessments if a["assessment_id"] == preselect] + options
    if not options:
        empty_state("All caught up", "Every report in this view has been approved." if status_filter != "Approved"
                    else "No approved reports yet.")
        return
    ids = [a["assessment_id"] for a in options]

    def label(aid: str) -> str:
        a = next(x for x in options if x["assessment_id"] == aid)
        s = a.get("students") or {}
        status = {"draft": "awaiting approval", "approved": "approved"}.get(
            (reports.get(aid) or {}).get("status"), "no report")
        return (f"{a['assessment_date']} · {s.get('full_name', '')} ({s.get('student_code', '')}) · "
                f"Mock {a['attempt_number']} · final {final_label(a)} · {status}")

    assessment_id = st.selectbox("Assessment", ids, index=ids.index(preselect) if preselect in ids else 0,
                                 format_func=label, key="fr_select")
    st.session_state["fr_assessment_id"] = assessment_id
    _report_workspace(assessment_id)


def _report_workspace(assessment_id: str) -> None:
    settings = get_settings()
    trainer = current_trainer()
    bundle = get_assessment_bundle(assessment_id)
    a, student = bundle["assessment"], bundle["student"]
    report_row = get_report(assessment_id)
    ctx = build_context(a, bundle["evidence"], bundle["answers"], bundle["resume_review"], student.get("full_name", ""))
    approved = bool(report_row and report_row["status"] == "approved")

    st.markdown(
        f"{category_badge(a['readiness_category'])} &nbsp; **Final {final_label(a)}** "
        f"(HR {a['total_score']}/100 + ML/DL {quiz_label(a)}) · {student.get('full_name', '')} · "
        f"{a['target_role']} · {a['assessment_date']} &nbsp; "
        + (status_badge("approved") if approved else status_badge("draft", "Awaiting approval") if report_row
           else status_badge("pending", "No report yet")),
        unsafe_allow_html=True,
    )

    # Older assessments (saved before automatic drafting) may have no report yet.
    if report_row is None:
        st.info("This assessment has no feedback report yet.")
        if st.button("Create the report from my notes", type="primary"):
            try:
                content, _ = generate_template_feedback(ctx)
                save_report(assessment_id, content, "template", None, trainer.trainer_id)
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)
        return

    content_key, version_key = f"fr_content_{assessment_id}", f"fr_ver_{assessment_id}"
    warn_key, source_key = f"fr_warn_{assessment_id}", f"fr_src_{assessment_id}"
    if content_key not in st.session_state:
        st.session_state[content_key] = FeedbackContent.model_validate(report_row["content"])
        st.session_state[version_key] = 0
        st.session_state[source_key] = report_row.get("source", "template")
        st.session_state[warn_key] = []

    def set_draft(content: FeedbackContent, warnings: list[str], source: str) -> None:
        st.session_state[content_key] = content
        st.session_state[warn_key] = warnings
        st.session_state[source_key] = source
        st.session_state[version_key] += 1

    def refresh_downloads() -> None:
        clear_pdf_cache(assessment_id)
        st.session_state.pop("_zip_reports", None)

    preview_area = st.container()

    # Optional editing, collapsed by default. It is rendered before the preview is
    # filled in so the preview always shows the latest wording.
    with st.expander("✏️ Edit the wording (optional)", expanded=False):
        note("Scores come from the saved assessment and cannot be changed here. Edit wording and evidence only.")
        g1, g2, g3 = st.columns(3)
        if g1.button("Rebuild from my notes", help="Starts again from your scores, observations and notes (no AI)."):
            content, warnings = generate_template_feedback(ctx)
            set_draft(content, warnings, "template")
            st.rerun()
        if settings.ai_enabled and g2.button("Rewrite with AI",
                                             help="AI polishes the wording of your notes. It cannot change scores."):
            try:
                with st.spinner("Rewriting with AI…"):
                    content, warnings = generate_ai_feedback(get_ai_client(settings), ctx)
                set_draft(content, warnings, "ai_assisted")
                st.rerun()
            except AIUnavailableError as exc:
                st.error(str(exc))
        if g3.button("Discard unsaved edits"):
            set_draft(FeedbackContent.model_validate(report_row["content"]), [], report_row["source"])
            st.rerun()
        # The editor always receives the BASE content of the current version: Streamlit's
        # data_editor stores edits as deltas on its input, so the input must not change.
        edited = _editor(st.session_state[content_key], f"fr_{assessment_id}_{st.session_state[version_key]}")
        unsaved = report_row["content"] != edited.model_dump()
        if st.button("💾 Save changes", disabled=not unsaved):
            try:
                save_report(assessment_id, edited, st.session_state[source_key],
                            settings.ai_model if st.session_state[source_key] == "ai_assisted" else None,
                            trainer.trainer_id)
                set_draft(edited, [], st.session_state[source_key])
                refresh_downloads()
                flash("Changes saved. Approve the report when you are happy with it.")
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)

    fairness = fairness_check(content_to_text(edited))
    blockers = approval_blockers(edited)
    with preview_area:
        if st.session_state[source_key] == "ai_assisted" and not approved:
            st.caption("🟡 This wording was rewritten with AI assistance. Read it carefully before approving.")
        for w in st.session_state.get(warn_key) or []:
            st.warning(w)
        if unsaved:
            st.info("You have unsaved edits below. They will be saved when you approve.")
        with st.container(border=True):
            _preview(edited)

        if not approved:
            def save_quick(content: FeedbackContent) -> None:
                try:
                    save_report(assessment_id, content, st.session_state[source_key],
                                settings.ai_model if st.session_state[source_key] == "ai_assisted" else None,
                                trainer.trainer_id)
                except DatabaseError as exc:
                    st.error(exc.user_message)
                    return
                set_draft(content, [], st.session_state[source_key])
                refresh_downloads()
                flash("Evidence added.")
                st.rerun()

            _quick_evidence(assessment_id, edited, save_quick)

        if approved:
            st.success(f"Approved on {str(report_row.get('approved_at'))[:10]}. Download the PDF below.")
            if st.button("Reopen for editing"):
                reopen_report(assessment_id)
                refresh_downloads()
                flash("Report returned to 'awaiting approval'.", "info")
                st.rerun()
        else:
            with st.container(border=True):
                missing_count = sum(1 for b in blockers if b.startswith("Add evidence for:"))
                other_blockers = [b for b in blockers if not b.startswith("Add evidence for:")]
                if blockers or fairness:
                    st.markdown("**Fix before approving**" if blockers else "**Please check**")
                    if missing_count:
                        st.error(f"{missing_count} item(s) still need evidence — tick what you observed in the box above.")
                    for b in other_blockers:
                        st.error(b + " — open 'Edit the wording' below.")
                    for f in fairness:
                        st.warning(f)
                reviewed = st.checkbox("I have read this report and it matches what happened in the interview",
                                       key=f"fr_rev_{assessment_id}")
                ack = True
                if fairness:
                    ack = st.checkbox("I have reviewed the fairness warnings", key=f"fr_ack_{assessment_id}")
                if st.button("✅ Approve report", type="primary", disabled=not (reviewed and ack) or bool(blockers)):
                    try:
                        if unsaved:
                            save_report(assessment_id, edited, st.session_state[source_key],
                                        settings.ai_model if st.session_state[source_key] == "ai_assisted" else None,
                                        trainer.trainer_id)
                        approve_report(assessment_id, edited, trainer.trainer_id, acknowledged_fairness=ack)
                        set_draft(edited, [], st.session_state[source_key])
                        refresh_downloads()
                    except DatabaseError as exc:
                        st.error(exc.user_message)
                        return
                    _add_actions(student, assessment_id, edited, trainer.trainer_id)
                    st.rerun()
                st.caption(f"Approving also adds the improvement plan to the student's action tracker "
                           f"(due in {ACTION_DUE_DAYS} days).")

    st.divider()
    _pdf_section(bundle, report_row, edited, unsaved, settings.organisation_name)
    _coach_tools(ctx, edited, settings)


EVIDENCE_GROUPS = (("strengths", "Strength"), ("development_areas", "To improve"),
                   ("behavioural_observations", "Interview observation"), ("resume_observations", "Resume"))


def _quick_evidence(assessment_id: str, content: FeedbackContent, save) -> None:
    """Let the trainer fill missing evidence by ticking ready-made statements."""
    from src.evidence_bank import compose_evidence, is_positive, options_for
    from src.feedback_generator import MISSING_EVIDENCE
    from src.scoring import RUBRIC

    missing = [(group, label, i, item) for group, label in EVIDENCE_GROUPS
               for i, item in enumerate(getattr(content, group)) if item.evidence.strip() == MISSING_EVIDENCE]
    if not missing:
        return
    with st.container(border=True):
        st.markdown(f"**Add the missing evidence ({len(missing)})**")
        st.caption("Tick what you observed for each point (✓ went well · △ to improve), or type it in your own words. "
                   "One tick is enough.")
        picks: dict[tuple[str, int], str] = {}
        for group, label, i, item in missing:
            criterion = next((c for c in RUBRIC if item.point.startswith(c.name + ":")), None)
            key = f"qe_{assessment_id}_{group}_{i}"
            chosen: list[str] = []
            if criterion:
                options = options_for(criterion.key)
                if group == "development_areas":  # show "to improve" statements first
                    options = sorted(options, key=lambda o, k=criterion.key: is_positive(k, o))
                chosen = st.multiselect(
                    f"{label} — {item.point}", options, key=key, placeholder="Choose what you saw",
                    format_func=lambda o, k=criterion.key: ("✓ " if is_positive(k, o) else "△ ") + o,
                )
            else:
                st.markdown(f"{label} — {item.point}")
            note = st.text_input("Your own words (optional)", key=f"{key}_note", label_visibility="collapsed",
                                 placeholder="…or describe what you saw in your own words", max_chars=500)
            picks[(group, i)] = compose_evidence(chosen, note)
        filled = sum(1 for text in picks.values() if text)
        if st.button(f"Save evidence ({filled} of {len(missing)})", type="primary", disabled=not filled,
                     key=f"qe_save_{assessment_id}"):
            updated = content.model_copy(deep=True)
            for (group, i), text in picks.items():
                if text:
                    getattr(updated, group)[i].evidence = text
            save(updated)


def _add_actions(student: dict, assessment_id: str, content: FeedbackContent, trainer_id: str) -> None:
    try:
        created = create_actions_from_plan(student["student_id"], assessment_id, content.improvement_plan, trainer_id,
                                           date.today() + timedelta(days=ACTION_DUE_DAYS))
        flash(f"Report approved. {created} improvement action(s) added to {student.get('full_name', 'the student')}'s "
              "tracker. Download the PDF below." if created else "Report approved. Download the PDF below.")
    except DatabaseError as exc:
        flash(f"Report approved, but the improvement actions could not be added ({exc.user_message}). "
              "Add them in Progress Tracking.", "warning")


def _md(text: str) -> str:
    """Escape characters that Markdown would otherwise interpret in user text."""
    return "".join("\\" + ch if ch in "\\`*_[]#<>|" else ch for ch in str(text or ""))


def _preview(content: FeedbackContent) -> None:
    """Readable version of the report, close to what the student will see in the PDF."""
    from src.feedback_generator import MISSING_EVIDENCE, VERIFY_PREFIX

    def items(title: str, entries, action: bool = False) -> None:
        if not entries:
            return
        st.markdown(f"**{title}**")
        lines = []
        for e in entries:
            flag = " ⚠️" if e.evidence in ("", MISSING_EVIDENCE) or e.evidence.startswith(VERIFY_PREFIX) else ""
            line = f"- {_md(e.point)}{flag}"
            if e.evidence:
                line += f"  \n  *Evidence: {_md(e.evidence)}*"
            if action and getattr(e, "recommended_action", ""):
                line += f"  \n  Action: {_md(e.recommended_action)}"
            lines.append(line)
        st.markdown("\n".join(lines))

    st.markdown(_md(content.summary))
    items("Strengths", content.strengths)
    items("Areas requiring improvement", content.development_areas, action=True)
    if content.communication_assessment:
        st.markdown(f"**Communication**  \n{_md(content.communication_assessment)}")
    items("Interview observations", content.behavioural_observations)
    items("Resume observations", content.resume_observations)
    if content.improvement_plan:
        st.markdown("**Improvement plan**")
        st.markdown("\n".join(f"- {_md(p.action)} *({p.priority}, {_md(p.timeframe)})*" for p in content.improvement_plan))
    if content.practice_activities:
        st.markdown("**Practice activities**")
        st.markdown("\n".join(f"- {_md(x)}" for x in content.practice_activities))
    if content.trainer_comments:
        st.markdown(f"**Trainer comments**  \n{_md(content.trainer_comments)}")
    st.markdown(f"**Reassessment**  \n{_md(content.reassessment_recommendation)}")


# ---------------------------------------------------------------------------
# Editor
# ---------------------------------------------------------------------------


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    out = []
    for row in df.to_dict("records"):
        clean = {k: ("" if v is None or (isinstance(v, float) and pd.isna(v)) else v) for k, v in row.items()}
        out.append(clean)
    return out


def _obs_editor(label: str, items: list, key: str, with_action: bool = False, help_text: str = "") -> list:
    columns = ["point", "evidence"] + (["recommended_action"] if with_action else [])
    df = pd.DataFrame([i.model_dump() for i in items], columns=columns)
    st.markdown(f"**{label}**")
    if help_text:
        st.caption(help_text)
    config = {
        "point": st.column_config.TextColumn("Observation", width="large", required=True),
        "evidence": st.column_config.TextColumn("Evidence", width="large"),
    }
    if with_action:
        config["recommended_action"] = st.column_config.TextColumn("Recommended action", width="large")
    edited = st.data_editor(df, key=key, num_rows="dynamic", width="stretch", hide_index=True, column_config=config)
    model = DevelopmentArea if with_action else Observation
    return [model(**r) for r in _records(edited) if str(r.get("point", "")).strip()]


def _editor(content: FeedbackContent, prefix: str) -> FeedbackContent:
    summary = st.text_area("Assessment summary", content.summary, key=f"{prefix}_summary", height=110)
    strengths = _obs_editor("Identified strengths", content.strengths, f"{prefix}_str",
                            help_text="Each strength needs specific evidence from the interview.")
    development = _obs_editor("Areas requiring improvement", content.development_areas, f"{prefix}_dev", with_action=True,
                              help_text="Describe observable behaviour and a concrete action — not personality.")
    communication = st.text_area("Communication assessment", content.communication_assessment, key=f"{prefix}_comm", height=100)
    behavioural = _obs_editor("Behavioural interview observations", content.behavioural_observations, f"{prefix}_beh")
    resume = _obs_editor("Resume review observations", content.resume_observations, f"{prefix}_res")

    st.markdown("**Improvement plan**")
    plan_df = pd.DataFrame([p.model_dump() for p in content.improvement_plan],
                           columns=["action", "priority", "timeframe", "criterion_key"])
    plan_edit = st.data_editor(
        plan_df, key=f"{prefix}_plan", num_rows="dynamic", width="stretch", hide_index=True,
        column_order=["action", "priority", "timeframe"],
        column_config={
            "action": st.column_config.TextColumn("Action", width="large", required=True),
            "priority": st.column_config.SelectboxColumn("Priority", options=["high", "medium", "low"], default="medium"),
            "timeframe": st.column_config.TextColumn("Timeframe", default="Before the next mock interview"),
        },
    )
    plan = []
    for r in _records(plan_edit):
        if str(r.get("action", "")).strip():
            plan.append(PlanItem(action=r["action"], priority=r.get("priority") or "medium",
                                 timeframe=r.get("timeframe") or "Before the next mock interview",
                                 criterion_key=r.get("criterion_key") or None))
    activities = st.text_area("Suggested practice activities (one per line)", list_to_lines(content.practice_activities),
                              key=f"{prefix}_act", height=120)
    reassessment = st.text_area("Reassessment recommendation", content.reassessment_recommendation, key=f"{prefix}_re", height=70)
    comments = st.text_area("Trainer comments", content.trainer_comments, key=f"{prefix}_tc", height=90)
    return FeedbackContent(
        summary=summary.strip(), resume_observations=resume, behavioural_observations=behavioural,
        communication_assessment=communication.strip(), strengths=strengths, development_areas=development,
        practice_activities=lines_to_list(activities), improvement_plan=plan,
        reassessment_recommendation=reassessment.strip(), trainer_comments=comments.strip(),
    )


# ---------------------------------------------------------------------------
# PDF, actions and coaching tools
# ---------------------------------------------------------------------------


def _pdf_section(bundle: dict, report_row: dict | None, edited: FeedbackContent, unsaved: bool, org: str) -> None:
    st.subheader("PDF report")
    if report_row is None:
        st.caption("Save the draft to enable the PDF download.")
        return
    if unsaved:
        st.info("You have unsaved edits. The PDF uses the last saved version — save first to include your changes.")
    try:
        generated = pdf_for_bundle(bundle, report_row)
    except Exception as exc:  # never break the page because of a rendering problem
        st.error(f"The PDF could not be generated: {exc}")
        return
    label = "Download approved PDF" if generated.approved else "Download DRAFT PDF"
    st.download_button(label, generated.pdf, file_name=generated.filename, mime="application/pdf",
                       type="primary" if generated.approved else "secondary")
    if not generated.approved:
        st.caption("Draft PDFs are marked 'DRAFT' on every page. Approve the report before sharing it with the student.")


def _bulk_download(assessments: list[dict], reports: dict) -> None:
    approved_ids = [a["assessment_id"] for a in assessments
                    if (reports.get(a["assessment_id"]) or {}).get("status") == "approved"]
    with st.expander(f"⬇ Download all approved feedback PDFs ({len(approved_ids)})"):
        if not approved_ids:
            st.caption("No approved reports yet. Approve a report to include it.")
            return
        roles = sorted({a["target_role"] for a in assessments if a["assessment_id"] in approved_ids})
        c1, c2 = st.columns(2)
        role = c1.selectbox("Target role", ["All roles", *roles], key="zip_role")
        latest_only = c2.checkbox("Only each student's latest interview", key="zip_latest")
        chosen = [a for a in assessments if a["assessment_id"] in approved_ids
                  and (role == "All roles" or a["target_role"] == role)]
        if latest_only:
            from src.analytics import latest_per_student

            chosen = list(latest_per_student(chosen).values())
        if st.button(f"Prepare ZIP of {len(chosen)} report(s)", key="zip_prepare", disabled=not chosen):
            with st.spinner("Building PDFs…"):
                data, count, problems = build_reports_zip([a["assessment_id"] for a in chosen])
            st.session_state["_zip_reports"] = (data, count)
            for problem in problems:
                st.warning(problem)
        ready = st.session_state.get("_zip_reports")
        if ready:
            st.download_button(f"⬇ Download ZIP ({ready[1]} PDFs)", ready[0], type="primary",
                               file_name=f"feedback_reports_{date.today()}.zip", mime="application/zip")


def _coach_tools(ctx, content: FeedbackContent, settings) -> None:
    with st.expander("Coaching tools: practice questions and STAR answer structures"):
        ai = get_ai_client(settings)
        weak_keys = [p.criterion_key for p in content.improvement_plan if p.criterion_key]
        focus_names = [RUBRIC_BY_KEY[k].name for k in weak_keys if k in RUBRIC_BY_KEY]
        st.markdown(f"**Practice questions** — focus: {', '.join(focus_names) or 'general HR readiness'}")
        if st.button("Suggest practice questions", key="coach_q"):
            try:
                result = (ai_sample_questions(ai, ctx.target_role, focus_names) if ai
                          else template_sample_questions(weak_keys))
                st.session_state["coach_questions"] = result.model_dump()
            except AIUnavailableError as exc:
                st.error(str(exc))
                st.session_state["coach_questions"] = template_sample_questions(weak_keys).model_dump()
        for q in (st.session_state.get("coach_questions") or {}).get("questions", []):
            st.markdown(f"- **{q['question']}** — {q['what_good_looks_like']}")
        if st.session_state.get("coach_questions") and ai:
            st.caption("AI draft — review before sharing with the student.")

        st.markdown("**STAR answer structure**")
        star_questions = [q.text for q in STANDARD_QUESTIONS if q.star_applicable]
        question = st.selectbox("Question", star_questions, key="coach_star_q")
        notes = st.text_area("The student's story (facts only; optional)", key="coach_star_notes", height=90,
                             help="With AI, these facts are organised into a STAR outline. Missing parts are flagged, never invented.")
        if st.button("Build STAR outline", key="coach_star"):
            try:
                result = ai_star_structure(ai, question, notes) if (ai and notes.strip()) else template_star_structure(question)
            except AIUnavailableError as exc:
                st.error(str(exc))
                result = template_star_structure(question)
            st.session_state["coach_star"] = result.model_dump()
        star = st.session_state.get("coach_star")
        if star:
            for part in ("situation", "task", "action", "result"):
                st.markdown(f"**{part.title()}:** {star.get(part) or '— (missing: ask the student)'}")
            for gap in star.get("gaps_to_fill", []):
                st.markdown(f"- To fill: {gap}")
            for tip in star.get("coaching_tips", []):
                st.markdown(f"- Tip: {tip}")
