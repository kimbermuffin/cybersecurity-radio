"""Normalise whisper's turn granularity before anything downstream depends on it.

Whisper does not segment consistently across episodes. Measured on this feed: one episode
came back at a 5.7 s median turn with 2% of gaps over 1.2 s, another at 0.58 s with **0%** of
gaps over 1.2 s and only 9% of turns long enough to diarize. Every downstream signal --
inter-turn silence, speaker embedding, floor shift -- silently produces nothing on the second
shape. Merging micro-turns back into natural ones makes the rest of the pipeline independent
of which way whisper happened to cut a given file.
"""
from __future__ import annotations
import sys, re, statistics
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

MERGE_GAP_S   = 0.35   # below this, the turns are one continuous utterance
TARGET_MIN_S  = 2.0    # don't stop at a sentence end before this
MAX_TURN_S    = 12.0   # never build a turn longer than this
MICRO_MEDIAN_S = 2.0   # episodes below this median are micro-segmented
SENT_END = re.compile(r'[.!?]["\')\]]?\s*$')

def merge(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        if out:
            p = out[-1]
            gap = (r["start_ms"] - p["end_ms"]) / 1000.0
            dur = (p["end_ms"] - p["start_ms"]) / 1000.0
            done = SENT_END.search(p["text"].strip()) and dur >= TARGET_MIN_S
            if gap < MERGE_GAP_S and dur < MAX_TURN_S and not done:
                p["end_ms"] = r["end_ms"]
                p["text"] = (p["text"].rstrip() + " " + r["text"].lstrip()).strip()
                continue
        out.append(dict(r))
    return out

def is_micro(rows) -> bool:
    if len(rows) < 20: return False
    return statistics.median((r["end_ms"] - r["start_ms"]) / 1000.0 for r in rows) < MICRO_MEDIAN_S

def repair(con, guid, force=False, quiet=False) -> int:
    rows = [dict(r) for r in con.execute(
        "SELECT start_ms,end_ms,speaker,text FROM turn WHERE guid=? ORDER BY idx", (guid,))]
    if not rows: return 0
    if not force and not is_micro(rows):
        if not quiet: print(f"  {guid[:8]}  ok ({len(rows)} turns, not micro-segmented)")
        return 0
    merged = merge(rows)
    con.execute("DELETE FROM turn WHERE guid=?", (guid,))
    con.executemany("INSERT INTO turn (guid,idx,start_ms,end_ms,speaker,text) VALUES (?,?,?,?,?,?)",
                    [(guid, i, m["start_ms"], m["end_ms"], None, m["text"])
                     for i, m in enumerate(merged)])
    con.execute("UPDATE episode SET diarized_at=NULL WHERE guid=?", (guid,)) if False else None
    con.commit()
    med = statistics.median((m["end_ms"] - m["start_ms"]) / 1000.0 for m in merged)
    if not quiet:
        print(f"  {guid[:8]}  {len(rows)} -> {len(merged)} turns (median {med:.1f}s)")
    return len(merged)

def run(guid=None, force=False):
    con = core.db()
    q = "SELECT guid FROM episode WHERE transcribed_at IS NOT NULL"
    args = []
    if guid: q += " AND guid LIKE ?"; args = [guid + "%"]
    for r in con.execute(q + " ORDER BY pub_date DESC", args).fetchall():
        repair(con, r["guid"], force)
    con.close()

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    run(guid=a[0] if a else None, force="--force" in sys.argv)
