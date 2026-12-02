"""Drop near-duplicate problems within one episode.

The prompt asks for one record per problem, but a speaker who comes back to a point a few
minutes later lands in a different segment, and each segment is read on its own. This pass
compares every problem in an episode against the others and keeps one of each near-copy.

THRESHOLD is measured, not chosen: on the first Open Source Security run (477 records), every
same-episode pair at cosine >= 0.86 was the same point said twice; below ~0.82 pairs were
related but genuinely different problems. 0.88 leaves margin on the safe side.
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

THRESHOLD = 0.88

def drop_near_duplicates(con, guid, threshold=THRESHOLD, verbose=True) -> int:
    from embed import embed_records, RECORD_MODEL
    rows = con.execute("""SELECT record_id, segment_id, problem, speaker, t_start FROM record
                          WHERE guid=? ORDER BY t_start""", (guid,)).fetchall()
    if len(rows) < 2: return 0
    V = embed_records([r["problem"] for r in rows]).astype("float32")
    V /= np.linalg.norm(V, axis=1, keepdims=True) + 1e-9
    S = V @ V.T
    # Keep a named speaker over an unnamed one, then the earlier mention.
    order = sorted(range(len(rows)), key=lambda i: (rows[i]["speaker"] is None, rows[i]["t_start"]))
    kept, dropped = [], []
    for i in order:
        twin = next((k for k in kept if S[i, k] >= threshold), None)
        if twin is None: kept.append(i)
        else: dropped.append((i, twin))
    for i, k in dropped:
        if verbose:
            print(f"  dup {S[i,k]:.2f}: {rows[i]['problem'][:90]}\n        = {rows[k]['problem'][:90]}")
        con.execute("DELETE FROM record WHERE record_id=?", (rows[i]["record_id"],))
    for i in kept:   # the clustering stage reuses these instead of embedding again
        con.execute("INSERT OR REPLACE INTO embedding (record_id,model,dim,vec) VALUES (?,?,?,?)",
                    (rows[i]["record_id"], RECORD_MODEL, V.shape[1], V[i].tobytes()))
    for sid in {r["segment_id"] for r in rows}:
        con.execute("""UPDATE coverage SET n_records=(SELECT COUNT(*) FROM record WHERE segment_id=?)
                       WHERE segment_id=?""", (sid, sid))
    con.commit()
    return len(dropped)

if __name__ == "__main__":
    con = core.db()
    for g in [r["guid"] for r in con.execute("SELECT DISTINCT guid FROM record")]:
        print(g[:12], drop_near_duplicates(con, g))
