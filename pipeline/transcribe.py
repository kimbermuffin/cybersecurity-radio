"""Stage 4 - ASR via a hosted Whisper API -> turn rows with ms timestamps.

Resumable: skips episodes already transcribed. Provider is CSR_ASR: "openai" (default,
whisper-1, needs OPENAI_API_KEY) or "groq" (whisper-large-v3-turbo, needs GROQ_API_KEY).
Both take the same request and return the same verbose_json segments.
Audio goes up in CHUNK_S blocks as small mono MP3s: it keeps each upload far under the
file-size cap, and a fresh decoder context per block bounds any decode collapse to one block.
"""
from __future__ import annotations
import sys, json, subprocess, os, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core
from normalize_terms import normalize

PROVIDERS = {
    "openai": ("https://api.openai.com/v1/audio/transcriptions", "whisper-1", "OPENAI_API_KEY"),
    "groq":   ("https://api.groq.com/openai/v1/audio/transcriptions", "whisper-large-v3-turbo", "GROQ_API_KEY"),
}
ASR = os.environ.get("CSR_ASR", "openai")
API, ASR_MODEL, KEY_VAR = PROVIDERS[ASR]
CHUNK_S  = 600     # transcribe in blocks so a decode collapse cannot propagate
OVERLAP_S = 6      # discard segments starting inside this, they repeat the previous block
# Short on purpose: Whisper's prompt is a spelling hint, not an instruction. Measured on the
# original whisper.cpp setup: lifts "MikroTik" from 0/5 to 5/5.
PROMPT = ("Security podcast. MikroTik RouterOS, CVE-2026-1234, zero-day, RCE, Fortinet FortiOS, "
          "Ivanti, Citrix, PAN-OS, SonicWall, IOC, C2, exploit, patch gap.")

_short = core.short

def punctuation_density(text: str) -> float:
    import re
    return 1000.0 * len(re.findall(r"[.!?,]", text)) / max(len(text), 1)

def _post(piece: Path) -> dict:
    """One block to the ASR API. Honours 429 retry-after; retries transient 5xx.

    Groq's free tier caps audio per hour (about 2 hours of audio per hour), so a long episode
    can wait out the limit partway through. Up to ~2 hours of waiting is allowed.
    """
    import requests
    key = os.environ.get(KEY_VAR)
    if not key: raise RuntimeError(f"{KEY_VAR} is not set")
    for attempt in range(40):
        with open(piece, "rb") as f:
            r = requests.post(API, headers={"Authorization": f"Bearer {key}"}, timeout=300,
                              files={"file": (piece.name, f, "audio/mpeg")},
                              data={"model": ASR_MODEL, "response_format": "verbose_json",
                                    "language": "en", "temperature": "0", "prompt": PROMPT})
        if r.status_code == 200: return r.json()
        if r.status_code == 429 or r.status_code >= 500:
            wait = float(r.headers.get("retry-after") or 0) or min(30 * (attempt + 1), 300)
            print(f"    {ASR} {r.status_code}, waiting {wait:.0f}s"); time.sleep(wait); continue
        raise RuntimeError(f"{ASR} {r.status_code}: {r.text[:300]}")
    raise RuntimeError(f"{ASR}: gave up after repeated rate limits")

def looped(sg: dict) -> bool:
    """True for a Whisper segment that is a decode loop, not speech.

    Over music or silence whisper-1 can repeat one token (seen: thousands of "C2", a word
    from PROMPT, in two Detection Dispatch episodes). Such text compresses far better than
    speech does; 2.4 is Whisper's own threshold for treating a decode as failed.
    """
    words = (sg.get("text") or "").split()
    if len(words) >= 6 and len({w.strip(".,!?").lower() for w in words}) <= max(2, len(words) // 5):
        return True
    return float(sg.get("compression_ratio") or 0) > 2.4

def _run_chunked(src: str, stem: Path, dur_s: int) -> list[dict]:
    import tempfile
    out = []
    with tempfile.TemporaryDirectory() as td:
        for start in range(0, dur_s, CHUNK_S):
            piece = Path(td) / f"c{start}.mp3"
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", str(start),
                            "-t", str(CHUNK_S + OVERLAP_S), "-i", src, "-ac", "1", "-ar", "16000",
                            "-b:a", "48k", str(piece)], check=True)
            doc = _post(piece)
            loops = [sg for sg in doc.get("segments") or [] if looped(sg)]
            if loops: print(f"    dropped {len(loops)} looping segment(s) at {start//60} min")
            for sg in doc.get("segments") or []:
                if looped(sg): continue
                a = int(float(sg.get("start", 0)) * 1000)
                if a >= CHUNK_S * 1000: continue          # in the overlap tail
                txt = (sg.get("text") or "").strip()
                if txt: out.append({"start_ms": a + start * 1000,
                                    "end_ms": int(float(sg.get("end", 0)) * 1000) + start * 1000,
                                    "text": txt})
    out.sort(key=lambda r: r["start_ms"])
    stem.parent.mkdir(parents=True, exist_ok=True)
    Path(str(stem) + ".json").write_text(json.dumps({"transcription": out}, indent=1))
    return out

def transcribe_episode(con, ep, force=False) -> int:
    guid = ep["guid"]
    done = con.execute("SELECT COUNT(*) c FROM turn WHERE guid=?", (guid,)).fetchone()["c"]
    if done and not force:
        print(f"  {_short(guid)}  skip ({done} turns already)"); return 0
    stem = core.WORK / "transcripts" / _short(guid)
    stem.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    dur = int(ep["duration_s"] or 0)
    if not dur:   # Substack feeds carry no itunes:duration; a 0 here silently yields 0 chunks
        dur = int(float(subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration", "-of", "csv=p=0",
             ep["wav_path"]]).decode().strip()))
        con.execute("UPDATE episode SET duration_s=? WHERE guid=?", (dur, guid)); con.commit()
    segs = _run_chunked(ep["wav_path"], stem, dur)
    rows, fixes, idx = [], {}, 0
    for s in segs:
        txt, h = normalize(s["text"])
        for k, v in h.items(): fixes[k] = fixes.get(k, 0) + v
        rows.append((guid, idx, s["start_ms"], s["end_ms"], None, txt))
        idx += 1
    con.execute("DELETE FROM turn WHERE guid=?", (guid,))
    con.executemany("INSERT INTO turn (guid,idx,start_ms,end_ms,speaker,text) VALUES (?,?,?,?,?,?)", rows)
    con.execute("UPDATE episode SET transcribed_at=?, transcript_path=? WHERE guid=?",
                (core.now(), str(stem) + ".json", guid))
    con.commit()
    el = time.time() - t0
    rt = (ep["duration_s"] or 0) / el if el else 0
    words = sum(len(r[5].split()) for r in rows)
    print(f"  {_short(guid)}  {len(rows):5d} turns  {words:6d} words  "
          f"{el/60:5.1f} min ({rt:4.1f}x)  fixes: {fixes or 'none'}  {ep['title'][:34]}")
    return len(rows)

def run(limit=None, guid=None, force=False):
    con = core.db()
    q = "SELECT * FROM episode WHERE wav_path IS NOT NULL"
    args = []
    if guid: q += " AND guid LIKE ?"; args = [guid + "%"]
    q += " ORDER BY pub_date DESC"
    if limit: q += f" LIMIT {int(limit)}"
    eps = con.execute(q, args).fetchall()
    print(f"transcribing {len(eps)} episode(s)")
    for ep in eps:
        transcribe_episode(con, ep, force)
    con.close()

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if x != "--force"]
    run(limit=int(a[0]) if a and a[0].isdigit() else None,
        guid=a[0] if a and not a[0].isdigit() else None,
        force="--force" in sys.argv)
