"""attendance.xlsx: Summary, Attendance, Exceptions."""
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlmodel import select

from ..config import CAMP, OUTPUT_DIR
from .certificate import rank_of
from ..db import Cadet, Match, Photo, get_session
from .common import fmt, roster

HEADER = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F3864")


def _sheet(ws, headers, rows, widths=None):
    ws.append(headers)
    for c in ws[1]:
        c.font, c.fill = HEADER, HEADER_FILL
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(h, max(12, len(h) + 2))


def export(path=OUTPUT_DIR / "attendance.xlsx"):
    wb = Workbook()
    with get_session() as s:
        rows = roster(s)

        summary = defaultdict(lambda: [0, 0, 0, 0])
        for r in rows:
            v = summary[r.cadet.school]
            v[0] += 1
            v[1] += bool(r.att.check_in_time)
            v[2] += bool(r.att.check_out_time)
            v[3] += bool(r.att.check_in_time)       # certificates can be made from the day a cadet reports
        ws = wb.active
        ws.title = "Summary"
        totals = [sum(v[i] for v in summary.values()) for i in range(4)]
        _sheet(ws, ["School/College", "Enrolled", "Reported", "Departed", "Eligible for certificate"],
               [[k, *v] for k, v in sorted(summary.items())] + [["TOTAL", *totals]],
               {"School/College": 45})
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)

        att_rows = []
        for i, r in enumerate(rows, 1):
            c, a = r.cadet, r.att
            flag = " (file time)" if a.check_in_time_source == "file" else ""
            att_rows.append([i, c.regimental_no, rank_of(c), c.name, c.school, c.unit or CAMP["unit"], c.dob, c.gender, c.wing,
                             c.study_in, fmt(a.check_in_time) + flag, fmt(a.check_out_time),
                             a.days_present, a.status, a.serial_no, round(r.score, 3) if r.score else None,
                             c.source_pdf.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]])
        _sheet(wb.create_sheet("Attendance"),
               ["S.No", "Regt No", "Rank", "Name", "School/College", "Unit", "DOB", "Gender", "Wing", "Class",
                "Check-in", "Check-out", "Days", "Status", "Certificate serial", "Match score", "Source PDF"],
               att_rows, {"Name": 28, "School/College": 40, "Check-in": 22, "Check-out": 22, "Regt No": 20,
                          "Certificate serial": 20})

        exc = []
        for r in rows:
            if r.att.status != "completed":
                exc.append([r.att.status, r.cadet.regimental_no, r.cadet.name, r.cadet.school, "", ""])
        cadets = {c.id: c for c in s.exec(select(Cadet)).all()}
        for m, p in s.exec(select(Match, Photo).join(Photo)
                           .where(Match.status.in_(["unknown", "flagged", "review", "confirmed"]))).all():
            c = cadets.get(m.cadet_id)
            label = {"unknown": "unmatched face", "flagged": "not in master list", "review": "pending review",
                     "confirmed": "confirmed by hand"}[m.status]
            exc.append([label, c.regimental_no if c else "", c.name if c else "",
                        p.school, p.file_path, round(m.score, 3)])
        for p in s.exec(select(Photo).where(Photo.warning != "")).all():
            exc.append(["photo warning: " + p.warning, "", "", p.school, p.file_path, ""])
        _sheet(wb.create_sheet("Exceptions"),
               ["Issue", "Regt No", "Name", "School/College", "Photo file", "Score"], exc,
               {"Issue": 30, "Name": 28, "School/College": 40, "Photo file": 50})
    wb.save(path)
    return path
