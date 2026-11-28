"""Measure B UV overlap/coverage and fit A->B similarity transform (bbox init + ICP).
Blender -b --factory-startup --python analyze_align_uv.py -- <fbx_A> <fbx_B> <out.json>"""
import bpy, sys, json
import numpy as np
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree
fa, fb, out = sys.argv[sys.argv.index("--") + 1:]

def load(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=path, use_anim=True)
    for o in bpy.context.scene.objects:
        if o.type == "ARMATURE": o.data.pose_position = "REST"
    o = [o for o in bpy.context.scene.objects if o.type == "MESH"][0]
    me = o.data
    co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    mw = np.array(o.matrix_world)
    tri = np.empty(len(me.polygons) * 3, np.int32); me.polygons.foreach_get("vertices", tri); tri = tri.reshape(-1, 3)
    uv = np.empty(len(me.loops) * 2, np.float32); me.uv_layers.active.data.foreach_get("uv", uv); uv = uv.reshape(-1, 3, 2)
    return co @ mw[:3, :3].T + mw[:3, 3], tri, uv

A, triA, _ = load(fa)
B, triB, uvB = load(fb)
res = {}
# --- UV overlap on B (raster 2048)
N = 2048
cov = np.zeros((N, N), np.uint16)
for t in uvB:
    p = t * N
    x0, y0 = np.floor(p.min(0)).astype(int); x1, y1 = np.ceil(p.max(0)).astype(int)
    x0, y0 = max(x0, 0), max(y0, 0); x1, y1 = min(x1, N), min(y1, N)
    if x1 <= x0 or y1 <= y0: continue
    xs, ys = np.meshgrid(np.arange(x0, x1) + .5, np.arange(y0, y1) + .5)
    a, b, c = p
    d = (b[1]-c[1])*(a[0]-c[0]) + (c[0]-b[0])*(a[1]-c[1])
    if abs(d) < 1e-12: continue
    l1 = ((b[1]-c[1])*(xs-c[0]) + (c[0]-b[0])*(ys-c[1])) / d
    l2 = ((c[1]-a[1])*(xs-c[0]) + (a[0]-c[0])*(ys-c[1])) / d
    m = (l1 >= 0) & (l2 >= 0) & (l1 + l2 <= 1)
    cov[y0:y1, x0:x1] += m
res["uv_B_coverage"] = float((cov > 0).mean())
res["uv_B_overlap_fraction_of_covered"] = float((cov > 1).sum() / max(1, (cov > 0).sum()))
# --- alignment: sample surface points of A (area weighted) for KD tree, B vertices as query
rng = np.random.default_rng(1)
def sample(V, T, n):
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    ar = np.linalg.norm(np.cross(b - a, c - a), axis=1); idx = rng.choice(len(T), n, p=ar / ar.sum())
    r1, r2 = rng.random(n), rng.random(n); s = np.sqrt(r1)
    return (1 - s)[:, None] * a[idx] + (s * (1 - r2))[:, None] * b[idx] + (s * r2)[:, None] * c[idx]
SA = sample(A, triA, 300000); SB = sample(B, triB, 30000)
# bbox init: scale by height, align bbox centers
s0 = (B[:, 2].max() - B[:, 2].min()) / (A[:, 2].max() - A[:, 2].min())
t0 = (B.max(0) + B.min(0)) / 2 - s0 * (A.max(0) + A.min(0)) / 2
kd = KDTree(len(SB))
for i, c in enumerate(SB): kd.insert(c, i)
kd.balance()
s, R, t = s0, np.eye(3), t0
sub = SA[rng.choice(len(SA), 20000, replace=False)]
def dists(s, R, t, pts):
    P = s * pts @ R.T + t
    q = np.array([kd.find(p) for p in P], dtype=object)
    return P, np.array([np.array(x[0]) for x in q]), np.array([x[2] for x in q])
hist = []
for it in range(25):
    P, Q, d = dists(s, R, t, sub)
    keep = d < np.percentile(d, 90)
    X = sub[keep]; Y = Q[keep]
    mx, my = X.mean(0), Y.mean(0); Xc, Yc = X - mx, Y - my
    U, S, Vt = np.linalg.svd(Yc.T @ Xc)
    D = np.diag([1, 1, np.sign(np.linalg.det(U @ Vt))])
    R = U @ D @ Vt; s = (S * np.diag(D)).sum() / (Xc ** 2).sum(); t = my - s * R @ mx
    hist.append(float(np.median(d)))
P, Q, d = dists(s, R, t, SA[rng.choice(len(SA), 50000, replace=False)])
# reverse: B surface to A surface
kdA = KDTree(len(SA)); Aal = s * SA @ R.T + t
for i, c in enumerate(Aal): kdA.insert(c, i)
kdA.balance()
dB = np.array([kdA.find(p)[2] for p in SB[:20000]])
H = B[:, 2].max() - B[:, 2].min()
res.update({"scale": float(s), "R": R.tolist(), "t": t.tolist(), "bbox_init_scale": float(s0), "icp_median_hist": hist,
            "A_to_B_dist_median": float(np.median(d)), "A_to_B_p95": float(np.percentile(d, 95)), "A_to_B_p99": float(np.percentile(d, 99)), "A_to_B_max": float(d.max()),
            "B_to_A_dist_median": float(np.median(dB)), "B_to_A_p95": float(np.percentile(dB, 95)), "B_to_A_p99": float(np.percentile(dB, 99)), "B_to_A_max": float(dB.max()),
            "B_height": float(H)})
json.dump(res, open(out, "w"), indent=1)
print(json.dumps(res, indent=1))
