"""Cosine search over cadet embeddings, school roster first, then everyone."""
from dataclasses import dataclass, field

import numpy as np
from sqlmodel import Session, select

from .config import AUTO_ACCEPT, AUTO_MARGIN, REVIEW_FLOOR
from .db import Cadet, from_blob


@dataclass
class Gallery:
    ids: np.ndarray
    schools: np.ndarray
    vecs: np.ndarray      # N x 512, rows L2-normalised

    @classmethod
    def load(cls, s: Session, batch_type: str) -> "Gallery":
        """Departure matches against the arrival phone photo where we have one."""
        ids, schools, vecs = [], [], []
        for c in s.exec(select(Cadet)).all():
            blob = c.arrival_embedding if batch_type == "departure" and c.arrival_embedding else c.face_embedding
            if blob:
                ids.append(c.id)
                schools.append(c.school)
                vecs.append(from_blob(blob))
        vecs = np.vstack(vecs) if vecs else np.zeros((0, 512), np.float32)
        return cls(np.array(ids), np.array(schools), vecs)


@dataclass
class Result:
    status: str                 # auto / review / unknown
    cadet_id: int | None
    score: float
    second_score: float
    other_school: bool
    candidates: list = field(default_factory=list)


def _top(g: Gallery, emb: np.ndarray, mask: np.ndarray, k: int = 3):
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return []
    scores = g.vecs[idx] @ emb
    order = np.argsort(-scores)[:k]
    return [(int(g.ids[idx[o]]), float(scores[o])) for o in order]


def match(g: Gallery, emb: np.ndarray, school: str = "", exclude: set[int] = frozenset()) -> Result:
    allowed = ~np.isin(g.ids, list(exclude)) if exclude else np.ones(len(g.ids), bool)
    other_school = False
    top = _top(g, emb, allowed & (g.schools == school)) if school else []
    if not top or top[0][1] < REVIEW_FLOOR:
        everyone = _top(g, emb, allowed)
        if everyone and (not top or everyone[0][1] > top[0][1]):
            other_school = bool(school) and g.schools[g.ids == everyone[0][0]][0] != school
            top = everyone
    if not top or top[0][1] < REVIEW_FLOOR:
        return Result("unknown", None, top[0][1] if top else 0.0, 0.0, False,
                      [{"cadet_id": c, "score": round(sc, 3)} for c, sc in top])

    best, second = top[0][1], top[1][1] if len(top) > 1 else 0.0
    status = "auto" if best >= AUTO_ACCEPT and best - second >= AUTO_MARGIN and not other_school else "review"
    return Result(status, top[0][0], best, second, other_school,
                  [{"cadet_id": c, "score": round(sc, 3)} for c, sc in top])
