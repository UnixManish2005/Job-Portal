"""Progress tracking and dashboard analytics."""

from __future__ import annotations

from src.analytics import compute_dashboard_metrics, latest_per_student
from src.progress_tracker import (
    action_summary,
    build_history,
    criterion_change,
    criterion_matrix,
    improvement_summary,
    recurring_improvement_areas,
    score_progression,
    weakness_analysis,
)
from src.scoring import RUBRIC, readiness_category


def history_from(score_sets, student_id="s1"):
    assessments, evidence = [], []
    for i, values in enumerate(score_sets, start=1):
        aid = f"{student_id}-a{i}"
        total = sum(values)
        assessments.append({"assessment_id": aid, "student_id": student_id, "attempt_number": i,
                            "assessment_date": f"2026-0{i}-01", "total_score": total,
                            "readiness_category": readiness_category(total).code, "target_role": "Data Analyst"})
        evidence += [{"assessment_id": aid, "criterion_key": c.key, "score": v} for c, v in zip(RUBRIC, values)]
    return assessments, evidence


ATTEMPTS = [
    [9, 6, 6, 11, 8, 6, 5, 4],     # 55 C: communication 40%, behavioural 55%, career 50% weak
    [11, 7, 8, 14, 10, 7, 7, 4],   # 68 C: communication 53% weak (repeated), career resolved
    [13, 9, 8, 17, 13, 9, 8, 5],   # 82 B: communication still 53% weak
]


def test_history_is_ordered_by_attempt():
    assessments, evidence = history_from(ATTEMPTS)
    history = build_history(list(reversed(assessments)), evidence)
    assert [r.attempt_number for r in history] == [1, 2, 3]
    assert history[0].criterion_scores["communication"] == 6


def test_score_progression_and_changes():
    history = build_history(*history_from(ATTEMPTS))
    df = score_progression(history)
    assert list(df["Final score"]) == ["55 / 100", "68 / 100", "82 / 100"]   # no ML/DL here: final = HR
    assert list(df["HR /100"]) == [55, 68, 82]
    assert list(df["HR change vs first"]) == [0, 13, 27]
    assert df["HR change vs previous"].iloc[2] == 14


def test_weakness_analysis_repeated_resolved_new():
    history = build_history(*history_from(ATTEMPTS))
    w = weakness_analysis(history)
    assert "Communication and listening" in w.repeated
    assert "Behavioural competencies" in w.resolved
    assert "Career clarity and motivation" in w.resolved
    assert w.new == []


def test_zero_score_counts_as_weakness():
    history = build_history(*history_from([[0, 6, 12, 16, 12, 8, 8, 4], [12, 8, 12, 16, 12, 8, 8, 4]]))
    assert "Resume quality and credibility" in weakness_analysis(history).resolved


def test_new_weakness_detected():
    history = build_history(*history_from([[12, 8, 12, 16, 12, 8, 8, 4], [12, 8, 12, 16, 12, 8, 8, 1]]))
    assert weakness_analysis(history).new == ["Interview etiquette"]


def test_recurring_areas_and_summary():
    history = build_history(*history_from(ATTEMPTS))
    recurring = dict(recurring_improvement_areas(history))
    assert recurring["Communication and listening"] == 3
    summary = improvement_summary(history)
    assert summary == {"attempts": 3, "first_score": 55, "latest_score": 82, "best_score": 82, "change": 27,
                       "first_final": "55 / 100", "latest_final": "82 / 100", "first_quiz": None, "latest_quiz": None,
                       "first_category": "C", "latest_category": "B"}


def test_final_label_with_ml_dl_marks():
    assessments, evidence = history_from(ATTEMPTS[:1])
    assessments[0].update(quiz_correct=11, quiz_total=15, final_score=55 + 11)
    record = build_history(assessments, evidence)[0]
    assert record.final_label == "66 / 115"
    assert score_progression([record])["ML/DL"].iloc[0] == "11/15"


def test_criterion_tables():
    history = build_history(*history_from(ATTEMPTS))
    matrix = criterion_matrix(history)
    assert list(matrix.columns) == ["Mock 1", "Mock 2", "Mock 3"]
    assert matrix.loc["Communication and listening", "Mock 1"] == 40.0
    change = criterion_change(history).set_index("Criterion")
    assert change.loc["Behavioural competencies", "Change"] == 6


def test_empty_history():
    assert improvement_summary([]) == {"attempts": 0}
    assert weakness_analysis([]).repeated == []


def test_action_summary():
    summary = action_summary([{"completion_status": s} for s in ("pending", "pending", "in_progress", "completed")])
    assert summary == {"pending": 2, "in_progress": 1, "completed": 1, "open": 3}


def test_dashboard_uses_latest_assessment_per_student():
    a1, _ = history_from(ATTEMPTS, "s1")          # latest 82 (B)
    a2, _ = history_from([[14, 9, 14, 18, 14, 9, 9, 5]], "s2")  # 92 (A)
    a3, _ = history_from([[5, 4, 6, 8, 6, 4, 4, 2]], "s3")      # 39 (D)
    students = [{"student_id": s} for s in ("s1", "s2", "s3", "s4")]
    m = compute_dashboard_metrics(students, a1 + a2 + a3)
    assert m.total_students == 4
    assert m.total_assessments == 5
    assert m.students_assessed == 3
    assert m.interview_ready == 1
    assert m.nearly_ready == 1
    assert m.requiring_improvement == 1
    assert m.average_score == round((82 + 92 + 39) / 3, 1)
    assert latest_per_student(a1)["s1"]["attempt_number"] == 3


def test_dashboard_with_no_data():
    m = compute_dashboard_metrics([], [])
    assert m.average_score is None and m.students_assessed == 0
