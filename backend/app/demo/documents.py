"""Synthetic Knowledge Base documents for the BFSI demo (Task 08), and minimal PDF / DOCX writers.

The texts are invented for this demo (NISHJAY Bank is fictional) and contain no real policy, person or account data.
``make_pdf`` and ``make_docx`` produce small, valid files with real text layers, used by the demo loader and the tests
so that the ingestion pipeline is exercised on genuine PDF and DOCX structure (not on text pretending to be a file).
"""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

FRAUD_POLICY = [
    ("1 Purpose", "This synthetic policy of NISHJAY Bank defines how fraud alerts on card, UPI and transfer transactions are "
                  "investigated, resolved and escalated. It applies to every fraud investigator."),
    ("2 Automated investigation", "An automated investigation workflow may close an alert of low or medium severity as a false "
                                  "positive only when all mandatory transaction checks pass, the required evidence is available, no "
                                  "contradiction exists and no risk indicator is found. Critical alerts are always investigated by a human."),
    ("3 High value transactions", "A single debit of 2,00,000 INR or more is a high value indicator. The investigator must confirm the "
                                  "transaction with the customer through a verified channel before closing a high value alert."),
    ("4 Velocity and card testing", "Five or more transactions within one hour, or three or more failed card transactions within "
                                    "24 hours, indicate velocity abuse or card testing. Such cases require human review."),
    ("5 Escalation", "Cases with strong risk indicators are escalated to the fraud operations lead. The card or account may be "
                     "blocked under the escalation guideline only after a human decision."),
]
ESCALATION = [
    ("Escalation guideline", "Escalate a case when the risk score reaches the escalation threshold, when several independent indicators "
                             "are present, or when the customer reports the activity as unauthorised."),
    ("Human review", "A human reviewer records the final decision: confirmed fraud or false positive, with a short justification. "
                     "Pending or reversed transactions require confirmation of the final status before a decision."),
    ("Customer contact", "Contact the customer only through the registered channel. Never ask for a full card number, PIN or OTP."),
]
CARD_SOP = """INVESTIGATION SOP: CARD TRANSACTIONS

Merchant category review
Electronics and travel merchants are high-risk categories for card-not-present fraud. Review the merchant category of the
alerted transaction and compare it with the customer's usual spending.

Unusual hours
Transactions between midnight and 05:00 are reviewed together with the customer's history; an unusual hour alone does not
prove fraud.

Location and device
The bank does not record transaction location or device identifiers in this system. Alerts about location or new devices
must be reviewed by a human with information from the card network.
"""


def make_docx(paragraphs: list[tuple[str, str]]) -> bytes:
    """A minimal WordprocessingML document: each item is (heading, body)."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = []
    for heading, text in paragraphs:
        body.append(f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{escape(heading)}</w:t></w:r></w:p>')
        body.append(f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>")
    document = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {w}><w:body>{"".join(body)}</w:body></w:document>'
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


def make_pdf(pages: list[list[str]]) -> bytes:
    """A minimal PDF with one Helvetica text line per string, one list of lines per page."""

    def pdf_text(s: str) -> str:
        return s.encode("latin-1", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = []
    n_pages = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n_pages))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    font_id = 3 + 2 * n_pages
    for i, lines in enumerate(pages):
        stream = "BT /F1 11 Tf 14 TL 50 790 Td " + " ".join(f"({pdf_text(line)}) Tj T*" for line in lines) + " ET"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {4 + 2 * i} 0 R >>".encode())
        data = stream.encode("latin-1")
        objects.append(b"<< /Length " + str(len(data)).encode() + b" >>\nstream\n" + data + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def _pdf_pages(sections: list[tuple[str, str]], width: int = 85) -> list[list[str]]:
    pages = []
    for heading, text in sections:
        lines, cur = [heading.upper(), ""], ""
        for word in text.split():
            if len(cur) + len(word) + 1 > width:
                lines.append(cur)
                cur = ""
            cur = (cur + " " + word).strip()
        lines += [cur, ""]
        pages.append(lines)
    return pages


def demo_documents() -> list[tuple[str, str, str, bytes]]:
    """(filename, title, category, bytes) of the synthetic Knowledge Base."""
    return [
        ("fraud-investigation-policy.pdf", "Fraud Investigation Policy", "fraud_policy", make_pdf(_pdf_pages(FRAUD_POLICY))),
        ("escalation-guideline.docx", "Escalation Guideline", "escalation_guideline", make_docx(ESCALATION)),
        ("card-transactions-sop.txt", "Card Transactions SOP", "investigation_sop", CARD_SOP.encode("utf-8")),
    ]
