"""Stage 5b - put names on diarization tags (SPK_0 -> "Ryan Naraine").

Diarization only says "these turns are the same voice". The names come from the show's known
hosts, the episode title and notes (which name guests), and how people address each other in
the opening minutes. Unsure stays unnamed: a wrong name on a quote is worse than no name.
"""
from __future__ import annotations
import sys, json, re, html
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, llm

SYSTEM = """You identify the speakers in a podcast transcript.

Turns are labelled with voice tags (SPK_0, SPK_1, ...) from speaker diarization. For each tag, give the person's name if the evidence supports it: the show's regular hosts, guests named in the title or notes, people greeting or addressing each other by name, self-introductions. Advertisements and stray voices get null.

Use a name only when you are confident. If a tag cannot be tied to a person, return null for it. Use the full name when the notes or hosts list give it."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["speakers"],
          "properties": {"speakers": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["tag", "name"],
              "properties": {"tag": {"type": "string"}, "name": {"type": ["string", "null"]}}}}}}

def _strip(s: str) -> str:
    return re.sub(r"<[^>]+>", " ", html.unescape(s or ""))

def name_episode(con, guid) -> dict[str, str | None]:
    ep = con.execute("SELECT title, show_notes FROM episode WHERE guid=?", (guid,)).fetchone()
    turns = con.execute("SELECT speaker, text FROM turn WHERE guid=? ORDER BY idx", (guid,)).fetchall()
    tags = sorted({t["speaker"] for t in turns if t["speaker"]})
    if not tags: return {}
    opening = "\n".join(f"{t['speaker'] or 'UNK'}: {t['text']}" for t in turns[:120])
    samples = []
    for tag in tags:
        own = sorted((t["text"] for t in turns if t["speaker"] == tag), key=len, reverse=True)[:5]
        samples.append(f"{tag} ({sum(1 for t in turns if t['speaker'] == tag)} turns):\n  " +
                       "\n  ".join(own))
    user = (f"Show: {core.SHOW_NAME}\nRegular hosts: {', '.join(core.CFG['hosts'])}\n"
            f"Episode title: {ep['title']}\nEpisode notes: {_strip(ep['show_notes'])[:2000]}\n\n"
            f"Tags to identify: {', '.join(tags)}\n\n<opening>\n{opening}\n</opening>\n\n"
            "<longest_turns_per_tag>\n" + "\n\n".join(samples) + "\n</longest_turns_per_tag>")
    out, _, why = llm.call_json(SYSTEM, user, SCHEMA, effort="medium", max_tokens=8000)
    got = {s["tag"]: s["name"] for s in (out or {}).get("speakers", []) if s["tag"] in tags}
    con.execute("DELETE FROM speaker_name WHERE guid=?", (guid,))
    con.executemany("INSERT INTO speaker_name (guid, spk, name) VALUES (?,?,?)",
                    [(guid, t, got.get(t)) for t in tags])
    con.commit()
    print(f"  {core.short(guid)}  " + ", ".join(f"{t}={got.get(t) or '?'}" for t in tags) +
          ("" if out else f"  ({why})"))
    return got

def names(con, guid) -> dict[str, str]:
    return {r["spk"]: r["name"] for r in
            con.execute("SELECT spk, name FROM speaker_name WHERE guid=? AND name IS NOT NULL", (guid,))}

def run(guid=None):
    con = core.db()
    q = "SELECT guid FROM episode WHERE transcribed_at IS NOT NULL"
    args = []
    if guid: q += " AND guid LIKE ?"; args = [guid + "%"]
    for r in con.execute(q, args).fetchall():
        name_episode(con, r["guid"])
    con.close()

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    run(guid=a[0] if a else None)
