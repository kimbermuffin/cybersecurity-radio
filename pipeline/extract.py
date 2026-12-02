"""Stage 7 - recall-first problem extraction, one call per segment.

The prompt names no product, no subject area and no entity types, so the reader is not primed
to notice one kind of problem over another (measured: a primed prompt found 2 records where a
neutral one found 9 on the same segments).

Every segment writes a coverage row even when it yields nothing: silent misses become a
countable number instead of an invisible one. A segment the model declines is recorded the same
way, with the refusal in the note.
"""
from __future__ import annotations
import sys, json, os, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, llm
from speakers import names as speaker_names

MODEL = core.MODEL
SYSTEM = (Path(__file__).resolve().parent / "prompts" / "extract_system.md").read_text()

SCHEMA = {
  "type": "object", "additionalProperties": False,
  "required": ["examined", "records"],
  "properties": {
    "examined": {"type": "boolean", "description": "true once you have read the whole segment"},
    "note": {"type": "string", "description": "one line; required when records is empty"},
    "records": {"type": "array", "items": {
      "type": "object", "additionalProperties": False,
      "required": ["problem", "evidence", "stance", "confidence"],
      "properties": {
        "problem":    {"type": "string", "description": "one complete sentence, 12-25 words, in the speakers' own terms"},
        "framing":    {"type": "string", "description": "short hyphenated tag you coin yourself"},
        "evidence":   {"type": "string", "description": "verbatim"},
        "speaker":    {"type": ["string", "null"]},
        "t_offset_s": {"type": "integer", "description": "seconds from segment start"},
        "stance":     {"enum": ["asserted", "reported", "speculated", "joked"]},
        "confidence": {"type": "number"}}}}}}

def user_block(seg, who: dict[str, str] | None = None) -> str:
    parts = []
    if who:
        parts.append("<speakers>\n" + "\n".join(f"{k} = {v}" for k, v in sorted(who.items())) +
                     "\n</speakers>\n")
    if seg["context_text"]:
        parts.append("<prior_context>\n" + seg["context_text"] + "\n</prior_context>\n")
    parts.append(f"<segment episode_offset=\"{core.hms(seg['start_ms']//1000)}\" "
                 f"duration_s=\"{(seg['end_ms']-seg['start_ms'])//1000}\">\n{seg['text']}\n</segment>")
    return "\n".join(parts)

def extract_segment(seg, who=None):
    out, usage, why = llm.call_json(SYSTEM, user_block(seg, who), SCHEMA, effort="high")
    if out is None:
        out = {"examined": False, "note": f"model declined ({why})", "records": []}
    return out, usage

def persist(con, seg, out, usage=None, who=None):
    recs = out.get("records") or []
    who = who or {}
    con.execute("""INSERT OR REPLACE INTO coverage (segment_id,n_records,examined,note,model,extracted_at)
                   VALUES (?,?,?,?,?,?)""",
                (seg["segment_id"], len(recs), int(bool(out.get("examined", True))),
                 out.get("note"), MODEL, core.now()))
    con.execute("DELETE FROM record WHERE segment_id=?", (seg["segment_id"],))
    for r in recs:
        spk = r.get("speaker")
        spk = who.get(spk, spk)                     # a tag the model kept -> its known name
        con.execute("""INSERT INTO record
            (record_id,segment_id,guid,t_start,speaker,problem,framing,evidence,stance,confidence,review)
            VALUES (?,?,?,?,?,?,?,?,?,?,0)""",
            (uuid.uuid4().hex[:16], seg["segment_id"], seg["guid"],
             seg["start_ms"]//1000 + int(r.get("t_offset_s") or 0),
             spk, r["problem"], r.get("framing"), r["evidence"], r["stance"], r.get("confidence")))
    con.commit()

def dump(guid=None, limit=None, out=None):
    """Write pending segments as JSON so an agent (or a human) can extract them without the API.

    The model call in this file is one of three interchangeable ways to fill the `record` table.
    Nothing downstream cares which produced them, so the same schema and the same system prompt
    apply whether the extractor is the API, Claude Code sitting at the repo, or a person.
    """
    con = core.db()
    q = """SELECT s.* FROM segment s LEFT JOIN coverage c ON c.segment_id=s.segment_id
           WHERE c.segment_id IS NULL"""
    args = []
    if guid: q += " AND s.guid LIKE ?"; args=[guid+"%"]
    q += " ORDER BY s.guid, s.seq"
    if limit: q += f" LIMIT {int(limit)}"
    segs = con.execute(q, args).fetchall()
    payload = [{"segment_id": s["segment_id"], "seq": s["seq"],
                "at": core.hms(s["start_ms"]//1000),
                "duration_s": (s["end_ms"]-s["start_ms"])//1000,
                "prior_context": s["context_text"], "text": s["text"]} for s in segs]
    path = Path(out or (core.DATA / "extract_todo.json"))
    path.write_text(json.dumps(payload, indent=1))
    print(f"{len(payload)} segment(s) -> {path}")
    print(f"system prompt: src/prompts/extract_system.md ({len(SYSTEM):,} chars)")
    con.close()

def load(path=None):
    """Read back {segment_id: {examined, note, records:[...]}} and persist with the API path's rules."""
    con = core.db()
    data = json.loads(Path(path or (core.DATA / "extract_done.json")).read_text())
    if isinstance(data, list):
        data = {d["segment_id"]: d for d in data}
    n_rec = 0
    for sid, out in data.items():
        seg = con.execute("SELECT * FROM segment WHERE segment_id=?", (sid,)).fetchone()
        if not seg:
            print(f"  ! unknown segment_id {sid[:24]}…"); continue
        persist(con, seg, out)
        n_rec += len(out.get("records") or [])
    print(f"loaded {len(data)} coverage row(s), {n_rec} record(s)")
    con.close()

def run(guid=None, limit=None, dry=False):
    con = core.db()
    q = """SELECT s.* FROM segment s LEFT JOIN coverage c ON c.segment_id=s.segment_id
           WHERE c.segment_id IS NULL"""
    args = []
    if guid: q += " AND s.guid LIKE ?"; args=[guid+"%"]
    q += " ORDER BY s.guid, s.seq"
    if limit: q += f" LIMIT {int(limit)}"
    segs = con.execute(q, args).fetchall()
    print(f"{len(segs)} segment(s) pending extraction, model={MODEL}")
    if dry:
        if segs:
            s = segs[0]
            print(f"\n--- system prompt: {len(SYSTEM):,} chars (~{len(SYSTEM)//4:,} tok, cached) ---")
            print(f"--- user block for {s['segment_id'][:8]}… seq={s['seq']} ---")
            print(user_block(s)[:1400] + "\n…")
        con.close(); return
    tot_r = 0; who_cache = {}
    for i, s in enumerate(segs, 1):
        who = who_cache.setdefault(s["guid"], speaker_names(con, s["guid"]))
        out, usage = extract_segment(s, who)
        persist(con, s, out, usage, who)
        n = len(out.get("records") or [])
        tot_r += n
        print(f"  [{i}/{len(segs)}] {core.hms(s['start_ms']//1000)} seq={s['seq']:3d} "
              f"-> {n} record(s){'  ' + (out.get('note') or '') if not n else ''}"
              f"   cache_r={getattr(usage,'cache_read_input_tokens',0) if usage else 0}")
    for g in {s["guid"] for s in segs}:
        con.execute("UPDATE episode SET extracted_at=? WHERE guid=?", (core.now(), g))
    con.commit()
    print(f"\ntotal records: {tot_r} across {len(segs)} segments")
    con.close()

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if "--dump" in sys.argv:
        dump(guid=a[0] if a and not a[0].isdigit() else None,
             limit=int(a[0]) if a and a[0].isdigit() else None)
    elif "--load" in sys.argv:
        load(a[0] if a else None)
    else:
        run(guid=a[0] if a and not a[0].isdigit() else None,
            limit=int(a[0]) if a and a[0].isdigit() else None,
            dry="--dry" in sys.argv)
