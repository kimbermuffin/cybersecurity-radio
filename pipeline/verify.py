"""Integrity check: every record's `evidence` must appear verbatim in its segment.

This is the only claim a record makes that can be mechanically falsified. Breadth of capture
is a calibration choice; evidence that is not in the transcript is fabrication, and the two
should never have shared a warning.
"""
from __future__ import annotations
import sys, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

SPK_LABEL = re.compile(r"(?:^|\n)\s*(?:SPK_\d+|UNK)\s*:\s*")

def _norm(t: str) -> str:
    """Strip speaker labels before comparing.

    Diarization splits a single spoken sentence across turns whenever it mis-attributes a few
    words mid-phrase, and render_turns then injects a label there. The words are unchanged; the
    label is presentation. Comparing against the labelled text fails a quote that is genuinely
    verbatim in the speech -- which is what this check exists to confirm.
    """
    return re.sub(r"\s+", " ", SPK_LABEL.sub(" ", t or "")).strip().lower()

def check_record(evidence: str, seg_text: str) -> bool:
    """True if evidence is verbatim. An ellipsis may join fragments; each must appear, in order."""
    hay = _norm(seg_text)
    parts = [p for p in re.split(r"\s*(?:\.\.\.|…)\s*", evidence or "") if p.strip()]
    pos = 0
    for p in parts:
        i = hay.find(_norm(p), pos)
        if i < 0: return False
        pos = i + len(_norm(p))
    return bool(parts)

def run():
    con = core.db()
    rows = con.execute("""SELECT r.record_id, r.evidence, r.problem, s.text, s.seq
                          FROM record r JOIN segment s USING (segment_id) ORDER BY s.seq""").fetchall()
    bad = [r for r in rows if not check_record(r["evidence"], r["text"])]
    print(f"{len(rows) - len(bad)}/{len(rows)} records have verbatim evidence")
    for r in bad:
        print(f"\n  seq {r['seq']}  {r['record_id'][:8]}")
        print(f"    problem : {r['problem'][:88]}")
        print(f"    evidence: {r['evidence'][:110]}")
    if bad: print(f"\n{len(bad)} record(s) FAILED — evidence not found in segment text")
    con.close()
    return len(bad)

def drop_unverified(con, guid) -> int:
    """Unattended runs have no reviewer, so a quote that is not verbatim is removed, not kept."""
    rows = con.execute("""SELECT r.record_id, r.evidence, s.text FROM record r
                          JOIN segment s USING (segment_id) WHERE r.guid=?""", (guid,)).fetchall()
    bad = [r["record_id"] for r in rows if not check_record(r["evidence"], r["text"])]
    con.executemany("DELETE FROM record WHERE record_id=?", [(b,) for b in bad])
    for seg in con.execute("SELECT segment_id FROM segment WHERE guid=?", (guid,)).fetchall():
        con.execute("""UPDATE coverage SET n_records=(SELECT COUNT(*) FROM record WHERE segment_id=?)
                       WHERE segment_id=?""", (seg["segment_id"], seg["segment_id"]))
    con.commit()
    return len(bad)

if __name__ == "__main__":
    sys.exit(1 if run() else 0)
