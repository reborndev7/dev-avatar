"""Step 1: diagnostic inspection of Source A and Source B.
Run: Blender -b --factory-startup --python inspect.py -- <fbx_A> <fbx_B> <report.txt>
Read-only on sources (imports only)."""
import bpy, sys, json
import numpy as np

fbx_a, fbx_b, out = sys.argv[sys.argv.index("--") + 1:]
lines = []
def p(*a):
    s = " ".join(str(x) for x in a); print(s); lines.append(s)

def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)

def mesh_stats(o):
    me = o.data
    n = len(me.vertices)
    co = np.empty(n * 3, np.float32); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    mw = np.array(o.matrix_world)
    wco = co @ mw[:3, :3].T + mw[:3, 3]
    d = {"verts": n, "edges": len(me.edges), "polys": len(me.polygons),
         "loops": len(me.loops), "tris": sum(len(pl.vertices) - 2 for pl in me.polygons),
         "bbox_world_min": wco.min(0).round(4).tolist(), "bbox_world_max": wco.max(0).round(4).tolist(),
         "uv_layers": {}, "materials": [], "vertex_groups": len(o.vertex_groups)}
    for uv in me.uv_layers:
        a = np.empty(len(me.loops) * 2, np.float32); uv.data.foreach_get("uv", a); a = a.reshape(-1, 2)
        d["uv_layers"][uv.name] = {"min": a.min(0).round(4).tolist(), "max": a.max(0).round(4).tolist(),
                                   "mean": a.mean(0).round(4).tolist(),
                                   "unique_uv_approx": int(len(np.unique((a * 4096).astype(np.int32), axis=0)))}
    mi = np.empty(len(me.polygons), np.int32); me.polygons.foreach_get("material_index", mi)
    counts = np.bincount(mi, minlength=max(1, len(o.material_slots)))
    for i, slot in enumerate(o.material_slots):
        m = slot.material
        info = {"slot": i, "name": m.name if m else None, "faces": int(counts[i]) if i < len(counts) else 0, "images": []}
        if m and m.node_tree:
            for nd in m.node_tree.nodes:
                if nd.type == "TEX_IMAGE" and nd.image:
                    im = nd.image
                    to = [l.to_socket.name + "@" + l.to_node.name for out_ in nd.outputs for l in out_.links]
                    info["images"].append({"node": nd.name, "image": im.name, "file": im.filepath,
                                           "size": list(im.size), "colorspace": im.colorspace_settings.name,
                                           "packed": bool(im.packed_file), "links": to})
        d["materials"].append(info)
    # skin weights
    if o.vertex_groups:
        wcount = np.zeros(n, np.int32)
        for v in me.vertices: wcount[v.index] = len(v.groups)
        d["skin"] = {"verts_weighted": int((wcount > 0).sum()), "max_influences": int(wcount.max()),
                     "mean_influences": float(wcount.mean().round(3)), "groups": [g.name for g in o.vertex_groups]}
    # islands (mesh segmentation) via loose parts
    import bmesh
    bm = bmesh.new(); bm.from_mesh(me)
    seen = set(); islands = 0
    bm.verts.ensure_lookup_table()
    for v in bm.verts:
        if v.index in seen: continue
        islands += 1; stack = [v]; seen.add(v.index)
        while stack:
            x = stack.pop()
            for e in x.link_edges:
                y = e.other_vert(x)
                if y.index not in seen: seen.add(y.index); stack.append(y)
    bm.free()
    d["loose_parts"] = islands
    d["first_verts_local"] = co[:3].round(5).tolist()
    return d, wco

def inspect(label, path):
    clear()
    bpy.ops.import_scene.fbx(filepath=path, use_anim=True)
    p("=" * 80); p(label, path); p("=" * 80)
    res = {"meshes": {}, "armatures": {}, "actions": {}}
    wcos = {}
    for o in bpy.context.scene.objects:
        p(f"OBJECT {o.name!r} type={o.type} parent={o.parent.name if o.parent else None} "
          f"loc={tuple(round(x,4) for x in o.location)} rot={tuple(round(x,4) for x in o.rotation_euler)} "
          f"scale={tuple(round(x,4) for x in o.scale)}")
        if o.type == "MESH":
            d, w = mesh_stats(o); res["meshes"][o.name] = d; wcos[o.name] = w
            d["modifiers"] = [(m.type, getattr(m, "object", None) and m.object.name) for m in o.modifiers]
            p(json.dumps(d, indent=1, default=str)[:6000])
        if o.type == "ARMATURE":
            arm = o.data
            res["armatures"][o.name] = {"bones": len(arm.bones), "names": [b.name for b in arm.bones],
                                        "action": o.animation_data.action.name if o.animation_data and o.animation_data.action else None,
                                        "nla_tracks": [t.name for t in o.animation_data.nla_tracks] if o.animation_data else []}
            p(json.dumps(res["armatures"][o.name], indent=1))
    for a in bpy.data.actions:
        res["actions"][a.name] = {"frame_range": list(a.frame_range), "users": a.users,
                                  "fcurves": sum(len(cb.fcurves) for l in a.layers for s in l.strips for cb in s.channelbags) if hasattr(a, "layers") and a.layers else len(getattr(a, "fcurves", []))}
    p("ACTIONS:", json.dumps(res["actions"], indent=1))
    p("IMAGES:", [(i.name, list(i.size), i.colorspace_settings.name, i.filepath, bool(i.packed_file)) for i in bpy.data.images])
    return res, wcos

ra, wa = inspect("SOURCE A", fbx_a)
rb, wb = inspect("SOURCE B", fbx_b)

p("=" * 80); p("COMPARISON"); p("=" * 80)
ma = list(ra["meshes"].values()); mb = list(rb["meshes"].values())
for k in ("verts", "edges", "polys", "tris", "loose_parts"):
    p(f"{k}: A={[m[k] for m in ma]} B={[m[k] for m in mb]}")
p("bbox A:", [(m["bbox_world_min"], m["bbox_world_max"]) for m in ma])
p("bbox B:", [(m["bbox_world_min"], m["bbox_world_max"]) for m in mb])
same_counts = [m["verts"] for m in ma] == [m["verts"] for m in mb] and [m["polys"] for m in ma] == [m["polys"] for m in mb]
p("Identical vertex/poly counts:", same_counts)
# Surface proximity: sample B verts, nearest A vert distance (scipy-free KD via mathutils)
from mathutils.kdtree import KDTree
A = np.concatenate(list(wa.values())); B = np.concatenate(list(wb.values()))
rng = np.random.default_rng(0)
sa = A[rng.choice(len(A), min(len(A), 400000), replace=False)]
kd = KDTree(len(sa))
for i, c in enumerate(sa): kd.insert(c, i)
kd.balance()
sb = B[rng.choice(len(B), min(len(B), 20000), replace=False)]
d = np.array([kd.find(c)[2] for c in sb])
diag = float(np.linalg.norm(A.max(0) - A.min(0)))
p(f"B->A nearest-vertex distance (subsampled A): median={np.median(d):.5f} p95={np.percentile(d,95):.5f} max={d.max():.5f}  (A bbox diag={diag:.4f})")
with open(out, "w") as f: f.write("\n".join(lines))
json.dump({"A": ra, "B": rb}, open(out.replace(".txt", ".json"), "w"), indent=1, default=str)
