"""Stage 6 - cut episodes into <=15 min segments at speech seams, not on the clock.

Boundary score per candidate (between turn i and i+1):
  silence   - inter-turn gap, the strongest cheap signal
  cue       - host transition phrasing at the start of turn i+1
  shift     - change in WHO HOLDS THE FLOOR across a 6-turn window (needs diarization)
  topic     - 1 - cosine(mean embed of N turns before, N turns after)   [off by default]
  (cut at the first seam clearing SEAM_THRESH; clock is a backstop, not a target)

Long stretches with no seam are divided evenly toward the next strong seam rather than
chopped at exactly the ceiling, so a 30-minute run gives two ~15s halves, not 15 + 15 + ragged.
"""
from __future__ import annotations
import sys, math, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

CUES = [
    r"let'?s (move on|pivot|talk about|get into|switch|jump)", r"moving on", r"next up",
    r"speaking of", r"shifting gears", r"last thing", r"one more thing", r"before we (go|wrap)",
    r"i want to talk about", r"let'?s do", r"which brings", r"on to", r"changing (gears|topics)",
]
CUE_RE = re.compile("|".join(CUES), re.I)
W_SILENCE, W_CUE, W_SHIFT, W_TOPIC = 1.0, 0.8, 1.0, 1.2
SHIFT_WIN = 6           # turns either side when measuring who holds the floor
USE_TOPIC = False       # embedding drift: measured to add nothing once W_SHIFT is in,
                        # and costs ~8 s/episode. Re-enable with --embed to re-test.

def load_turns(con, guid):
    return con.execute("SELECT idx,start_ms,end_ms,speaker,text FROM turn WHERE guid=? ORDER BY idx",
                       (guid,)).fetchall()

def silence_score(turns, i):
    if i + 1 >= len(turns): return 0.0
    gap = (turns[i+1]["start_ms"] - turns[i]["end_ms"]) / 1000.0
    return min(gap / 2.0, 1.0) if gap > 0 else 0.0          # saturates at 2 s

def cue_score(turns, i):
    if i + 1 >= len(turns): return 0.0
    return 1.0 if CUE_RE.search(turns[i+1]["text"][:90]) else 0.0

def topic_scores(turns, embedder=None, win=6):
    """1 - cosine similarity across a sliding window. Zeros when no embedder."""
    n = len(turns)
    if embedder is None: return [0.0] * n
    import numpy as np
    vecs = embedder([t["text"] for t in turns])
    vecs = vecs / (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9)
    out = [0.0] * n
    for i in range(n - 1):
        a = vecs[max(0, i - win + 1): i + 1].mean(axis=0)
        b = vecs[i + 1: i + 1 + win].mean(axis=0)
        a /= np.linalg.norm(a) + 1e-9; b /= np.linalg.norm(b) + 1e-9
        out[i] = float(1.0 - a @ b)
    return out

def floor_shift_scores(turns, win=SHIFT_WIN):
    """Has the floor changed hands? Compares the speaker MIX before and after each boundary.

    Raw speaker-change is useless here and actively harmful: in a three-host conversation the
    speaker changes almost every turn, so it fires everywhere. Measured on ep 113, adding raw
    change dropped marker recall 71% -> 57%; this windowed version raised it 71% -> 79%, and
    it is the strongest single discriminator available (0.87 mean at markers vs 0.28 elsewhere).
    Requires diarization: returns zeros when speakers are unlabelled.
    """
    n = len(turns); out = [0.0] * n
    spk = [t["speaker"] for t in turns]
    for i in range(n - 1):
        a = [s for s in spk[max(0, i - win + 1): i + 1] if s]
        b = [s for s in spk[i + 1: i + 1 + win] if s]
        if not a or not b: continue
        sa = {s: a.count(s)/len(a) for s in set(a)}
        sb = {s: b.count(s)/len(b) for s in set(b)}
        out[i] = 1.0 - sum(min(sa.get(k, 0), sb.get(k, 0)) for k in set(sa) | set(sb))
    return out

SENT_END = re.compile(r'[.!?]["\')\]]?\s*$')

def sentence_final(turns, i) -> bool:
    """Does turn i end a sentence? Whisper emits punctuation, so this is checkable.

    "Never cut mid-turn" is not sufficient: whisper segments on pauses, so a turn can end
    mid-clause. Measured case -- turn 1360 ended "...sounds like it is more risky" and 1361
    began "than not releasing it", and the boundary fell between them, splitting the single
    most load-bearing sentence in that stretch away from its own conclusion.
    """
    return bool(SENT_END.search((turns[i]["text"] or "").strip()))


def seam(turns, i, topic, shift):
    return (W_SILENCE*silence_score(turns, i) + W_CUE*cue_score(turns, i)
            + W_SHIFT*shift[i] + (W_TOPIC*topic[i] if topic else 0.0))

def snap_to_sentence(turns, j, span=4):
    """Move a boundary to the nearest sentence end. NOT USED -- kept as a documented dead end.

    Only 36% of whisper turns end in sentence punctuation on this source, and when one does not,
    the next is a median 4 turns (~25 s) away -- wider than the +/-30 s the marker eval allows.
    So aligning boundaries to sentences and placing them precisely on topic changes are in direct
    conflict here. Measured on ep 113: unconstrained 79% marker recall, veto mid-sentence seams
    57%, snap-to-sentence 64% (and it still left 7 mid-sentence cuts).

    The split this was meant to prevent is already handled: CARRY_S seconds of the previous
    segment ride along as read-only context, so a sentence finishing across a boundary is intact
    for the extractor reading the later segment. If sentence alignment is ever wanted, fix it
    upstream in the ASR (re-punctuate, or constrain whisper's segment length), not after the fact.
    """
    if sentence_final(turns, j): return j
    for d in range(1, span + 1):
        if j + d < len(turns) - 1 and sentence_final(turns, j + d): return j + d
        if j - d > 0 and sentence_final(turns, j - d): return j - d
    return j


def cut(turns, topic, shift, thresh=None):
    """Cut at the FIRST seam clearing `thresh`; fall back to the best in window at the ceiling.

    Cutting at the first qualifying seam rather than the best one in a window matters: a topic
    marker sits at the START of a topic, and the first strong seam after the floor is that
    onset. Taking the argmax instead drifts into the middle of the new topic. Measured:
    first-crossing 71% marker recall vs 14% for best-in-window with a 9-minute attractor,
    and it also beat a dynamic-programming formulation (64% at more segments).
    """
    thresh = core.SEAM_THRESH if thresh is None else thresh
    # NOTE: thresh/floor are tuned against 14 markers on ONE episode. Re-sweep across all 25
    # (347 markers) before treating them as settled -- see eval_boundaries.py.
    segs, i, n = [], 0, len(turns)
    while i < n:
        t0 = turns[i]["start_ms"]
        if (turns[-1]["end_ms"] - t0) / 1000.0 <= core.SEG_CEIL_S:
            segs.append((i, n - 1, 0.0, 0)); break
        best, j, placed = (-1.0, None), i, False
        while j < n - 1:
            dur = (turns[j]["end_ms"] - t0) / 1000.0
            if dur < core.SEG_MIN_S: j += 1; continue
            if dur > core.SEG_CEIL_S: break
            s = seam(turns, j, topic, shift)
            if s >= thresh:
                segs.append((i, j, s, 0)); i = j + 1; placed = True; break
            if s > best[0]: best = (s, j)
            j += 1
        if not placed:
            j = best[1] if best[1] is not None else min(j, n - 2)
            segs.append((i, j, max(best[0], 0.0), 1)); i = j + 1
    return segs

def balance_tail(turns, segs):
    """Even out the last two segments when the tail runs long.

    The tail is whatever is left when the remainder first fits under the ceiling, so it can
    land far longer than its neighbours. Same intent as dividing a long topic evenly rather
    than chopping at the ceiling and leaving a ragged remainder.
    """
    if len(segs) < 2: return segs
    (a1, b1, s1, f1) = segs[-2]
    (a2, b2, s2, f2) = segs[-1]
    tail_s = (turns[b2]["end_ms"] - turns[a2]["start_ms"]) / 1000.0
    prev_s = (turns[b1]["end_ms"] - turns[a1]["start_ms"]) / 1000.0
    # only worth doing when the tail is both long in absolute terms and lopsided
    if tail_s <= core.SEG_CEIL_S * 0.55 or tail_s <= prev_s * 1.8: return segs
    half = turns[a1]["start_ms"] + (turns[b2]["end_ms"] - turns[a1]["start_ms"]) // 2
    j = a1
    while j < b2 - 1 and turns[j]["end_ms"] < half: j += 1
    j = max(a1, min(j, b2 - 1))
    segs[-2] = (a1, j, s1, f1)
    segs[-1] = (j + 1, b2, s2, f2)
    return segs


def render_turns(turns) -> str:
    """Speaker-attributed text, consecutive same-speaker turns merged.

    Without this the extractor cannot tell a host stating a finding from a guest relaying one,
    and the distinct-speaker weighting the digest ranks on has nothing to weigh.
    """
    out, cur, buf = [], object(), []
    for t in turns:
        spk = t["speaker"] or "UNK"
        if spk != cur and buf:
            out.append(f"{cur}: " + " ".join(buf)); buf = []
        cur = spk; buf.append(t["text"].strip())
    if buf: out.append(f"{cur}: " + " ".join(buf))
    return "\n".join(out)


def build(con, guid, embedder=None, quiet=False, force=False):
    turns = load_turns(con, guid)
    if not turns: return 0
    topic = topic_scores(turns, embedder) if embedder else None
    shift = floor_shift_scores(turns)
    cuts = balance_tail(turns, cut(turns, topic, shift))
    # Idempotence guard. `record` and `coverage` reference `segment` ON DELETE CASCADE, so a
    # blind DELETE here silently destroys every extraction for this episode. Re-running the
    # segmenter with unchanged parameters must be free; changing the boundaries must be loud.
    new_ids = [core.segment_id(guid, turns[a]["start_ms"], turns[b]["end_ms"])
               for a, b, _, _ in cuts]
    old_ids = [r["segment_id"] for r in
               con.execute("SELECT segment_id FROM segment WHERE guid=? ORDER BY seq", (guid,))]
    if old_ids == new_ids:
        if not quiet: print(f"  {guid.split('-')[0]}  unchanged ({len(new_ids)} segments) — records kept")
        return len(cuts)
    n_rec = con.execute("""SELECT COUNT(*) c FROM record WHERE segment_id IN
                           (SELECT segment_id FROM segment WHERE guid=?)""", (guid,)).fetchone()["c"]
    if n_rec and not force:
        print(f"  {guid.split('-')[0]}  REFUSED: boundaries changed ({len(old_ids)} -> {len(new_ids)} "
              f"segments) and {n_rec} extracted record(s) would be destroyed.")
        print(f"     Re-run with --force to discard them, after dumping anything you want to keep.")
        return 0
    con.execute("DELETE FROM segment WHERE guid=?", (guid,))
    for seq, (a, b, score, forced) in enumerate(cuts):
        s_ms, e_ms = turns[a]["start_ms"], turns[b]["end_ms"]
        body = render_turns(turns[a:b+1])
        ctx = render_turns([t for t in turns[:a] if t["end_ms"] >= s_ms - core.CARRY_S * 1000])
        con.execute("""INSERT INTO segment
            (segment_id,guid,seq,start_ms,end_ms,n_turns,text,context_text,boundary_score,forced_cut)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (core.segment_id(guid, s_ms, e_ms), guid, seq, s_ms, e_ms, b - a + 1,
             body, ctx or None, score, forced))
    con.execute("UPDATE episode SET segmented_at=? WHERE guid=?", (core.now(), guid))
    con.commit()
    if not quiet:
        durs = [(turns[b]["end_ms"] - turns[a]["start_ms"]) / 60000 for a, b, _, _ in cuts]
        print(f"  {guid.split('-')[0]}  {len(turns):5d} turns -> {len(cuts):3d} segments  "
              f"(min {min(durs):.1f} / med {sorted(durs)[len(durs)//2]:.1f} / max {max(durs):.1f} min, "
              f"{sum(f for _,_,_,f in cuts)} forced)")
    return len(cuts)

def run(guid=None, use_embed=True, force=False):
    con = core.db()
    q = "SELECT guid FROM episode WHERE transcribed_at IS NOT NULL"
    args = []
    if guid: q += " AND guid LIKE ?"; args=[guid+"%"]
    rows = con.execute(q + " ORDER BY pub_date DESC", args).fetchall()
    emb = None
    if use_embed and USE_TOPIC:
        try:
            from embed import get_embedder
            emb = get_embedder()
        except Exception as e:
            print(f"  (no embedder: {e}; falling back to silence+cue scoring)")
    for r in rows: build(con, r["guid"], emb, force=force)
    con.close()

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    run(guid=a[0] if a else None, use_embed="--embed" in sys.argv,
        force="--force" in sys.argv)
