"""Build the whole static site into _site/: home page, one digest per station, covers, CNAME.

Every number on the home page is read from the station databases at build time, so the page is
never edited by hand. The editorial copy (what each show is, what we heard across stations)
lives in site/home.html and STATIONS below.
"""
from __future__ import annotations
import sys, shutil, sqlite3, datetime, html
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, digest
from clipart import radio, hacker

SITE = core.ROOT / "site"
OUT = core.ROOT / "_site"
DOMAIN = "cybersecurityradio.ber.kim"

# Copy shown on each station card. Keys match core.SHOWS.
STATIONS = {
    "tbp": {"slug": "three-buddy-problem", "cover": "tbp.jpg", "cadence": "WEEKLY",
            "by": "Juan Andr&eacute;s Guerrero-Saade, Costin Raiu, Ryan Naraine",
            "desc": "Long, unscripted talk about threat intelligence, nation-state operations and the security industry.",
            "listen": "https://securityconversations.fireside.fm/"},
    "lowdown": {"slug": "the-low-down", "cover": "lowdown.jpg", "cadence": "WEEKLY",
                "by": "Matt Johansen, Ed (Low Level)",
                "desc": "An hour-long recap of the week's security news.",
                "listen": "https://www.lowdownpod.com/"},
    "threatcon1": {"slug": "threatcon1", "cover": "threatcon1.jpg", "cadence": "INTERVIEWS",
                   "by": "Interviews, one or two guests per episode",
                   "desc": "Short conversations with researchers, defenders and former officials. The digest can show guests and hosts separately.",
                   "listen": "https://www.threatcon1.org/podcast"},
    "oss": {"slug": "open-source-security", "cover": "oss.jpg", "cadence": "INTERVIEWS",
            "by": "Josh Bressers, with a guest each week",
            "desc": "How open source security actually works: maintainers, foundations, supply chains and policy.",
            "listen": "https://opensourcesecurity.io/"},
    "dd": {"slug": "detection-dispatch", "cover": "dd.jpg", "cadence": "INTERVIEWS",
           "by": "Alex Hurtado, with a guest each episode",
           "desc": "Detection engineering and threat hunting, with the people building the detections and the tools behind them.",
           "listen": "https://www.buzzsprout.com/2607537"},
}

def _con(key) -> sqlite3.Connection | None:
    p = core.ROOT / "data" / key / "listener.db"
    if not p.exists(): return None
    con = sqlite3.connect(p); con.row_factory = sqlite3.Row
    return con

def _hosts(key) -> set[str]:
    cfg = core.SHOWS[key]
    return set(cfg["hosts"]) if cfg.get("tag_hosts") else set()

def _num(n) -> str: return f"{n:,}"

def station_stats(con) -> dict:
    eps = con.execute("""SELECT COUNT(*) n, COALESCE(SUM(duration_s),0) s FROM episode
                         WHERE guid IN (SELECT DISTINCT guid FROM record)""").fetchone()
    latest = con.execute("""SELECT e.title, e.pub_date, (SELECT COUNT(*) FROM record r WHERE r.guid=e.guid) n
                            FROM episode e WHERE e.guid IN (SELECT DISTINCT guid FROM record)
                            ORDER BY e.pub_date DESC LIMIT 1""").fetchone()
    wk = digest.latest_week(con)
    themes = con.execute("SELECT COUNT(*) n FROM theme_history WHERE week=? AND event!='dormant'",
                         (wk,)).fetchone()["n"] if wk else 0
    recs = con.execute("SELECT COUNT(*) n FROM record").fetchone()["n"]
    return {"eps": eps["n"], "hours": eps["s"] / 3600, "records": recs, "themes": themes,
            "week": wk, "latest": dict(latest) if latest else None}

def station_card(key, st) -> str:
    c = STATIONS[key]; name = core.SHOWS[key]["name"]; href = f"digests/{c['slug']}.html"
    latest = st["latest"]
    now = (f'<p class="now"><b>LATEST</b><i>{html.escape(latest["title"])}</i> '
           f'<span class="when">({latest["pub_date"][:10]})</span></p>') if latest else ""
    hrs = f"{st['hours']:.1f}" if st["hours"] < 10 else f"{st['hours']:.0f}"
    return f'''<div class="station">
  <a href="{href}"><img src="covers/{c['cover']}" alt="{name} cover art" width="120" height="120"></a>
  <div>
    <h3><a href="{href}">{name}</a><span class="cadence">{c['cadence']}</span></h3>
    <p class="by">{c['by']}</p>
    <p class="desc">{c['desc']}</p>
    {now}
    <p class="stats">{st['eps']} episodes &middot; {hrs} hrs &middot; {_num(st['records'])} problems &middot; {st['themes']} themes</p>
    <p class="actions"><a class="btn" href="{href}">Read the digest</a> <a href="{c['listen']}">Listen to the show</a></p>
  </div>
</div>
'''

def build() -> None:
    if OUT.exists(): shutil.rmtree(OUT)
    (OUT / "digests").mkdir(parents=True)
    shutil.copytree(SITE / "covers", OUT / "covers")
    radio_svg = radio()
    cards, totals, weeks, newest = [], {"eps": 0, "hours": 0, "records": 0, "themes": 0}, [], None
    for key in STATIONS:
        con = _con(key)
        if con is None: print(f"  {key}: no database, skipped"); continue
        st = station_stats(con)
        data = digest.build(con, core.SHOWS[key]["name"], _hosts(key))
        (OUT / "digests" / f"{STATIONS[key]['slug']}.html").write_text(digest.render(data, radio_svg))
        con.close()
        cards.append(station_card(key, st))
        for k in totals: totals[k] += st[k]
        if st["week"]: weeks.append(st["week"])
        if st["latest"] and (newest is None or st["latest"]["pub_date"] > newest): newest = st["latest"]["pub_date"]
        print(f"  {key}: {st['eps']} eps, {st['records']} records, {st['themes']} themes, week {st['week']}")
    today = datetime.date.today()
    fresh = newest and (today - datetime.date.fromisoformat(newest[:10])).days <= 7
    term = ("<pre class=\"term\">C:\\&gt; tune cybersecurity_radio\n"
            f"Tuning... {len(cards)} stations found.\n"
            f"Transcribing {totals['hours']:.1f} hours of audio... OK\n"
            f"Extracting problems... {_num(totals['records'])} found\n"
            f"Grouping into themes... {totals['themes']} live\n\n"
            "C:\\&gt; <span class=\"cursor\"> </span></pre>")
    badge = ('<span class="blink" style="font-size:.6em;vertical-align:middle">NEW!</span> '
             f'<span style="font-size:.55em;font-weight:normal;font-style:italic">new episode {newest[:10]}</span>'
             ) if fresh else ""
    page = ((SITE / "home.html").read_text()
            .replace("{{RADIO}}", radio_svg).replace("{{HACKER}}", hacker())
            .replace("{{TERMINAL}}", term).replace("{{STATIONS}}", "\n".join(cards))
            .replace("{{NEW_BADGE}}", badge)
            .replace("{{UPDATED}}", today.strftime("%B %-d, %Y")))
    head, body = page.split("</style>", 1)
    head = "\n".join(l for l in head.splitlines() if "claude:viewport" not in l)
    (OUT / "index.html").write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="description" content="Cybersecurity podcasts and the problems that haunt them">\n'
        + head + "</style>\n</head><body style=\"margin:0\">" + body + "</body></html>\n")
    (OUT / "CNAME").write_text(DOMAIN + "\n")
    (OUT / ".nojekyll").write_text("")
    print(f"site -> {OUT}")

if __name__ == "__main__":
    build()
