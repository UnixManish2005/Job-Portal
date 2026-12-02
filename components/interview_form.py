"""Interview note cards and scoring widgets bound to an InterviewSession.

Widget values are copied into the session object through on_change callbacks,
so notes survive switching tabs or pages (Streamlit discards the state of
widgets that are not rendered).
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from src.interview_engine import InterviewSession, Question
from src.question_bank import STAR_ELEMENTS, STAR_LABELS
from src.evidence_bank import is_positive, options_for
from src.scoring import BAND_LABELS, BAND_ORDER, Criterion, band_for_score


def _sync(obj: Any, attr: str, key: str, transform=None) -> None:
    value = st.session_state.get(key)
    setattr(obj, attr, transform(value) if transform else value)


def bound_text_area(label: str, obj: Any, attr: str, key: str, **kwargs: Any) -> str:
    return st.text_area(label, value=getattr(obj, attr) or "", key=key,
                        on_change=_sync, args=(obj, attr, key), **kwargs)


def question_card(session: InterviewSession, question: Question, token: str, expanded: bool = False) -> None:
    notes = session.notes_for(question)
    done = "✅ " if notes.has_content() else ""
    custom = " · custom" if question.is_custom else ""
    with st.expander(f"{done}{question.text}{custom}", expanded=expanded):
        if question.guidance:
            st.caption(f"What to look for: {question.guidance}")
        base = f"iv_{token}_{question.key}"
        c1, c2 = st.columns(2)
        with c1:
            bound_text_area("Candidate response notes", notes, "candidate_response_notes", f"{base}_resp",
                            height=110, max_chars=3000, placeholder="What the student said — key facts and examples.")
            bound_text_area("Positive observations", notes, "positive_observations", f"{base}_pos",
                            height=90, max_chars=3000)
            bound_text_area("Improvement observations", notes, "improvement_observations", f"{base}_imp",
                            height=90, max_chars=3000, placeholder="Specific, observable behaviour — not personality.")
        with c2:
            bound_text_area("Follow-up questions", notes, "follow_up_questions", f"{base}_fu", height=110, max_chars=3000)
            bound_text_area("Trainer comments", notes, "trainer_comments", f"{base}_tc", height=90, max_chars=3000)
            if question.star_applicable:
                st.markdown("**STAR elements shown** (optional — not every answer must follow STAR)")
                for element in STAR_ELEMENTS:
                    key = f"{base}_star_{element}"

                    def _toggle(el=element, k=key, n=notes):
                        current = set(n.star_elements)
                        (current.add if st.session_state.get(k) else current.discard)(el)
                        n.star_elements = [s for s in STAR_ELEMENTS if s in current]

                    st.checkbox(STAR_LABELS[element], value=element in notes.star_elements, key=key, on_change=_toggle)


def criterion_scoring(session: InterviewSession, criterion: Criterion, token: str) -> None:
    entry = session.scores[criterion.key]
    base = f"sc_{token}_{criterion.key}"
    with st.container(border=True):
        top_l, top_r = st.columns([3, 1])
        top_l.markdown(f"**{criterion.name}** · max {criterion.max_score}")
        top_l.caption(criterion.description)
        score_key = f"{base}_score"
        top_r.number_input(
            "Score", min_value=0, max_value=criterion.max_score, step=1, value=entry.score, key=score_key,
            placeholder=f"0–{criterion.max_score}", on_change=_sync,
            args=(entry, "score", score_key, lambda v: None if v is None else int(v)),
        )
        ranges = criterion.band_ranges()
        current_band = band_for_score(entry.score, criterion.max_score) if entry.score is not None else None
        guidance_rows = []
        for band in BAND_ORDER:
            low, high = ranges[band]
            marker = "▶ " if band == current_band else ""
            span = f"{low}" if low == high else f"{low}–{high}"
            guidance_rows.append(f"{marker}**{BAND_LABELS[band]} ({span})** — {criterion.band_descriptors[band]}")
        with st.expander("Scoring guidance and what to look for", expanded=False):
            st.markdown("\n\n".join(guidance_rows))
            st.markdown("**Look for:** " + "; ".join(criterion.look_for))
        options = options_for(criterion.key)
        tags_key = f"{base}_tags"
        st.multiselect(
            "What did you observe? Tick 1–3 (✓ went well · △ to improve)", options,
            default=[t for t in entry.evidence_tags if t in options], key=tags_key,
            format_func=lambda s, k=criterion.key: ("✓ " if is_positive(k, s) else "△ ") + s,
            placeholder="Choose what you saw", on_change=_sync, args=(entry, "evidence_tags", tags_key, list),
        )
        with st.expander("Add your own note (optional)", expanded=bool(entry.observation)):
            bound_text_area("Your own note", entry, "observation", f"{base}_obs", height=70, max_chars=3000,
                            placeholder="Anything specific not covered above, e.g. what the student said.")


def quiz_question(session: InterviewSession, number: int, item, token: str) -> None:
    """One ML/DL question: the trainer reads it aloud and ticks the option the student gives.

    The correct answer is NOT shown here (the screen may be visible to the student);
    marking happens automatically when the interview is saved.
    """
    from src.technical_bank import NO_ANSWER

    options = [*item.options, NO_ANSWER]
    key = f"quiz_{token}_{item.qid}"
    current = session.quiz_answers.get(item.qid)

    def _store(k=key, qid=item.qid, s=session):
        value = st.session_state.get(k)
        if value:
            s.quiz_answers[qid] = value
        else:
            s.quiz_answers.pop(qid, None)

    st.radio(f"**{number}. {item.text}**", options, index=options.index(current) if current in options else None,
             key=key, on_change=_store)
