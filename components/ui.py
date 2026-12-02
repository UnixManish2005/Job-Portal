"""Shared UI building blocks: styling, cards, badges, empty states, confirmations."""

from __future__ import annotations

import html
from typing import Any, Callable

import streamlit as st

from src.scoring import CATEGORY_BY_CODE

CATEGORY_COLOURS = {"A": "#1B7F4D", "B": "#1D5FA8", "C": "#A86A0A", "D": "#B3261E"}
STATUS_COLOURS = {
    "approved": "#1B7F4D", "draft": "#A86A0A", "completed": "#1B7F4D", "in_progress": "#1D5FA8",
    "pending": "#6B7280", "present": "#1B7F4D", "partial": "#A86A0A", "missing": "#B3261E", "review": "#1D5FA8",
}

_CSS = """
<style>
:root { --jr-accent: #0F4C5C; --jr-muted: #6B7280; --jr-border: #E5E7EB; --jr-card: #FFFFFF; }
.block-container { padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1280px; }
h1, h2, h3 { letter-spacing: -0.01em; }
.jr-page-title { font-size: 1.65rem; font-weight: 700; color: #111827; margin: 0 0 .15rem 0; }
.jr-page-sub { color: var(--jr-muted); margin: 0 0 1.2rem 0; font-size: .95rem; }
.jr-card { background: var(--jr-card); border: 1px solid var(--jr-border); border-radius: 10px;
           padding: 14px 16px; height: 100%; }
.jr-card .jr-label { color: var(--jr-muted); font-size: .78rem; text-transform: uppercase; letter-spacing: .04em; }
.jr-card .jr-value { font-size: 1.75rem; font-weight: 700; color: #111827; line-height: 1.25; margin-top: 2px; }
.jr-card .jr-help { color: var(--jr-muted); font-size: .8rem; margin-top: 2px; }
.jr-badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: .78rem; font-weight: 600;
            color: #fff; white-space: nowrap; }
.jr-empty { border: 1px dashed #CBD5E1; border-radius: 10px; padding: 26px; text-align: center; color: var(--jr-muted);
            background: #FAFBFC; }
.jr-empty b { color: #374151; display: block; margin-bottom: 4px; font-size: 1rem; }
.jr-note { background: #F3F6F8; border-left: 3px solid var(--jr-accent); padding: 8px 12px; border-radius: 4px;
           font-size: .86rem; color: #374151; margin: 4px 0 10px 0; }
.jr-score { font-size: 2.4rem; font-weight: 800; line-height: 1; }
section[data-testid="stSidebar"] .jr-brand { font-weight: 700; font-size: 1.02rem; color: var(--jr-accent); line-height: 1.3; }
section[data-testid="stSidebar"] .jr-user { color: var(--jr-muted); font-size: .83rem; }
@media (max-width: 640px) { .jr-card .jr-value { font-size: 1.35rem; } .jr-page-title { font-size: 1.35rem; } }
</style>
"""


def apply_styles() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def page_header(title: str, subtitle: str = "") -> None:
    st.markdown(f'<div class="jr-page-title">{html.escape(title)}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="jr-page-sub">{html.escape(subtitle)}</div>', unsafe_allow_html=True)


def metric_card(label: str, value: Any, help_text: str = "") -> None:
    help_html = f'<div class="jr-help">{html.escape(help_text)}</div>' if help_text else ""
    st.markdown(
        f'<div class="jr-card"><div class="jr-label">{html.escape(label)}</div>'
        f'<div class="jr-value">{html.escape(str(value))}</div>{help_html}</div>',
        unsafe_allow_html=True,
    )


def badge(text: str, colour: str) -> str:
    return f'<span class="jr-badge" style="background:{colour}">{html.escape(text)}</span>'


def category_badge(code: str) -> str:
    cat = CATEGORY_BY_CODE.get(code)
    label = f"{code} · {cat.label}" if cat else code
    return badge(label, CATEGORY_COLOURS.get(code, "#374151"))


def status_badge(status: str, label: str | None = None) -> str:
    return badge(label or status.replace("_", " ").title(), STATUS_COLOURS.get(status, "#6B7280"))


def category_label(code: str) -> str:
    cat = CATEGORY_BY_CODE.get(code)
    return f"{code} – {cat.label}" if cat else code


def empty_state(title: str, message: str) -> None:
    st.markdown(f'<div class="jr-empty"><b>{html.escape(title)}</b>{html.escape(message)}</div>', unsafe_allow_html=True)


def note(text: str) -> None:
    st.markdown(f'<div class="jr-note">{html.escape(text)}</div>', unsafe_allow_html=True)


def navigate(page: str, **state: Any) -> Callable[[], None]:
    """Return an on_click callback that switches page and sets session values."""

    def _go() -> None:
        st.session_state["nav"] = page
        for key, value in state.items():
            st.session_state[key] = value

    return _go


def go_to(page: str) -> None:
    """Switch page from inside a run (outside callbacks) and rerun."""
    st.session_state["_pending_nav"] = page
    st.rerun()


def confirm_destructive(key: str, button_label: str, warning: str, confirm_text: str | None = None) -> bool:
    """Two-step confirmation. Returns True only on the confirming click.

    If ``confirm_text`` is given the user must type it exactly (e.g. a student ID).
    """
    flag = f"_confirm_{key}"
    if not st.session_state.get(flag):
        if st.button(button_label, key=f"{key}_ask", type="secondary"):
            st.session_state[flag] = True
            st.rerun()
        return False
    st.warning(warning)
    typed_ok = True
    if confirm_text:
        typed = st.text_input(f"Type **{confirm_text}** to confirm", key=f"{key}_typed")
        typed_ok = typed.strip() == confirm_text
    col1, col2 = st.columns(2)
    confirmed = col1.button("Yes, permanently delete", key=f"{key}_yes", type="primary", disabled=not typed_ok)
    if col2.button("Cancel", key=f"{key}_no"):
        st.session_state.pop(flag, None)
        st.rerun()
    if confirmed:
        st.session_state.pop(flag, None)
        return True
    return False


def flash(message: str, kind: str = "success") -> None:
    """Queue a message to show after the next rerun."""
    st.session_state.setdefault("_flash", []).append((kind, message))


def show_flash() -> None:
    for kind, message in st.session_state.pop("_flash", []):
        getattr(st, kind if kind in {"success", "info", "warning", "error"} else "info")(message)


def lines_to_list(text: str) -> list[str]:
    return [line.strip(" -•\t") for line in (text or "").split("\n") if line.strip(" -•\t")]


def list_to_lines(items: list[str] | None) -> str:
    return "\n".join(items or [])


def student_label(student: dict[str, Any]) -> str:
    return f"{student.get('full_name', '')} · {student.get('student_code', '')} · {student.get('target_role', '')}"
