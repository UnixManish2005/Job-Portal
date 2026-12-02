"""Create FICTIONAL sample resumes in assets/sample_resumes/ for demos and tests.

    python scripts/generate_sample_resumes.py

The people, colleges and links are invented. Emails use example.com.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "sample_resumes"

STRONG = {
    "name": "Aarav Demo",
    "contact": "aarav.demo@example.com | +91 90000 00000 | Pune",
    "links": "linkedin.com/in/aarav-demo-example | github.com/aarav-demo-example",
    "sections": [
        ("Professional Summary", [
            "Final-year MCA student preparing for a Data Analyst role, with hands-on projects in SQL, "
            "Excel and Power BI and a two-month analytics internship.",
        ]),
        ("Education", [
            "Master of Computer Applications (MCA), Demo Institute of Technology, 2024 - 2026, CGPA 8.1",
            "BSc Computer Science, Example University, 2021 - 2024, 74%",
        ]),
        ("Technical Skills", [
            "SQL, Excel (pivot tables, lookups), Power BI, Python (pandas), data cleaning, statistics, dashboard design",
        ]),
        ("Projects", [
            "Retail Sales Dashboard",
            "• Built a Power BI dashboard for 12 months of sample retail data covering 40,000 rows.",
            "• Cleaned data in Excel and SQL; reduced manual reporting time by 30% for the class case study.",
            "Student Attendance Analysis",
            "• Analysed attendance records with pandas and presented insights to the department.",
            "• Identified two weekdays with 15% lower attendance and suggested schedule changes.",
            "College Fest Website",
            "• We made a website for the fest as a team of five.",
        ]),
        ("Internship Experience", [
            "Data Analytics Intern, Sample Analytics Pvt Ltd (fictional), Jun 2025 - Aug 2025",
            "• Prepared weekly Excel reports and wrote SQL queries to validate sales figures.",
        ]),
        ("Certifications", ["Introductory SQL for Data Analysis (online course), 2025"]),
        ("Achievements", ["Second place, inter-college data visualisation contest, 2025"]),
    ],
}

WEAK = {
    "name": "Rohan Example",
    "contact": "rohan.example@example.com",
    "links": "",
    "sections": [
        ("Career Objective", [
            "To work in a challenging position in an esteemed organisation and utilise my skills for the growth of the organisation.",
        ]),
        ("Education", ["BSc Computer Science, Example University, 2025 - 2022"]),
        ("Skills", ["Python, Java, HTML"]),
        ("Projects", ["Library System", "We developed a library management system in our team."]),
        ("Personal Details", ["Date of Birth: 01/01/2000", "Marital Status: Single"]),
    ],
}


def build_pdf(resume: dict, path: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    story = [Paragraph(resume["name"], styles["Title"]), Paragraph(resume["contact"], styles["Normal"])]
    if resume["links"]:
        story.append(Paragraph(resume["links"], styles["Normal"]))
    for heading, lines in resume["sections"]:
        story += [Spacer(1, 8), Paragraph(heading, styles["Heading2"])]
        story += [Paragraph(line, styles["Normal"]) for line in lines]
    SimpleDocTemplate(str(path), pagesize=A4, title=f"{resume['name']} resume (fictional)").build(story)


def build_docx(resume: dict, path: Path) -> None:
    import docx

    document = docx.Document()
    document.add_heading(resume["name"], level=0)
    document.add_paragraph(resume["contact"])
    if resume["links"]:
        document.add_paragraph(resume["links"])
    for heading, lines in resume["sections"]:
        document.add_heading(heading, level=1)
        for line in lines:
            document.add_paragraph(line)
    document.save(str(path))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    build_pdf(STRONG, OUT / "sample_resume_data_analyst.pdf")
    build_docx(STRONG, OUT / "sample_resume_data_analyst.docx")
    build_pdf(WEAK, OUT / "sample_resume_needs_work.pdf")
    build_docx(WEAK, OUT / "sample_resume_needs_work.docx")
    print(f"Wrote sample resumes to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
