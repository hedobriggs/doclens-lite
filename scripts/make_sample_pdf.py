"""Builds samples/tenancy-agreement.pdf, an invented 3-page agreement for the demo.

All names, addresses and amounts are made up.
Run: pip install reportlab && python scripts/make_sample_pdf.py
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

PAGES = [
    (
        "Assured Shorthold Tenancy Agreement",
        [
            ("Parties", "This agreement is made on 1 March 2026 between Maple Row Lettings Ltd "
             "(the Landlord) and Sam Taylor (the Tenant)."),
            ("The property", "Flat 4, 18 Orchard Street, Leeds LS6 2PQ, a furnished one-bedroom flat "
             "with use of the shared garden and one bicycle space."),
            ("Term", "The tenancy is for a fixed term of 12 months, starting on 1 March 2026 and "
             "ending on 28 February 2027."),
            ("Rent", "The rent is £1,150 per month, paid by standing order on the 1st day of each "
             "month. Rent paid more than 14 days late may be charged interest at 3% above the Bank "
             "of England base rate."),
            ("Deposit", "The Tenant pays a deposit of £1,325, which is protected with the Deposit "
             "Protection Service within 30 days of receipt. It is returned within 10 days of the "
             "end of the tenancy, less any agreed deductions."),
        ],
    ),
    (
        "Living in the property",
        [
            ("Bills", "The Tenant pays electricity, gas, water, broadband and council tax. The "
             "Landlord pays building insurance and the service charge."),
            ("Pets", "No pets may be kept without the Landlord's written permission. Permission "
             "will not be unreasonably refused for one cat or one small caged animal."),
            ("Repairs", "The Tenant must report any damage or disrepair in writing within 7 days. "
             "The Landlord will fix urgent problems, such as no heating or hot water, within 24 hours, "
             "and other repairs within 14 days."),
            ("Access", "The Landlord may visit the property to inspect or repair it after giving at "
             "least 24 hours' written notice, except in an emergency."),
            ("Smoking", "Smoking and vaping are not allowed anywhere inside the property."),
        ],
    ),
    (
        "Ending the tenancy",
        [
            ("Break clause", "Either party may end the tenancy early after the first 6 months by "
             "giving the other at least two months' written notice."),
            ("Notice by the Tenant", "After the fixed term ends, the Tenant may leave by giving at "
             "least one month's written notice, ending on the last day of a rental period."),
            ("Moving out", "The Tenant must return all keys and leave the property clean, with "
             "furniture in the same condition as listed in the inventory, allowing for fair wear "
             "and tear."),
            ("Signatures", "Signed by Priya Shah for Maple Row Lettings Ltd and by Sam Taylor, "
             "1 March 2026."),
        ],
    ),
]


def main() -> None:
    out = Path(__file__).resolve().parent.parent / "samples" / "tenancy-agreement.pdf"
    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], fontSize=18, spaceAfter=14)
    body = ParagraphStyle("b", parent=styles["BodyText"], fontSize=11, leading=15)
    story = []
    for index, (page_title, sections) in enumerate(PAGES):
        story.append(Paragraph(page_title, title))
        for number, (name, text) in enumerate(sections, start=1):
            story.append(Paragraph(f"<b>{index + 1}.{number} {name}.</b> {text}", body))
            story.append(Spacer(1, 0.25 * cm))
        story.append(Spacer(1, 0.5 * cm))
        if index < len(PAGES) - 1:
            story.append(PageBreak())
    SimpleDocTemplate(str(out), pagesize=A4, title="Tenancy agreement (sample)",
                      leftMargin=2.2 * cm, rightMargin=2.2 * cm).build(story)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
