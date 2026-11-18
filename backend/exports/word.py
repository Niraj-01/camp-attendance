"""reported_cadets.docx: one table per school of cadets who checked in."""
from datetime import datetime
from itertools import groupby

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from ..config import CAMP, OUTPUT_DIR
from ..db import get_session
from .common import fmt, roster


def export(path=OUTPUT_DIR / "reported_cadets.docx"):
    with get_session() as s:
        rows = [r for r in roster(s) if r.att.check_in_time]

    doc = Document()
    doc.styles["Normal"].font.size = Pt(10)
    h = doc.add_heading(f"{CAMP['unit']}: {CAMP['name'].upper()}-{CAMP['number']} AT {CAMP['place']}", level=1)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    times = "".join(f"  |  {label} {CAMP[key]}" for label, key in (("Reporting", "report_time"), ("Departure", "depart_time"))
                    if CAMP[key])
    p = doc.add_paragraph(f"{CAMP['from']} to {CAMP['to']}{times}  |  Reported cadets as on "
                          f"{datetime.now():%d %b %Y %H:%M}")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    for school, group in groupby(rows, key=lambda r: r.cadet.school):
        group = list(group)
        doc.add_heading(school or "SCHOOL/COLLEGE NOT SET", level=2)
        t = doc.add_table(rows=1, cols=4)
        t.style = "Table Grid"
        for cell, text in zip(t.rows[0].cells, ("S.No", "Regt No", "Name", "Check-in time")):
            cell.text = text
            cell.paragraphs[0].runs[0].bold = True
        for i, r in enumerate(group, 1):
            cells = t.add_row().cells
            for cell, text in zip(cells, (str(i), r.cadet.regimental_no, r.cadet.name,
                                          fmt(r.att.check_in_time))):
                cell.text = text
        doc.add_paragraph(f"Total: {len(group)}").runs[0].bold = True

    doc.add_paragraph().add_run(f"GRAND TOTAL: {len(rows)}").bold = True
    doc.save(path)
    return path
