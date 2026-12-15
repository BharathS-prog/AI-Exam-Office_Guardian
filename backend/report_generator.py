import os
from pathlib import Path
from datetime import datetime
from fpdf import FPDF

BASE_DIR = Path(__file__).resolve().parent
EVIDENCE_DIR = Path(os.environ.get("GUARDIAN_DATA_DIR") or BASE_DIR) / "evidence"

class GuardianPDFReport(FPDF):
    def __init__(self, session_id):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.session_id = session_id
        self.set_auto_page_break(auto=True, margin=18)

    def header(self):
        # Header banner styling
        self.set_fill_color(14, 20, 36) # Dark navy
        self.rect(0, 0, 210, 28, "F")

        # Title
        self.set_font("Helvetica", "B", 15)
        self.set_text_color(0, 242, 254) # Electric cyan
        self.set_xy(12, 6)
        self.cell(0, 8, "AI EXAM & OFFICE GUARDIAN", 0, 1, "L")

        # Subtitle
        self.set_font("Helvetica", "I", 9)
        self.set_text_color(148, 163, 184) # Muted slate
        self.set_xy(12, 14)
        self.cell(0, 6, "OFFICIAL INTEGRITY MONITORING & COMPLIANCE AUDIT REPORT", 0, 1, "L")

        self.set_text_color(30, 41, 59)
        self.set_y(34)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(148, 163, 184)
        self.cell(0, 8, f"AI Exam & Office Guardian | Session: {self.session_id} | Page {self.page_no()}", 0, 0, "C")


def sanitize_text(text):
    """Sanitize strings to ASCII/latin-1 for standard FPDF fonts."""
    if text is None:
        return ""
    return str(text).encode("latin-1", "replace").decode("latin-1")


def generate_session_pdf(session_id, violations_data, stats_data=None):
    """
    Generates a formal compliance & proctoring PDF audit report.
    Returns the binary bytes of the PDF.
    """
    pdf = GuardianPDFReport(session_id=session_id)
    pdf.add_page()

    # Document Metadata Box
    pdf.set_fill_color(245, 247, 250)
    pdf.set_draw_color(203, 213, 225)
    pdf.rect(12, 34, 186, 26, "DF")

    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(15, 23, 42)
    pdf.set_xy(16, 37)
    pdf.cell(50, 6, "MONITORING SESSION:", 0, 0)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(50, 6, sanitize_text(session_id), 0, 1)

    pdf.set_font("Helvetica", "B", 10)
    pdf.set_xy(16, 44)
    pdf.cell(50, 6, "GENERATED TIMESTAMP:", 0, 0)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(50, 6, datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC"), 0, 1)

    pdf.set_font("Helvetica", "B", 10)
    pdf.set_xy(16, 51)
    pdf.cell(50, 6, "TOTAL REVIEW EVENTS:", 0, 0)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(50, 6, str(len(violations_data)), 0, 1)

    # Summary Statistics section
    total_violations = len(violations_data)
    high_priority = sum(1 for v in violations_data if v.get("score", 0) >= 40 or "PHONE" in v.get("violation_type", ""))
    reviewed_count = sum(1 for v in violations_data if v.get("status") == "REVIEWED")

    pdf.set_y(66)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 8, "1. Executive Audit Summary", 0, 1, "L")

    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(71, 85, 105)
    summary_text = (
        f"This report records all potential compliance anomalies and device detections identified by the "
        f"computer-vision edge monitoring pipeline during session '{session_id}'. "
        f"Out of {total_violations} recorded candidate signals, {high_priority} were flagged as high-priority "
        f"signals (Score >= 40 or persistent device association). A total of {reviewed_count} events have been "
        f"formally validated by an authorized proctor."
    )
    pdf.multi_cell(186, 5, sanitize_text(summary_text))
    pdf.ln(4)

    # Disclaimer note
    pdf.set_fill_color(254, 242, 242) # subtle light red
    pdf.set_draw_color(252, 165, 165)
    pdf.rect(12, pdf.get_y(), 186, 14, "DF")
    pdf.set_xy(15, pdf.get_y() + 2)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(185, 28, 28)
    pdf.cell(0, 4, "HUMAN REVIEW REQUIREMENT:", 0, 1)
    pdf.set_font("Helvetica", "", 7.5)
    pdf.set_x(15)
    pdf.cell(0, 4, "Automated detections are preliminary review signals and do not constitute conclusive evidence of misconduct without proctor review.", 0, 1)
    pdf.ln(6)

    # Event Table
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 8, "2. Recorded Review Signals Log", 0, 1, "L")

    # Table Header
    pdf.set_fill_color(226, 232, 240)
    pdf.set_draw_color(203, 213, 225)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_text_color(30, 41, 59)

    col_widths = [16, 26, 68, 22, 26, 28]
    headers = ["ID", "Candidate", "Observed Detection", "Risk Score", "Status", "Timestamp"]

    for w, h in zip(col_widths, headers):
        pdf.cell(w, 7, h, 1, 0, "C", True)
    pdf.ln()

    # Table Rows
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(51, 65, 85)

    evidence_to_embed = []

    for v in violations_data[:40]: # First 40 in table
        # Page break check
        if pdf.get_y() > 260:
            pdf.add_page()
            # Re-draw header
            pdf.set_font("Helvetica", "B", 8.5)
            for w, h in zip(col_widths, headers):
                pdf.cell(w, 7, h, 1, 0, "C", True)
            pdf.ln()
            pdf.set_font("Helvetica", "", 8)

        v_id = str(v.get("id", ""))
        user = sanitize_text(v.get("user_id", "Unknown"))
        v_type = sanitize_text(v.get("violation_type", "REVIEW"))
        score = f"{v.get('score', 0)}/100"
        status = sanitize_text(v.get("status", "PENDING"))
        t_stamp = sanitize_text(v.get("timestamp", ""))
        if "T" in t_stamp:
            t_stamp = t_stamp.split("T")[-1]

        pdf.cell(col_widths[0], 6, v_id, 1, 0, "C")
        pdf.cell(col_widths[1], 6, user, 1, 0, "L")
        pdf.cell(col_widths[2], 6, v_type[:38], 1, 0, "L")
        pdf.cell(col_widths[3], 6, score, 1, 0, "C")
        pdf.cell(col_widths[4], 6, status, 1, 0, "C")
        pdf.cell(col_widths[5], 6, t_stamp[:12], 1, 1, "C")

        ep = v.get("evidence_path")
        if ep and len(evidence_to_embed) < 4:
            clean_fname = Path(str(ep).replace("\\", "/")).name
            fpath = EVIDENCE_DIR / clean_fname
            if fpath.is_file():
                evidence_to_embed.append({
                    "id": v_id,
                    "user": user,
                    "type": v_type,
                    "score": score,
                    "path": str(fpath)
                })

    # Embedded Evidence Screenshots Section
    if evidence_to_embed:
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(0, 8, "3. Visual Evidence Exhibits", 0, 1, "L")
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(71, 85, 105)
        pdf.cell(0, 6, "Below are verified photographic captures of candidate review moments:", 0, 1, "L")
        pdf.ln(2)

        # Place up to 4 images (2 per row)
        img_w = 88
        img_h = 60
        positions = [
            (14, 48),
            (108, 48),
            (14, 130),
            (108, 130)
        ]

        for idx, ev in enumerate(evidence_to_embed[:4]):
            x, y = positions[idx]
            try:
                pdf.image(ev["path"], x=x, y=y, w=img_w, h=img_h)
                # Border around image
                pdf.set_draw_color(203, 213, 225)
                pdf.rect(x, y, img_w, img_h)

                # Caption
                pdf.set_xy(x, y + img_h + 1)
                pdf.set_font("Helvetica", "B", 7.5)
                pdf.set_text_color(15, 23, 42)
                pdf.cell(img_w, 4, f"Exhibit #{ev['id']} | Candidate: {ev['user']} | Risk: {ev['score']}", 0, 1, "L")
                pdf.set_font("Helvetica", "", 7)
                pdf.set_x(x)
                pdf.cell(img_w, 4, f"Pattern: {ev['type']}", 0, 1, "L")
            except Exception as exc:
                pdf.set_xy(x, y)
                pdf.cell(img_w, img_h, "[Image Error]", 1, 0, "C")

        # Proctor Signature Block
        pdf.set_y(220)
        pdf.set_draw_color(148, 163, 184)
        pdf.line(14, 245, 84, 245)
        pdf.line(114, 245, 184, 245)

        pdf.set_xy(14, 247)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(70, 5, "AUTHORIZED PROCTOR SIGNATURE", 0, 0, "L")

        pdf.set_xy(114, 247)
        pdf.cell(70, 5, "DATE OF COMPLIANCE VERIFICATION", 0, 1, "L")

    return pdf.output(dest="S").encode("latin-1")
