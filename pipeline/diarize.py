"""Stage 5 - speaker attribution via ECAPA embeddings + agglomerative clustering.

Ungated (no HuggingFace token, no licence gate), unlike pyannote. Good enough for a
3-host show with clean audio; it will not resolve overlapping speech.

Limitation worth knowing: whisper segments on pauses, not on speaker changes, so a turn
can straddle two speakers. Short turns are left unlabelled rather than guessed at.
"""
from __future__ import annotations
import sys, warnings
from pathlib import Path
import numpy as np
warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

MIN_TURN_S = 1.5        # below this, ECAPA embeddings are unreliable
DIST = 0.62             # cosine distance gate for agglomerative clustering
MIN_CLUSTER = 5         # clusters smaller than this are fragments, not people
ABSORB_SIM = 0.55       # ...absorbed into a real speaker only if this similar
SR = 16000

def _encoder():
    from speechbrain.inference.speaker import EncoderClassifier
    return EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb",
        savedir=str(core.ROOT / "models" / "ecapa"), run_opts={"device": "cpu"})

def diarize_episode(con, guid, dist=DIST, quiet=False):
    import torch, soundfile as sf
    ep = con.execute("SELECT wav_path,title FROM episode WHERE guid=?", (guid,)).fetchone()
    turns = con.execute("SELECT idx,start_ms,end_ms FROM turn WHERE guid=? ORDER BY idx",
                        (guid,)).fetchall()
    if not ep or not ep["wav_path"] or not turns: return 0
    audio, sr = sf.read(ep["wav_path"], dtype="float32")
    if audio.ndim > 1: audio = audio.mean(axis=1)
    enc = _encoder()

    usable, vecs = [], []
    for t in turns:
        a, b = int(t["start_ms"]/1000*sr), int(t["end_ms"]/1000*sr)
        if (b - a) / sr < MIN_TURN_S or b > len(audio): continue
        clip = audio[a:min(b, a + sr*12)]                 # cap at 12 s, plenty for ID
        with torch.no_grad():
            v = enc.encode_batch(torch.from_numpy(clip).unsqueeze(0)).squeeze().numpy()
        vecs.append(v / (np.linalg.norm(v) + 1e-9)); usable.append(t["idx"])
    if len(vecs) < 3:
        if not quiet: print(f"  {guid.split('-')[0]}  too few usable turns"); return 0

    from sklearn.cluster import AgglomerativeClustering
    V = np.vstack(vecs)
    lab = AgglomerativeClustering(n_clusters=None, distance_threshold=dist,
                                  metric="cosine", linkage="average").fit_predict(V)
    # Agglomerative leaves a tail of 1-2 turn clusters: noisy or clipped speech, not people.
    # Absorb each into the nearest real speaker, but only when genuinely close -- a real guest
    # who speaks briefly must stay separate rather than be merged into a host.
    counts = {c: int((lab == c).sum()) for c in set(lab)}
    big = [c for c, n in counts.items() if n >= MIN_CLUSTER]
    if big:
        cents = {c: V[lab == c].mean(axis=0) for c in big}
        for c in cents: cents[c] /= np.linalg.norm(cents[c]) + 1e-9
        for i, l in enumerate(lab):
            if counts[int(l)] >= MIN_CLUSTER: continue
            sims = {c: float(V[i] @ cents[c]) for c in big}
            b = max(sims, key=sims.get)
            lab[i] = b if sims[b] >= ABSORB_SIM else -1          # -1 -> leave unlabelled
    keep = lab >= 0
    # biggest clusters get the lowest numbers, so SPK_0 is the dominant voice
    order = {c: i for i, (c, _) in enumerate(
        sorted(((c, int((lab == c).sum())) for c in set(lab[keep])), key=lambda kv: -kv[1]))}
    con.execute("UPDATE turn SET speaker=NULL WHERE guid=?", (guid,))
    for idx, l in zip(usable, lab):
        if l < 0: continue
        con.execute("UPDATE turn SET speaker=? WHERE guid=? AND idx=?",
                    (f"SPK_{order[int(l)]}", guid, idx))
    con.commit()
    if not quiet:
        sizes = sorted(((f"SPK_{order[int(c)]}", int((lab == c).sum())) for c in set(lab[keep])),
                       key=lambda kv: kv[0])
        print(f"  {guid.split('-')[0]}  {int(keep.sum())}/{len(turns)} turns labelled, "
              f"{len(set(lab[keep]))} speakers: " + " ".join(f"{k}={v}" for k, v in sizes[:8]))
    return len(set(lab[keep]))

def run(guid=None, dist=DIST):
    con = core.db()
    q = "SELECT guid FROM episode WHERE transcribed_at IS NOT NULL"
    args = []
    if guid: q += " AND guid LIKE ?"; args = [guid + "%"]
    for r in con.execute(q + " ORDER BY pub_date DESC", args).fetchall():
        diarize_episode(con, r["guid"], dist)
    con.close()

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    d = float(sys.argv[sys.argv.index("--dist")+1]) if "--dist" in sys.argv else DIST
    run(guid=a[0] if a else None, dist=d)
