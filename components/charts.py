"""Plotly chart builders with a consistent, accessible style."""

from __future__ import annotations

from typing import Any

import plotly.graph_objects as go

from components.ui import CATEGORY_COLOURS
from src.progress_tracker import AttemptRecord
from src.scoring import CATEGORY_BY_CODE, RUBRIC, READINESS_CATEGORIES

FONT = dict(family="Inter, Segoe UI, Helvetica, Arial, sans-serif", size=13, color="#1F2937")
ACCENT = "#0F4C5C"
FIRST_COLOUR = "#9CA3AF"


def _layout(fig: go.Figure, height: int = 340, **kwargs: Any) -> go.Figure:
    fig.update_layout(
        font=FONT, height=height, margin=dict(l=10, r=10, t=40, b=10),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        hoverlabel=dict(font_size=12), **kwargs,
    )
    fig.update_xaxes(showgrid=False, linecolor="#D1D5DB")
    fig.update_yaxes(gridcolor="#EEF0F3", zeroline=False)
    return fig


def category_distribution(counts: dict[str, int], title: str = "Readiness categories (latest per student)") -> go.Figure:
    codes = [c.code for c in READINESS_CATEGORIES]
    labels = [f"{c} · {CATEGORY_BY_CODE[c].label}" for c in codes]
    values = [counts.get(c, 0) for c in codes]
    fig = go.Figure(go.Bar(
        x=values, y=labels, orientation="h", marker_color=[CATEGORY_COLOURS[c] for c in codes],
        text=values, textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: %{x} student(s)<extra></extra>",
    ))
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(title_text="Students", rangemode="tozero", dtick=1 if max(values or [0]) < 10 else None)
    return _layout(fig, title=title, showlegend=False)


def score_histogram(totals: list[int], title: str = "Latest score distribution") -> go.Figure:
    fig = go.Figure(go.Histogram(x=totals, xbins=dict(start=0, end=100, size=10), marker_color=ACCENT,
                                 hovertemplate="Score %{x}: %{y} student(s)<extra></extra>"))
    for threshold in (55, 70, 85):
        fig.add_vline(x=threshold, line_dash="dot", line_color="#9CA3AF")
    fig.update_xaxes(title_text="Total score", range=[0, 100])
    fig.update_yaxes(title_text="Students", dtick=1)
    return _layout(fig, title=title, bargap=0.08)


def role_breakdown(rows: list[dict[str, Any]]) -> go.Figure:
    """rows: [{'role': str, 'average': float, 'count': int}]"""
    rows = sorted(rows, key=lambda r: r["average"])
    fig = go.Figure(go.Bar(
        x=[r["average"] for r in rows], y=[r["role"] for r in rows], orientation="h", marker_color=ACCENT,
        text=[f"{r['average']:.0f} (n={r['count']})" for r in rows], textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: average %{x:.1f}<extra></extra>",
    ))
    fig.update_xaxes(range=[0, 100], title_text="Average latest score")
    return _layout(fig, title="Average latest score by target role", showlegend=False)


def score_trend(history: list[AttemptRecord]) -> go.Figure:
    fig = go.Figure()
    bands = [(85, 100, "A"), (70, 85, "B"), (55, 70, "C"), (0, 55, "D")]
    for low, high, code in bands:
        fig.add_hrect(y0=low, y1=high, fillcolor=CATEGORY_COLOURS[code], opacity=0.06, line_width=0,
                      annotation_text=code, annotation_position="right", annotation_font_color=CATEGORY_COLOURS[code])
    fig.add_trace(go.Scatter(
        x=[r.label for r in history], y=[r.total_score for r in history], mode="lines+markers+text",
        line=dict(color=ACCENT, width=3), marker=dict(size=10, color=[CATEGORY_COLOURS[r.readiness_category] for r in history]),
        text=[f"HR {r.total_score}" + (f" · final {r.final_label}" if r.quiz_total else "") for r in history],
        textposition="top center",
        customdata=[[r.assessment_date, r.readiness_category, r.final_label,
                     f"{r.quiz_correct}/{r.quiz_total}" if r.quiz_total else "—"] for r in history],
        hovertemplate="%{x} (%{customdata[0]})<br>HR %{y}/100 · Category %{customdata[1]}"
                      "<br>ML/DL %{customdata[3]} · Final %{customdata[2]}<extra></extra>",
    ))
    fig.update_yaxes(range=[0, 110], title_text="HR score (out of 100)")
    return _layout(fig, title="HR score by mock interview (category bands A–D) with final score", showlegend=False)


def criterion_comparison(history: list[AttemptRecord]) -> go.Figure:
    """Grouped bars (percent of maximum) for every attempt, per criterion."""
    fig = go.Figure()
    palette = ["#9CA3AF", "#5B8A97", ACCENT, "#082F38", "#1D5FA8", "#6D28D9"]
    names = [c.name for c in RUBRIC]
    for i, record in enumerate(history[-6:]):
        fig.add_trace(go.Bar(
            name=record.label, y=names,
            x=[round(100 * (record.criterion_scores.get(c.key, 0) / c.max_score), 1) for c in RUBRIC],
            orientation="h", marker_color=palette[i % len(palette)],
            hovertemplate="%{y}: %{x}%<extra>" + record.label + "</extra>",
        ))
    fig.add_vline(x=60, line_dash="dot", line_color="#B3261E", annotation_text="Focus threshold",
                  annotation_position="top")
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(range=[0, 100], title_text="% of criterion maximum")
    return _layout(fig, height=440, title="Category-wise comparison", barmode="group",
                   legend=dict(orientation="h", y=-0.15))


def criterion_heatmap(history: list[AttemptRecord]) -> go.Figure:
    z = [[round(100 * r.criterion_scores.get(c.key, 0) / c.max_score) for r in history] for c in RUBRIC]
    fig = go.Figure(go.Heatmap(
        z=z, x=[r.label for r in history], y=[c.name for c in RUBRIC], zmin=0, zmax=100,
        colorscale=[[0, "#F6D5D2"], [0.55, "#F7E7C6"], [0.7, "#D6E6F5"], [1, "#CFEBDC"]],
        text=[[f"{v}%" for v in row] for row in z], texttemplate="%{text}", showscale=False,
        hovertemplate="%{y} · %{x}: %{z}%<extra></extra>",
    ))
    fig.update_yaxes(autorange="reversed")
    return _layout(fig, height=380, title="Criterion scores over time (% of maximum)")


def score_gauge(total: int, code: str) -> go.Figure:
    fig = go.Figure(go.Indicator(
        mode="gauge+number", value=total, number=dict(suffix=" / 100", font=dict(size=30)),
        gauge=dict(
            axis=dict(range=[0, 100], tickvals=[0, 55, 70, 85, 100]),
            bar=dict(color=CATEGORY_COLOURS.get(code, ACCENT), thickness=0.3),
            steps=[dict(range=[0, 55], color="#FBEDEC"), dict(range=[55, 70], color="#FBF3E4"),
                   dict(range=[70, 85], color="#E9F1FA"), dict(range=[85, 100], color="#E7F4EC")],
        ),
    ))
    return _layout(fig, height=220)
