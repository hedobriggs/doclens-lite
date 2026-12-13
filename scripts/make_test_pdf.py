"""Builds tests/remote/cafe-handbook.pdf, an invented 3-page staff handbook that
scripts/remote_test.py uploads as a second test document. All names are made up.

Run: pip install reportlab && python scripts/make_test_pdf.py
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

PAGES = [
    (
        "Brightwater Café: Staff Handbook",
        [
            ("Welcome", "Brightwater Café was opened in June 2018 by Tom and Ana Reyes. It started at "
             "5 Mill Lane and moved to 22 Harbour Road, Whitby, in 2021."),
            ("Opening hours", "The café opens Monday to Friday from 7:00 to 18:00 and Saturday from 8:00 "
             "to 16:00. It is closed on Sundays."),
            ("Pay", "Staff are paid £12.60 an hour, every two weeks on a Friday. Hours over 40 in a "
             "week are paid at one and a half times the normal rate."),
            ("Probation", "New staff work a probation period of 3 months. The manager, Jenna Morris, "
             "reviews each new starter at the end of it."),
        ],
    ),
    (
        "Working here",
        [
            ("Holidays", "Full-time staff get 28 days of paid holiday a year, including bank holidays. "
             "Ask for holiday at least 4 weeks in advance."),
            ("Sickness", "If you are ill, phone Jenna Morris before 6:30 on the day. A fit note from a "
             "doctor is needed after 7 days off sick."),
            ("Uniform", "The café gives each person two branded shirts and one apron. Staff wear their "
             "own black trousers and closed shoes."),
            ("Staff discount", "Staff get 30% off food and drink while on shift and 15% off when not "
             "working."),
            ("Training", "Everyone completes Level 2 Food Hygiene within their first month, paid for by "
             "the café. A first aid course for all staff is planned for spring 2027 but has not been "
             "booked yet."),
        ],
    ),
    (
        "Leaving",
        [
            ("Notice", "During probation, either side may end employment with one week's notice. "
             "After probation, staff give 4 weeks' notice in writing."),
            ("Final pay", "Final pay, including any holiday not taken, is paid with the next normal "
             "pay run."),
            ("Returning kit", "Shirts and aprons must be returned on the last day."),
        ],
    ),
]


def main() -> None:
    out = Path(__file__).resolve().parent.parent / "tests" / "remote" / "cafe-handbook.pdf"
    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], fontSize=18, spaceAfter=14)
    body = ParagraphStyle("b", parent=styles["BodyText"], fontSize=11, leading=15)
    story = []
    for index, (page_title, sections) in enumerate(PAGES):
        story.append(Paragraph(page_title, title))
        for number, (name, text) in enumerate(sections, start=1):
            story.append(Paragraph(f"<b>{index + 1}.{number} {name}.</b> {text}", body))
            story.append(Spacer(1, 0.25 * cm))
        if index < len(PAGES) - 1:
            story.append(PageBreak())
    SimpleDocTemplate(str(out), pagesize=A4, title="Staff handbook (test document)",
                      leftMargin=2.2 * cm, rightMargin=2.2 * cm).build(story)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
