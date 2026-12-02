"""Download buttons for feedback PDFs (built on demand to keep pages fast)."""

from __future__ import annotations

import streamlit as st

from src.database import DatabaseError
from src.report_service import build_assessment_report


def pdf_download_button(assessment_id: str, report_status: str | None, key: str) -> None:
    """Show 'Prepare PDF' → 'Download PDF' for one assessment's feedback report."""
    if report_status is None:
        st.caption("No feedback report yet")
        return
    cache_key = f"_pdf_{key}_{assessment_id}"
    generated = st.session_state.get(cache_key)
    if generated is None:
        label = "Prepare PDF" if report_status == "approved" else "Prepare draft PDF"
        if st.button(label, key=f"{cache_key}_prep"):
            try:
                with st.spinner("Building PDF…"):
                    st.session_state[cache_key] = build_assessment_report(assessment_id)
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)
        return
    st.download_button(
        "⬇ Download PDF" if generated.approved else "⬇ Download DRAFT PDF",
        generated.pdf, file_name=generated.filename, mime="application/pdf",
        key=f"{cache_key}_dl", type="primary" if generated.approved else "secondary",
    )


def clear_pdf_cache(assessment_id: str | None = None) -> None:
    """Forget prepared PDFs (all, or one assessment's) after a report changes."""
    for key in [k for k in st.session_state.keys() if str(k).startswith("_pdf_")]:
        if assessment_id is None or str(key).endswith(assessment_id):
            del st.session_state[key]
