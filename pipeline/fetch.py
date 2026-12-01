"""Stage 2/3 — download episode audio (resumable) and normalize to 16 kHz mono WAV."""
from __future__ import annotations
import sys, subprocess, urllib.request, urllib.error, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

UA = core.UA

_short = core.short

def download(ep, force=False) -> Path:
    dest = core.WORK / "audio" / f"{_short(ep['guid'])}.mp3"
    dest.parent.mkdir(parents=True, exist_ok=True)
    want = ep["enclosure_bytes"] or 0
    if dest.exists() and not force and (not want or dest.stat().st_size >= want):
        return dest
    have = dest.stat().st_size if dest.exists() else 0
    req = urllib.request.Request(ep["enclosure_url"], headers={**UA, **({"Range": f"bytes={have}-"} if have else {})})
    try:
        with urllib.request.urlopen(req, timeout=120) as r, open(dest, "ab" if have else "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
    except urllib.error.HTTPError as e:
        # Feeds overstate enclosure length (seen: ~0.5 MB on Fireside). A resume past the real
        # end returns 416, which means the file is already complete.
        if e.code == 416 and have: return dest
        raise
    return dest

def normalize(mp3: Path, guid: str, force=False) -> Path:
    wav = core.WORK / "wav" / f"{_short(guid)}.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    if wav.exists() and not force and wav.stat().st_size > 1024:
        return wav
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(mp3),
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
        check=True)
    return wav

def run(limit=None, guid=None):
    con = core.db()
    q = "SELECT * FROM episode"
    args = []
    if guid:
        q += " WHERE guid LIKE ?"; args = [guid + "%"]
    q += " ORDER BY pub_date DESC"
    if limit: q += f" LIMIT {int(limit)}"
    eps = con.execute(q, args).fetchall()
    for ep in eps:
        mp3 = download(ep)
        wav = normalize(mp3, ep["guid"])
        con.execute("""UPDATE episode SET audio_path=?, wav_path=?, fetched_at=COALESCE(fetched_at,?),
                       normalized_at=? WHERE guid=?""",
                    (str(mp3), str(wav), core.now(), core.now(), ep["guid"]))
        con.commit()
        print(f"  {_short(ep['guid'])}  {mp3.stat().st_size/1e6:6.1f} MB mp3 -> "
              f"{wav.stat().st_size/1e6:6.1f} MB wav  {core.hms(ep['duration_s'])}  {ep['title'][:44]}")
    con.close()

if __name__ == "__main__":
    a = sys.argv[1:]
    run(limit=int(a[0]) if a and a[0].isdigit() else None,
        guid=a[0] if a and not a[0].isdigit() else None)
