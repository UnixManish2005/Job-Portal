"""Standard HR and behavioural interview question bank.

These questions are seeded into ``interview_questions`` (see
``scripts/generate_seed.py``). Every mock interview uses the same fixed core
set (``CORE_QUESTION_TEXTS``) so assessments stay consistent between students
and trainers. The remaining standard questions are kept as practice material
for students (coaching tools and feedback suggestions).
"""

from __future__ import annotations

from dataclasses import dataclass

QUESTION_CATEGORIES: dict[str, str] = {
    "introduction": "Introduction",
    "resume": "Resume walkthrough",
    "behavioural": "Behavioural",
    "situational": "Situational",
    "hr": "HR",
    "closing": "Candidate questions and closing",
}


@dataclass(frozen=True)
class StandardQuestion:
    category: str
    text: str
    guidance: str
    criterion_key: str
    star_applicable: bool
    display_order: int


STANDARD_QUESTIONS: tuple[StandardQuestion, ...] = (
    # Introduction (0–2 min)
    StandardQuestion(
        "introduction", "Tell me about yourself.",
        "Look for a structured 60–120 second answer linking education, projects and interest in the target role.",
        "self_introduction", False, 10,
    ),
    # Resume walkthrough (2–6 min)
    StandardQuestion(
        "resume", "Walk me through your resume.",
        "Check that the student can explain each section, their personal contribution to projects and any gaps.",
        "resume_quality", False, 20,
    ),
    StandardQuestion(
        "resume", "Which achievement are you most proud of?",
        "Look for a specific achievement, the student's own role and a clear result.",
        "resume_quality", True, 30,
    ),
    # Behavioural (6–13 min)
    StandardQuestion(
        "behavioural", "Describe a situation where you worked in a team.",
        "Listen for the team goal, the student's own responsibilities and how they coordinated with others.",
        "behavioural", True, 40,
    ),
    StandardQuestion(
        "behavioural", "Tell me about a disagreement with a teammate.",
        "Look for a respectful, solution-focused approach and what the student learned.",
        "behavioural", True, 50,
    ),
    StandardQuestion(
        "behavioural", "Describe a mistake you made and how you handled it.",
        "Look for ownership, corrective action and reflection — not blame of others.",
        "behavioural", True, 60,
    ),
    StandardQuestion(
        "behavioural", "Tell me about a time you received difficult feedback.",
        "Look for openness to feedback and a concrete change the student made afterwards.",
        "behavioural", True, 70,
    ),
    StandardQuestion(
        "behavioural", "Describe a situation where you took initiative.",
        "Look for a self-started action beyond what was required and its outcome.",
        "behavioural", True, 80,
    ),
    StandardQuestion(
        "behavioural", "How do you manage deadlines?",
        "Look for a real method (planning, prioritising, early communication) backed by an example.",
        "behavioural", True, 90,
    ),
    StandardQuestion(
        "behavioural", "Tell me about a challenge you overcame.",
        "Look for a specific challenge, the actions taken and the result or lesson.",
        "behavioural", True, 100,
    ),
    # Situational (13–17 min)
    StandardQuestion(
        "situational", "What would you do if you could not complete a task before the deadline?",
        "Good answers communicate early, explain the reason, propose options and prioritise.",
        "situational", False, 110,
    ),
    StandardQuestion(
        "situational", "How would you handle multiple urgent responsibilities?",
        "Look for prioritisation by impact and urgency, and clarifying priorities with the manager.",
        "situational", False, 120,
    ),
    StandardQuestion(
        "situational", "What would you do if you disagreed with your manager?",
        "Look for respectful private discussion with reasons and data, then commitment to the decision.",
        "situational", False, 130,
    ),
    StandardQuestion(
        "situational", "How would you respond to constructive criticism?",
        "Look for listening, asking clarifying questions and acting on the feedback.",
        "situational", False, 140,
    ),
    StandardQuestion(
        "situational", "What would you do if you noticed an ethical or confidentiality issue?",
        "Look for recognising the issue, not acting alone inappropriately, and escalating through the right channel.",
        "situational", False, 150,
    ),
    # HR (13–17 min)
    StandardQuestion(
        "hr", "Why should we hire you?",
        "Look for a specific match between the student's evidence (projects, skills, attitude) and the role.",
        "career_clarity", False, 160,
    ),
    StandardQuestion(
        "hr", "Why are you interested in this role?",
        "Look for specific, genuine reasons and awareness of what the role involves.",
        "career_clarity", False, 170,
    ),
    StandardQuestion(
        "hr", "What are your strengths and development areas?",
        "Look for strengths supported by examples and an honest development area with an improvement plan.",
        "professionalism", False, 180,
    ),
    StandardQuestion(
        "hr", "Where do you see yourself in three years?",
        "Look for realistic goals connected to the target role.",
        "career_clarity", False, 190,
    ),
    StandardQuestion(
        "hr", "What are your expectations from your first job?",
        "Look for realistic expectations about learning, responsibility and growth.",
        "career_clarity", False, 200,
    ),
    # Closing (17–20 min)
    StandardQuestion(
        "closing", "Do you have any questions for the interviewer?",
        "Look for at least one thoughtful question about the role, team or learning opportunities.",
        "etiquette", False, 210,
    ),
)

# The fixed core set asked in EVERY mock interview, in this order (about 15 minutes).
# Using the same eight questions for every student keeps assessments consistent
# and comparable between trainers. Together they inform every rubric criterion;
# communication, professionalism and etiquette are observed throughout.
CORE_QUESTION_TEXTS: tuple[str, ...] = (
    "Tell me about yourself.",
    "Walk me through your resume.",
    "Describe a situation where you worked in a team.",
    "Describe a mistake you made and how you handled it.",
    "What would you do if you could not complete a task before the deadline?",
    "What would you do if you disagreed with your manager?",
    "Why are you interested in this role?",
    "Do you have any questions for the interviewer?",
)

STAR_ELEMENTS: tuple[str, ...] = ("situation", "task", "action", "result")
STAR_LABELS = {
    "situation": "Situation — context was described",
    "task": "Task — their responsibility was clear",
    "action": "Action — their own actions were explained",
    "result": "Result — outcome or learning was shared",
}
