"""Stage 1 — poll the feed, keep the newest WINDOW episodes, store show-note markers.

Idempotent on <guid>. Episodes that fall out of the window are NOT deleted:
the extraction window rolls, the record corpus grows.
"""
from __future__ import annotations
import sys, urllib.request, xml.etree.ElementTree as ET, html
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

NS = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
UA = core.UA

def fetch_feed(url: str = core.FEED_URL) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()

def parse(xml_bytes: bytes) -> list[dict]:
    items = ET.fromstring(xml_bytes).find("channel").findall("item")
    out = []
    for it in items:
        enc = it.find("enclosure")
        if enc is None or not enc.get("url"): continue
        notes = "\n".join(filter(None, [
            it.findtext("itunes:subtitle", namespaces=NS),
            it.findtext("description"),
        ]))
        out.append({
            "guid": (it.findtext("guid") or "").strip(),
            "title": html.unescape((it.findtext("title") or "").strip()),
            "link": it.findtext("link"),
            "pub_date": core.to_iso(it.findtext("pubDate")),
            "duration_s": core.parse_duration(it.findtext("itunes:duration", namespaces=NS)),
            "enclosure_url": enc.get("url"),
            "enclosure_bytes": int(enc.get("length") or 0) or None,
            "show_notes": html.unescape(notes),
        })
    out.sort(key=lambda e: e["pub_date"] or "", reverse=True)
    return out

def upsert(eps: list[dict]) -> tuple[int, int, int]:
    con = core.db(); new = seen = marks = 0
    for e in eps:
        row = con.execute("SELECT guid FROM episode WHERE guid=?", (e["guid"],)).fetchone()
        if row: seen += 1
        else:   new += 1
        con.execute("""
            INSERT INTO episode (guid,title,link,pub_date,duration_s,enclosure_url,enclosure_bytes,show_notes)
            VALUES (:guid,:title,:link,:pub_date,:duration_s,:enclosure_url,:enclosure_bytes,:show_notes)
            ON CONFLICT(guid) DO UPDATE SET
              title=excluded.title, duration_s=COALESCE(excluded.duration_s, episode.duration_s),
              enclosure_url=excluded.enclosure_url, enclosure_bytes=excluded.enclosure_bytes,
              show_notes=excluded.show_notes
        """, e)
        for t_s, label in core.parse_markers(e["show_notes"]):
            if e["duration_s"] and t_s > e["duration_s"]: continue   # stray match, not a marker
            con.execute("INSERT OR REPLACE INTO marker (guid,t_s,label) VALUES (?,?,?)",
                        (e["guid"], t_s, label))
            marks += 1
    con.commit(); con.close()
    return new, seen, marks

def main() -> None:
    core.init_db()
    eps = parse(fetch_feed())
    window = eps[:core.WINDOW]
    new, seen, marks = upsert(window)
    total_s = sum(e["duration_s"] or 0 for e in window)
    print(f"feed: {len(eps)} items | window: {len(window)} | new: {new}  already known: {seen}")
    print(f"window audio: {total_s/3600:.1f} h  ({core.hms(total_s)})")
    print(f"markers stored: {marks}")
    print(f"oldest in window: {window[-1]['pub_date'][:10]}   newest: {window[0]['pub_date'][:10]}")

if __name__ == "__main__":
    main()
