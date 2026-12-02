"""Shared paths, DB handle, and small helpers."""
from __future__ import annotations
import sqlite3, re, html, os, hashlib
from pathlib import Path
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ROOT = Path(__file__).resolve().parent.parent

# One entry per station. Each keeps its own DB under data/<key>/ so one show's themes never
# cluster with another's. CSR_SHOW selects the station for a stage run on its own.
#   since: only episodes published AFTER this are processed automatically. It is the newest
#          episode already in the corpus when automation started, so the first unattended run
#          does not quietly backfill (and pay for) a show's older catalog.
SHOWS = {
    "tbp": {
        "name": "Three Buddy Problem",
        "feed": "https://feeds.fireside.fm/securityconversations/rss",
        "hosts": ["Juan Andres Guerrero-Saade", "Costin Raiu", "Ryan Naraine"],
        "since": "2026-11-21T23:59:59+00:00",
    },
    "lowdown": {
        "name": "The Low Down",
        "feed": "https://www.lowdownpod.com/feed",
        "hosts": ["Matt Johansen", "Ed"],
        "since": "2026-11-20T23:59:59+00:00",
    },
    "threatcon1": {
        "name": "THREATCON1",
        "feed": "https://feeds.captivate.fm/threatcon1/",
        "hosts": ["Patrick Garrity", "Kimber Duke", "Tom Bain", "Jay", "Caitlin"],
        "since": "2026-11-24T23:59:59+00:00",
        "tag_hosts": True,     # interview show: mark host records so guests can be read apart
    },
    "oss": {
        "name": "Open Source Security",
        "feed": "https://rss.libsyn.com/shows/102309/destinations/542864.xml",
        "hosts": ["Josh Bressers", "Kurt Seifried"],
        "since": "2026-09-06T00:00:00+00:00",     # added 2026-12-01 with its 10 newest episodes
        "tag_hosts": True,
    },
    "dd": {
        "name": "Detection Dispatch",
        "feed": "https://rss.buzzsprout.com/2607537.rss",
        "hosts": ["Alex Hurtado"],
        "since": "2026-08-12T00:00:00+00:00",     # added 2026-12-02 with its 10 newest episodes
        "tag_hosts": True,
    },
}
SHOW = os.environ.get("CSR_SHOW") or "tbp"
CFG = SHOWS[SHOW]
DATA = ROOT / "data" / SHOW
WORK = ROOT / "work" / SHOW          # audio + transcripts; never committed
DB_PATH = DATA / "listener.db"
FEED_URL = CFG["feed"]
SHOW_NAME = CFG["name"]
# Records spoken by these names are tagged role=host in the digest.
HOSTS = set(CFG["hosts"]) if CFG.get("tag_hosts") else set()
UA = {"User-Agent": "cybersecurity-radio/1.0 (+https://cybersecurityradio.ber.kim)"}
MODEL = os.environ.get("CSR_MODEL", "claude-opus-5-5")
WINDOW = 25                 # rolling extraction window, episodes
SEG_CEIL_S = 900            # hard ceiling, 15 min
SEG_MIN_S = 90              # floor: below this we risk splitting a single exchange
SEAM_THRESH = 0.65          # cut at the first seam clearing this
CARRY_S = 60                # read-only context carried from the previous segment
# SEG_MIN_S/SEAM_THRESH are MEASURED, not chosen: swept against the show's own 347 topic
# markers on ep 113. A 6-min floor made 5 of 14 markers structurally unreachable and scored
# 14% recall; these settings score 71%. See eval_boundaries.py.

def db() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def init_db() -> None:
    con = db()
    con.executescript((ROOT / "sql" / "schema.sql").read_text())
    con.commit(); con.close()

def hms(sec) -> str:
    sec = int(sec or 0)
    return f"{sec//3600}:{sec%3600//60:02d}:{sec%60:02d}"

def parse_duration(s: str | None) -> int | None:
    if not s: return None
    parts = [int(x) for x in s.strip().split(":")]
    while len(parts) < 3: parts.insert(0, 0)
    return parts[0]*3600 + parts[1]*60 + parts[2]

def to_iso(rfc2822: str | None) -> str | None:
    if not rfc2822: return None
    try: return parsedate_to_datetime(rfc2822).astimezone(timezone.utc).isoformat()
    except Exception: return None

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

MARKER_RE = re.compile(r'^[ \t]*((?:(\d{1,2}):)?(\d{1,2}):(\d{2}))[ \t]+(\S.*?)[ \t]*$', re.M)

def parse_markers(blob: str) -> list[tuple[int, str]]:
    """Topic timestamps out of show notes. Returns sorted [(seconds, label)]."""
    out: dict[int, str] = {}
    for m in MARKER_RE.finditer(html.unescape(blob or "")):
        h, mm, ss = int(m.group(2) or 0), int(m.group(3)), int(m.group(4))
        if mm > 59 or ss > 59: continue
        out.setdefault(h*3600 + mm*60 + ss, m.group(5).strip())
    return sorted(out.items())

def short(guid: str) -> str:
    """Filesystem-safe episode stem. Fireside GUIDs are UUIDs (first block); Substack's are URLs."""
    if "/" in guid or ":" in guid:
        return hashlib.sha1(guid.encode()).hexdigest()[:8]
    return guid.split("-")[0]

def segment_id(guid: str, start_ms: int, end_ms: int) -> str:
    return f"{guid}#{start_ms}-{end_ms}"
