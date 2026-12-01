#!/usr/bin/env python3
"""Check every station for new episodes, process them, rebuild the site.

    python run.py                 # all stations, then build _site/
    python run.py --dry           # only report what is new; no downloads, no API calls
    python run.py --site-only     # just rebuild _site/ from the databases

Per station: ingest the feed -> pick episodes newer than the station's `since` that have no
problems yet (at most MAX_NEW per run) -> download -> transcribe (Groq) -> diarize -> name
speakers -> segment -> extract (Claude) -> drop unverifiable quotes -> re-cluster themes.
A station that fails is reported and skipped; the others still run and the site still builds.
Exit status is non-zero if any station failed, so the scheduled job shows red.
"""
from __future__ import annotations
import os, sys, subprocess, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_NEW = int(os.environ.get("CSR_MAX_NEW", "2"))   # bounds one run's cost and time

STATION_SCRIPT = r'''
import sys, shutil
sys.path.insert(0, "pipeline")
import core, ingest, fetch, transcribe, diarize, turns, speakers, segment, extract, verify, cluster
dry = "--dry" in sys.argv
core.init_db()
eps = ingest.parse(ingest.fetch_feed())
ingest.upsert(eps[:core.WINDOW])
con = core.db()
todo = con.execute("""SELECT guid, title, pub_date FROM episode
                      WHERE pub_date > ? AND guid NOT IN (SELECT DISTINCT guid FROM record)
                      ORDER BY pub_date ASC""", (core.CFG["since"],)).fetchall()
con.close()
print(f"{len(todo)} new episode(s)" + (f", processing {min(len(todo), MAX_NEW)}" if todo else ""))
for t in todo: print(f"  {t['pub_date'][:10]}  {t['title']}")
if dry or not todo: sys.exit(0)
for t in todo[:MAX_NEW]:
    g = t["guid"]
    print(f"\n== {t['title']}")
    fetch.run(guid=g)
    transcribe.run(guid=g)
    turns.run(guid=g)
    diarize.run(guid=g)
    speakers.run(guid=g)
    segment.run(guid=g, use_embed=False)
    extract.run(guid=g)
    con = core.db(); n = verify.drop_unverified(con, g); con.close()
    print(f"  dropped {n} record(s) whose quote was not verbatim")
    shutil.rmtree(core.WORK, ignore_errors=True)        # audio is big; the DB keeps the text
cluster.run()
'''.replace("MAX_NEW", str(MAX_NEW))

def station(key: str, dry: bool) -> bool:
    print(f"\n\033[1m=== {key} ===\033[0m", flush=True)
    env = {**os.environ, "CSR_SHOW": key}
    r = subprocess.run([sys.executable, "-c", STATION_SCRIPT] + (["--dry"] if dry else []),
                       cwd=ROOT, env=env)
    return r.returncode == 0

def main():
    sys.path.insert(0, str(ROOT / "pipeline"))
    import core
    dry, site_only = "--dry" in sys.argv, "--site-only" in sys.argv
    failed = []
    if not site_only:
        for key in core.SHOWS:
            if not station(key, dry): failed.append(key)
    if not dry:
        r = subprocess.run([sys.executable, "pipeline/site.py"], cwd=ROOT)
        if r.returncode: failed.append("site")
    if failed:
        print(f"\nFAILED: {', '.join(failed)}"); sys.exit(1)

if __name__ == "__main__":
    main()
