"""Private local retrieval index. Only authorized video rows are ever scored."""
import heapq
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .encoder import DIM, SPACE, get_encoder
from .errors import IndexFailure, SpaceMismatch


def location():
    configured = os.environ.get("SHAWAF_NLP_DB")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path.home() / ".shawaf" / "retrieval-v1.sqlite3"


@contextmanager
def _db(write=False):
    path = location()
    if write:
        path.parent.mkdir(exist_ok=True, parents=True)
    elif not path.exists():
        yield None
        return
    con = sqlite3.connect(path if write else path.as_uri() + "?mode=ro",
                          uri=not write, timeout=30)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        if write:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript("""
                CREATE TABLE IF NOT EXISTS videos (
                    video_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, camera_id TEXT NOT NULL,
                    space TEXT NOT NULL, dim INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS moments (
                    video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
                    start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
                    end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
                    tentative INTEGER NOT NULL CHECK(tentative IN (0,1)),
                    tags TEXT NOT NULL, vector BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS by_video ON moments(video_id, start_ms);
            """)
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.commit()
    finally:
        con.close()


def replace(video, org, camera, rows):
    if not rows:
        raise IndexFailure("NO_DECODABLE_FRAMES")
    with _db(write=True) as con:
        owner = con.execute("SELECT org_id,camera_id FROM videos WHERE video_id=?",
                            (video,)).fetchone()
        if owner and owner != (org, camera):
            raise IndexFailure("VIDEO_SCOPE_CONFLICT")
        con.execute("DELETE FROM videos WHERE video_id=?", (video,))
        con.execute("INSERT INTO videos VALUES(?,?,?,?,?)", (video, org, camera, SPACE, DIM))
        con.executemany("INSERT INTO moments VALUES(?,?,?,?,?,?)", (
            (video, start, end, int(tentative), json.dumps(tags),
             np.asarray(vector, dtype="<f4").tobytes())
            for start, end, tentative, tags, vector in rows
        ))


def forget(video):
    if location().exists():
        with _db(write=True) as con:
            con.execute("DELETE FROM videos WHERE video_id=?", (video,))


def _authorized(con, ids):
    # Read-only database, transient ID table scoped to this connection only.
    con.execute("CREATE TEMP TABLE allowed (video_id TEXT PRIMARY KEY) WITHOUT ROWID")
    con.executemany("INSERT INTO allowed VALUES(?)", ((v,) for v in ids))
    scopes = set()
    for org, space, dim in con.execute(
            "SELECT DISTINCT v.org_id,v.space,v.dim FROM videos v JOIN allowed USING(video_id)"):
        if space != SPACE or dim != DIM:
            raise SpaceMismatch()
        scopes.add(org)
    # The Phase 1 caller supplies an allowlist for a single organization.
    return len(scopes) == 1


def _scores(con, query, include_tentative):
    cursor = con.execute("""
        SELECT m.video_id, m.start_ms, m.end_ms, m.vector
        FROM allowed a JOIN moments m ON a.video_id=m.video_id
        WHERE (? OR m.tentative=0)
        ORDER BY m.video_id, m.start_ms, m.end_ms
    """, (int(include_tentative),))
    # Multiple tracks may occupy one time interval. Keep only the strongest.
    last = None
    best = -1.
    while batch := cursor.fetchmany(256):
        if any(len(row[3]) != DIM*4 for row in batch):
            raise SpaceMismatch()
        vectors = np.frombuffer(b"".join(r[3] for r in batch), dtype="<f4").reshape(-1, DIM)
        if not np.allclose(np.linalg.norm(vectors, axis=1), 1., atol=0.001):
            raise SpaceMismatch()
        scores = np.clip(np.einsum("ij,j->i", vectors, query), -1., 1.)
        for row, score in zip(batch, scores):
            key = row[:3]
            if last != key:
                if last is not None:
                    yield (-best, *last)
                last, best = key, -1.
            best = max(best, float(score))
    if last is not None:
        yield (-best, *last)


def rank(text, allowed, limit, include_tentative):
    if not allowed:
        return []
    with _db() as con:
        if con is None or not _authorized(con, allowed):
            return []
        query = get_encoder().text([text])[0]
        if query.shape != (DIM,) or not np.isfinite(query).all():
            raise SpaceMismatch()
        matches = heapq.nsmallest(limit, _scores(con, query, include_tentative))
    return [dict(video_id=video, match_start_ms=start, match_end_ms=end, score=-negative)
            for negative, video, start, end in matches]
