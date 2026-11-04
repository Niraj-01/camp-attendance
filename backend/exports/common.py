from dataclasses import dataclass

from sqlmodel import Session, select

from ..db import Attendance, Cadet, Match


@dataclass
class Row:
    cadet: Cadet
    att: Attendance
    score: float | None


def roster(s: Session) -> list[Row]:
    """Every cadet with attendance (empty if not reported), sorted school-wise then by name."""
    atts = {a.cadet_id: a for a in s.exec(select(Attendance)).all()}
    scores: dict[int, float] = {}
    for m in s.exec(select(Match).where(Match.status.in_(["auto", "accepted", "confirmed"]))).all():
        scores[m.cadet_id] = max(scores.get(m.cadet_id, 0), m.score)
    cadets = s.exec(select(Cadet).order_by(Cadet.school, Cadet.name)).all()
    return [Row(c, atts.get(c.id) or Attendance(cadet_id=c.id), scores.get(c.id)) for c in cadets]


def fmt(t) -> str:
    return t.strftime("%d %b %Y %H:%M") if t else ""
