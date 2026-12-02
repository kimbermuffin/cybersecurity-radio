"""Stage 8b - re-cluster the whole accumulated corpus weekly, carry theme identity forward.

Cluster freely, re-label conservatively. A matched theme keeps its ID *and its label*;
labels are minted only for births, merges and splits. That is what lets a theme be
re-derived from scratch every week and still support a trend line across months.

Deviation from the original brief, deliberate: the brief said match on centroid cosine
>=0.8 AND membership Jaccard >=0.8. Jaccard 0.8 is unreachable against a growing corpus --
every new record dilutes it -- so the gate here is cosine >=0.80 with Jaccard >=0.25 as
confirmation. Tune with --cos/--jac once there is real history.
"""
from __future__ import annotations
import sys, json, uuid, datetime
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

COS_GATE, JAC_GATE, DORMANT_WEEKS = 0.80, 0.25, 6
MIN_CLUSTER, MIN_SAMPLES = 3, 2
DEGENERATE_FRAC = 0.35     # one cluster holding more than this share = not a clustering
SELECTION = "leaf"
# MEASURED, not chosen. HDBSCAN's default selection is "eom" (excess of mass), which was fine at
# 170 records and collapsed at 326: one cluster holding 313 of them (96%), tripping the degeneracy
# guard. Swept over the stored embeddings at 326 records:
#   eom  min_cluster=3 -> 2 clusters, biggest 96%   DEGENERATE
#   eom  min_cluster=5 -> 3 clusters, biggest 12%
#   leaf min_cluster=3 -> 24 clusters, biggest 6%   <- this
# "eom" merges a chain of adjacent topics into one blob as the corpus fills in the space between
# them; "leaf" takes the finest stable split instead. High unclustered counts are expected and are
# not a defect -- a problem raised once is a first-class output, not noise to be tuned away.

def iso_week(d=None) -> str:
    d = d or datetime.date.today()
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"

def _blob(v: np.ndarray) -> bytes: return v.astype("float32").tobytes()
def _vec(b: bytes) -> np.ndarray:  return np.frombuffer(b, dtype="float32")

def ensure_embeddings(con) -> tuple[list[str], np.ndarray]:
    from embed import embed_records, RECORD_MODEL
    rows = con.execute("SELECT record_id, problem FROM record ORDER BY created_at, record_id").fetchall()
    have = {r["record_id"]: _vec(r["vec"]) for r in
            con.execute("SELECT record_id, vec FROM embedding WHERE model=?", (RECORD_MODEL,))}
    todo = [r for r in rows if r["record_id"] not in have]
    if todo:
        print(f"  embedding {len(todo)} new record(s) with {RECORD_MODEL}")
        vecs = embed_records([r["problem"] for r in todo])
        for r, v in zip(todo, vecs):
            con.execute("INSERT OR REPLACE INTO embedding (record_id,model,dim,vec) VALUES (?,?,?,?)",
                        (r["record_id"], RECORD_MODEL, len(v), _blob(v)))
            have[r["record_id"]] = v.astype("float32")
        con.commit()
    ids = [r["record_id"] for r in rows]
    return ids, np.vstack([have[i] for i in ids]) if ids else np.zeros((0, 1))

def label_themes(groups: dict[str, list[str]]) -> dict[str, str]:
    """Ask the model for a short noun phrase per cluster. Falls back to the centroid text."""
    fallback = {tid: (texts[0][:70] + ("…" if len(texts[0]) > 70 else ""))
                for tid, texts in groups.items()}
    if not groups: return {}
    try:
        import llm
        payload = {tid: texts[:5] for tid, texts in groups.items()}
        # Structured outputs need closed objects, so the labels come back as a list of pairs
        # rather than a {cluster_id: label} map.
        schema = {"type": "object", "additionalProperties": False, "required": ["labels"],
                  "properties": {"labels": {"type": "array", "items": {
                      "type": "object", "additionalProperties": False,
                      "required": ["cluster_id", "label"],
                      "properties": {"cluster_id": {"type": "string"}, "label": {"type": "string"}}}}}}
        got, _, _ = llm.call_json(
            "Name each cluster of problems with a short noun phrase (3-7 words) describing the "
            "shared difficulty. Concrete over abstract. Return one label per cluster_id.",
            json.dumps(payload, indent=1), schema, effort="medium", max_tokens=8000)
        got = {x["cluster_id"]: x["label"] for x in (got or {}).get("labels", [])}
        return {tid: got.get(tid) or fallback[tid] for tid in groups}
    except Exception as e:
        print(f"  (labelling fell back to centroid text: {e})")
        return fallback

def relabel_fallbacks(con, week) -> int:
    """Give a real name to any of this week's themes still named after a cut-off member problem.

    Matched themes keep last week's label, so a failed labelling call would otherwise leave a
    cut-off name in place for good. Cheap: one call, and only when such themes exist.
    """
    todo = {}
    for h in con.execute("""SELECT theme_id, label FROM theme_history
                            WHERE week=? AND event!='dormant' AND label LIKE '%…'""", (week,)).fetchall():
        members = [m["problem"] for m in con.execute(
            """SELECT r.problem FROM theme_member m JOIN record r USING (record_id)
               WHERE m.week=? AND m.theme_id=?""", (week, h["theme_id"]))]
        if any(p.startswith(h["label"].rstrip("…")) for p in members):
            todo[h["theme_id"]] = members
    if not todo: return 0
    got = label_themes(todo)
    n = 0
    for tid, label in got.items():
        if label.endswith("…"): continue              # the call failed again; leave it
        con.execute("UPDATE theme SET label=? WHERE theme_id=?", (label, tid))
        con.execute("UPDATE theme_history SET label=? WHERE theme_id=? AND week=?", (label, tid, week))
        n += 1
    con.commit()
    print(f"  named {n} of {len(todo)} theme(s) that only had a cut-off problem as their name")
    return n

def label_dump(week=None, out=None):
    """Write the themes still carrying a fallback label, with sample members, for an agent or human.

    The model call is one of three interchangeable ways to
    produce the label, and nothing downstream can tell which was used. A fallback label is centroid
    text -- a truncated copy of one member's problem -- so it is detectable as `label` appearing
    verbatim at the head of some member record.
    """
    con = core.db(); week = week or iso_week()
    rows = con.execute("""SELECT theme_id, label, event, n_records FROM theme_history
                          WHERE week=? AND event IN ('new','split','merged')""", (week,)).fetchall()
    todo = []
    for r in rows:
        members = [m["problem"] for m in con.execute(
            "SELECT problem FROM record WHERE theme_id=? ORDER BY confidence DESC LIMIT 8",
            (r["theme_id"],))]
        stub = r["label"].rstrip("…")
        if not any(p.startswith(stub) for p in members):
            continue                     # a real label, leave it alone
        todo.append({"theme_id": r["theme_id"], "event": r["event"],
                     "n_records": r["n_records"], "current_label": r["label"],
                     "members": members})
    path = Path(out or (core.DATA / "label_todo.json"))
    path.write_text(json.dumps(todo, indent=1, ensure_ascii=False))
    print(f"{len(todo)} theme(s) need a label -> {path}")
    print("write {theme_id: label} to data/label_done.json, then --relabel-load")
    con.close()

def label_load(path=None):
    """Apply {theme_id: label} to both `theme` and this week's `theme_history`."""
    con = core.db()
    got = json.loads(Path(path or (core.DATA / "label_done.json")).read_text())
    n = 0
    for tid, label in got.items():
        cur = con.execute("SELECT 1 FROM theme WHERE theme_id=?", (tid,)).fetchone()
        if not cur:
            print(f"  ! unknown theme_id {tid}"); continue
        con.execute("UPDATE theme SET label=? WHERE theme_id=?", (label, tid))
        con.execute("UPDATE theme_history SET label=? WHERE theme_id=? AND week=?",
                    (label, tid, iso_week()))
        n += 1
    con.commit(); con.close()
    print(f"relabelled {n} theme(s)")

def run(week=None, cos=COS_GATE, jac=JAC_GATE, min_cluster=MIN_CLUSTER, min_samples=MIN_SAMPLES,
        selection=SELECTION):
    from sklearn.cluster import HDBSCAN
    con = core.db(); week = week or iso_week()
    ids, X = ensure_embeddings(con)
    if len(ids) < 5:
        print(f"only {len(ids)} records; need at least 5 to cluster"); con.close(); return

    # Compare against the PREVIOUS week, never the current one. Reading membership off
    # record.theme_id compares a re-run against its own earlier output, so every cluster looks
    # like a split of whatever the last run produced -- lineage that is pure artefact. Membership
    # is snapshotted per week in theme_member so a same-week re-run is a replacement, not a
    # generation.
    pw = con.execute("SELECT MAX(week) w FROM theme_history WHERE week < ?", (week,)).fetchone()["w"]
    prev, prev_members, prev_cent = {}, {}, {}
    if pw:
        for r in con.execute("SELECT theme_id, record_id FROM theme_member WHERE week=?", (pw,)):
            prev[r["record_id"]] = r["theme_id"]
            prev_members.setdefault(r["theme_id"], set()).add(r["record_id"])
        prev_cent = {r["theme_id"]: _vec(r["centroid"]) for r in con.execute(
            "SELECT theme_id, centroid FROM theme_history WHERE week=?", (pw,)) if r["centroid"]}
    con.execute("DELETE FROM theme_history WHERE week=?", (week,))
    con.execute("DELETE FROM theme_member WHERE week=?", (week,))

    lab = HDBSCAN(min_cluster_size=min_cluster, min_samples=min_samples, metric="euclidean",
                  cluster_selection_method=selection, copy=True).fit_predict(X)
    clusters: dict[int, list[int]] = {}
    for i, l in enumerate(lab):
        if l >= 0: clusters.setdefault(int(l), []).append(i)
    noise = [ids[i] for i, l in enumerate(lab) if l < 0]
    print(f"  HDBSCAN: {len(clusters)} cluster(s), {len(noise)} unclustered of {len(ids)} records")
    # Degeneracy guard. On a small or homogeneous corpus HDBSCAN collapses everything into one
    # blob, which still produces themes, a digest and a trend line -- all meaningless. Say so
    # rather than let a plausible-looking output through.
    if clusters:
        biggest = max(len(v) for v in clusters.values())
        if biggest > DEGENERATE_FRAC * len(ids) or len(clusters) < 3:
            print(f"  !! DEGENERATE: largest cluster holds {biggest}/{len(ids)} records "
                  f"({biggest/len(ids):.0%}) across {len(clusters)} cluster(s).")
            print(f"  !! Themes from this run are not trustworthy. Corpus is too small or too "
                  f"homogeneous; re-run once more episodes are extracted, or pass --min-cluster.")

    new_cent = {c: X[idx].mean(axis=0) for c, idx in clusters.items()}
    for c, v in new_cent.items(): new_cent[c] = v / (np.linalg.norm(v) + 1e-9)
    new_members = {c: {ids[i] for i in idx} for c, idx in clusters.items()}

    # --- align this week's clusters to last week's themes -------------------
    assign: dict[int, str] = {}; events: dict[int, str] = {}; parents: dict[int, list] = {}
    if prev_cent and clusters:
        from scipy.optimize import linear_sum_assignment
        olds = list(prev_cent); news = list(clusters)
        S = np.zeros((len(news), len(olds)))
        for a, c in enumerate(news):
            for b, t in enumerate(olds):
                cs = float(new_cent[c] @ (prev_cent[t] / (np.linalg.norm(prev_cent[t]) + 1e-9)))
                inter = len(new_members[c] & prev_members.get(t, set()))
                union = len(new_members[c] | prev_members.get(t, set())) or 1
                S[a, b] = cs if (cs >= cos and inter / union >= jac) else 0.0
        ri, ci = linear_sum_assignment(-S)
        for a, b in zip(ri, ci):
            if S[a, b] > 0:
                assign[news[a]] = olds[b]; events[news[a]] = "continued"
    # unmatched clusters: split off a parent, or genuinely new
    for c in clusters:
        if c in assign: continue
        origin: dict[str, int] = {}
        for rid in new_members[c]:
            if rid in prev: origin[prev[rid]] = origin.get(prev[rid], 0) + 1
        top = max(origin.items(), key=lambda kv: kv[1]) if origin else None
        tid = "t_" + uuid.uuid4().hex[:6]
        assign[c] = tid
        if top and top[1] >= 0.5 * len(new_members[c]):
            events[c] = "split"; parents[c] = [top[0]]
        else:
            events[c] = "new"; parents[c] = sorted(origin) or []
    # merges: a prior theme whose members mostly moved into one matched cluster
    matched_old = {v for k, v in assign.items() if events.get(k) == "continued"}
    for t, mem in prev_members.items():
        if t in matched_old: continue
        dest: dict[int, int] = {}
        for rid in mem:
            for c, nm in new_members.items():
                if rid in nm: dest[c] = dest.get(c, 0) + 1
        if dest:
            c = max(dest, key=dest.get)
            if dest[c] >= 0.5 * len(mem) and events.get(c) == "continued":
                events[c] = "merged"; parents.setdefault(c, []).append(t)

    # --- label only births, merges and splits -------------------------------
    need = {assign[c]: [con.execute("SELECT problem FROM record WHERE record_id=?", (r,)).fetchone()["problem"]
                        for r in sorted(new_members[c])[:5]]
            for c in clusters if events[c] in ("new", "split", "merged")}
    labels = label_themes(need)
    for c in clusters:
        tid = assign[c]
        if tid not in labels:
            row = con.execute("SELECT label FROM theme WHERE theme_id=?", (tid,)).fetchone()
            labels[tid] = row["label"] if row else "(unlabelled)"

    # --- persist ------------------------------------------------------------
    con.execute("UPDATE record SET theme_id=NULL")
    for c, idx in clusters.items():
        tid = assign[c]
        for i in idx:
            con.execute("UPDATE record SET theme_id=? WHERE record_id=?", (tid, ids[i]))
            con.execute("INSERT OR REPLACE INTO theme_member (week,theme_id,record_id) VALUES (?,?,?)",
                        (week, tid, ids[i]))
        spk = con.execute(f"""SELECT COUNT(DISTINCT COALESCE(speaker,'?')) n FROM record
                              WHERE theme_id=?""", (tid,)).fetchone()["n"]
        con.execute("""INSERT OR REPLACE INTO theme (theme_id,label,born_week,last_seen_week,n_records)
                       VALUES (?,?,COALESCE((SELECT born_week FROM theme WHERE theme_id=?),?),?,?)""",
                    (tid, labels[tid], tid, week, week, len(idx)))
        con.execute("""INSERT OR REPLACE INTO theme_history
                       (week,theme_id,label,centroid,n_records,n_speakers,parent_ids,event)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (week, tid, labels[tid], _blob(new_cent[c]), len(idx), spk,
                     json.dumps(parents.get(c, [])), events[c]))
    # dormancy
    for t in prev_members:
        if t not in {assign[c] for c in clusters}:
            con.execute("""INSERT OR REPLACE INTO theme_history
                (week,theme_id,label,centroid,n_records,n_speakers,parent_ids,event)
                VALUES (?,?,COALESCE((SELECT label FROM theme WHERE theme_id=?),'(gone)'),
                        NULL,0,0,'[]','dormant')""", (week, t, t))
    con.commit()
    ev: dict[str, int] = {}
    for c in clusters: ev[events[c]] = ev.get(events[c], 0) + 1
    print(f"  week {week}: " + ", ".join(f"{k}={v}" for k, v in sorted(ev.items())) or "  (none)")
    print(f"  unclustered (singular problems, kept): {len(noise)}")
    relabel_fallbacks(con, week)
    con.close()

if __name__ == "__main__":
    a = sys.argv[1:]
    def opt(f, d):
        return float(a[a.index(f)+1]) if f in a else d
    wk = next((x for x in a if x.startswith("20")), None)
    if "--relabel-dump" in a:
        label_dump(wk)
    elif "--relabel-load" in a:
        label_load(next((x for x in a if x.endswith(".json")), None))
    else:
        run(week=wk,
            cos=opt("--cos", COS_GATE), jac=opt("--jac", JAC_GATE),
            min_cluster=int(opt("--min-cluster", MIN_CLUSTER)),
            min_samples=int(opt("--min-samples", MIN_SAMPLES)),
            selection=a[a.index("--method")+1] if "--method" in a else SELECTION)
