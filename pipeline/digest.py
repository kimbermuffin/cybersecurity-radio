"""Stage 9 - one station's digest page: every problem, grouped by theme, filterable.

The page is `digest_template.html` with one JSON blob spliced in, so the design lives in the
template and this file only decides what goes in the blob. Works on any station's DB, so the
site builder can render all of them in one process.
"""
from __future__ import annotations
import json, sqlite3
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent / "digest_template.html"

def latest_week(con) -> str | None:
    return con.execute("SELECT MAX(week) w FROM theme_history").fetchone()["w"]

def build(con: sqlite3.Connection, show_name: str, hosts: set[str]) -> dict:
    week = latest_week(con)
    eps = [dict(r) for r in con.execute("""
        SELECT e.guid, e.title, e.link, e.pub_date, e.duration_s,
               (SELECT COUNT(*) FROM record r WHERE r.guid=e.guid) n
        FROM episode e WHERE e.guid IN (SELECT DISTINCT guid FROM record)
        ORDER BY e.pub_date DESC""")]
    recs = [dict(r) for r in con.execute("""
        SELECT r.record_id, r.guid, r.problem, r.evidence, r.speaker, r.stance, r.t_start
        FROM record r JOIN episode e USING (guid)
        ORDER BY e.pub_date DESC, r.t_start""")]
    # Theme membership comes from the latest clustering run, so a record extracted after it
    # shows under "Other problems" until the next run picks it up.
    member = {r["record_id"]: r["theme_id"] for r in con.execute(
        "SELECT record_id, theme_id FROM theme_member WHERE week=?", (week,))} if week else {}
    for r in recs:
        r["theme_id"] = member.get(r["record_id"])
        r["role"] = ("host" if r["speaker"] in hosts else "guest") if hosts else None
    themes = {}
    if week:
        for h in con.execute("""SELECT theme_id, label, event, n_records, n_speakers
                                FROM theme_history WHERE week=? AND event!='dormant'""", (week,)):
            d = dict(h)
            d["n_eps"] = len({r["guid"] for r in recs if r["theme_id"] == h["theme_id"]})
            themes[h["theme_id"]] = d
    nseg = con.execute("SELECT COUNT(*) n FROM coverage").fetchone()["n"]
    empty = con.execute("SELECT COUNT(*) n FROM coverage WHERE n_records=0").fetchone()["n"]
    stats = {"records": len(recs), "segments": nseg, "empty": empty,
             "host": sum(1 for r in recs if r["role"] == "host")}
    return {"show": show_name, "week": week, "eps": eps, "themes": themes,
            "records": recs, "stats": stats}

def render(data: dict, radio_svg: str) -> str:
    tpl = TEMPLATE.read_text()
    # The blob sits inside a <script> tag: escape "</" so quoted text can never close it.
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page = (tpl.replace("{{SHOW}}", data["show"]).replace("{{RADIO}}", radio_svg)
               .replace("__DATA__", blob))
    head, body = page.split('<div class="wrap">', 1)
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<style>body{margin:0}[hidden]{display:none!important}</style>\n'
            + head + '</head><body>\n<div class="wrap">' + body + "\n</body></html>\n")
