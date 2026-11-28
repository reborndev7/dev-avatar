"""Restore Source A appearance onto Source B (Mixamo rig) by surface-projection bake.

Blender -b --factory-startup --python restore.py -- <fbx_A> <fbx_B> <A_sidecar_textures_dir> <align.json> <out_dir> [res]

- Sources are only imported (read), never written.
- B's armature, bones, vertex groups/weights, actions are not touched: only B's material is replaced.
- Safe to re-run: every output is regenerated inside <out_dir>.
"""
import bpy, sys, json, os, hashlib, time
import numpy as np
from mathutils import Matrix

argv = sys.argv[sys.argv.index("--") + 1:]
FBX_A, FBX_B, TEX_A, ALIGN, OUT = argv[:5]
RES = int(argv[5]) if len(argv) > 5 else 4096
# Bake ray settings, from measured B->A surface distance (median 2.6 mm, max 8.6 mm, B height 1.62 m).
CAGE_EXTRUSION = 0.010
MAX_RAY = 0.020
STEM = "ChibiMage_Restored_Animated"
TEX_OUT = os.path.join(OUT, "textures"); INTER = os.path.join(OUT, "intermediate")
os.makedirs(TEX_OUT, exist_ok=True); os.makedirs(INTER, exist_ok=True)
for src in (FBX_A, FBX_B):
    assert os.path.abspath(src) not in {os.path.abspath(os.path.join(OUT, f"{STEM}.{e}")) for e in ("fbx", "blend")}

log_lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print("[restore]", s, flush=True); log_lines.append(s)

# ---------------------------------------------------------------- fingerprint helpers
def rig_fingerprint():
    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    mesh = next(o for o in bpy.data.objects if o.type == "MESH" and o.find_armature() == arm)
    me = mesh.data
    w = np.zeros((len(me.vertices), len(mesh.vertex_groups)), np.float32)
    for v in me.vertices:
        for g in v.groups: w[v.index, g.group] = g.weight
    co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
    uv = np.empty(len(me.loops) * 2, np.float32); me.uv_layers[0].data.foreach_get("uv", uv)
    acts = {}
    for a in bpy.data.actions:
        keys = []
        for layer in a.layers:
            for strip in layer.strips:
                for cb in strip.channelbags:
                    for fc in cb.fcurves:
                        k = np.empty(len(fc.keyframe_points) * 2, np.float32); fc.keyframe_points.foreach_get("co", k); keys.append(k)
        acts[a.name] = {"range": [round(x, 3) for x in a.frame_range], "fcurves": len(keys),
                        "keys_md5": hashlib.md5(b"".join(k.tobytes() for k in keys)).hexdigest()}
    return {"armature": arm.name, "bones": [b.name for b in arm.data.bones],
            "rest_md5": hashlib.md5(b"".join(np.array(b.matrix_local, np.float32).tobytes() for b in arm.data.bones)).hexdigest(),
            "mesh": mesh.name, "verts": len(me.vertices), "polys": len(me.polygons),
            "co_md5": hashlib.md5(co.tobytes()).hexdigest(), "uv_md5": hashlib.md5(uv.tobytes()).hexdigest(),
            "vgroups": [g.name for g in mesh.vertex_groups], "weights_md5": hashlib.md5(w.tobytes()).hexdigest(),
            "modifiers": [(m.type, m.object.name if getattr(m, "object", None) else None) for m in mesh.modifiers],
            "parent": mesh.parent.name if mesh.parent else None,
            "actions": acts, "fps": bpy.context.scene.render.fps}

# ---------------------------------------------------------------- 1. import B
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=FBX_B, use_anim=True)
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
meshB = next(o for o in bpy.data.objects if o.type == "MESH")
before = rig_fingerprint()
orig_action = arm.animation_data.action if arm.animation_data else None
orig_slot = arm.animation_data.action_slot if orig_action else None
log("B imported:", before["mesh"], before["verts"], "verts,", len(before["bones"]), "bones,", len(before["actions"]), "actions, fps", before["fps"])
smooth = np.empty(len(meshB.data.polygons), bool); meshB.data.polygons.foreach_get("use_smooth", smooth)
log("B smooth-shaded polys:", f"{smooth.mean():.3f}")
old_mats = [s.material for s in meshB.material_slots]
old_images = {n.image for m in old_mats if m for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}
arm.data.pose_position = "REST"   # bake against bind-pose surface; restored to POSE afterwards

# ---------------------------------------------------------------- 2. import A, align to B
pre = set(bpy.data.objects)
fps = (bpy.context.scene.render.fps, bpy.context.scene.render.fps_base)
bpy.ops.import_scene.fbx(filepath=FBX_A, use_anim=False)
bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = fps  # A import resets fps to 24
newA = [o for o in bpy.data.objects if o not in pre]
meshA = next(o for o in newA if o.type == "MESH")
al = json.load(open(ALIGN))
M = Matrix.Translation(al["t"]) @ Matrix.Diagonal((al["scale"],) * 3 + (1.0,)) @ Matrix(al["R"]).to_4x4()
wm = meshA.matrix_world.copy()
meshA.parent = None
meshA.matrix_world = M @ wm
for o in newA:
    if o is not meshA: bpy.data.objects.remove(o)
meshA.name = "SourceA_aligned_bake_source"
log("A aligned with scale", round(al["scale"], 5), "t", [round(x, 4) for x in al["t"]])

# ---------------------------------------------------------------- 3. A bake-source material
matA = meshA.material_slots[0].material
ntA = matA.node_tree
baseA = next(n.image for n in ntA.nodes if n.type == "TEX_IMAGE" and n.image.colorspace_settings.name == "sRGB")
normA = next(n.image for n in ntA.nodes if n.type == "TEX_IMAGE" and any(l.to_node.type == "NORMAL_MAP" for l in n.outputs[0].links))
roughA = bpy.data.images.load(os.path.join(TEX_A, "conversion_material_0_roughnessMap.png")); roughA.colorspace_settings.name = "Non-Color"
metalA = bpy.data.images.load(os.path.join(TEX_A, "conversion_material_0_metalnessMap.png")); metalA.colorspace_settings.name = "Non-Color"
px = np.empty(baseA.size[0] * baseA.size[1] * 4, np.float32); baseA.pixels.foreach_get(px)
log("A base colour alpha min/mean:", float(px[3::4].min()), round(float(px[3::4].mean()), 4))
del px
ntA.nodes.clear()
outA = ntA.nodes.new("ShaderNodeOutputMaterial")
uvA = ntA.nodes.new("ShaderNodeUVMap"); uvA.uv_map = meshA.data.uv_layers[0].name
def tex(nt, img, uvnode=None):
    n = nt.nodes.new("ShaderNodeTexImage"); n.image = img; n.interpolation = "Linear"
    if uvnode: nt.links.new(uvnode.outputs["UV"], n.inputs["Vector"])
    return n
tA = {k: tex(ntA, im, uvA) for k, im in (("base", baseA), ("normal", normA), ("rough", roughA), ("metal", metalA))}
emis = ntA.nodes.new("ShaderNodeEmission"); emis.inputs["Strength"].default_value = 1.0
bsdfA = ntA.nodes.new("ShaderNodeBsdfPrincipled")
nmA = ntA.nodes.new("ShaderNodeNormalMap"); nmA.uv_map = uvA.uv_map
ntA.links.new(tA["normal"].outputs["Color"], nmA.inputs["Color"]); ntA.links.new(nmA.outputs["Normal"], bsdfA.inputs["Normal"])
def route(kind):
    for l in list(outA.inputs["Surface"].links): ntA.links.remove(l)
    for l in list(emis.inputs["Color"].links): ntA.links.remove(l)
    if kind == "normal":
        ntA.links.new(bsdfA.outputs["BSDF"], outA.inputs["Surface"])
    else:
        ntA.links.new(tA[kind].outputs["Color"], emis.inputs["Color"]); ntA.links.new(emis.outputs["Emission"], outA.inputs["Surface"])

# ---------------------------------------------------------------- 4. B restored material + bake targets
matB = bpy.data.materials.new("ChibiMage_Restored")
ntB = matB.node_tree; ntB.nodes.clear()
outB = ntB.nodes.new("ShaderNodeOutputMaterial"); bsdfB = ntB.nodes.new("ShaderNodeBsdfPrincipled")
ntB.links.new(bsdfB.outputs["BSDF"], outB.inputs["Surface"])
uvB = ntB.nodes.new("ShaderNodeUVMap"); uvB.uv_map = meshB.data.uv_layers[0].name
targets = {}
spec = {"base": ("ChibiMage_Restored_BaseColor", "sRGB", (1, 0, 1, 1)),   # magenta = ray miss detector
        "metal": ("ChibiMage_Restored_Metallic", "Non-Color", (0, 0, 0, 1)),
        "rough": ("ChibiMage_Restored_Roughness", "Non-Color", (0.5, 0.5, 0.5, 1)),
        "normal": ("ChibiMage_Restored_Normal", "Non-Color", (0.5, 0.5, 1, 1))}
for k, (name, cs, col) in spec.items():
    old = bpy.data.images.get(name)
    if old: bpy.data.images.remove(old)
    im = bpy.data.images.new(name, RES, RES, alpha=False, float_buffer=False)
    im.generated_color = col; im.colorspace_settings.name = cs
    targets[k] = tex(ntB, im, uvB)
ntB.links.new(targets["base"].outputs["Color"], bsdfB.inputs["Base Color"])
ntB.links.new(targets["metal"].outputs["Color"], bsdfB.inputs["Metallic"])
ntB.links.new(targets["rough"].outputs["Color"], bsdfB.inputs["Roughness"])
nmB = ntB.nodes.new("ShaderNodeNormalMap"); nmB.uv_map = uvB.uv_map
ntB.links.new(targets["normal"].outputs["Color"], nmB.inputs["Color"])
# normal link added after normal bake (avoid baking through itself)
for i in range(len(meshB.material_slots)): meshB.material_slots[i].material = matB

# ---------------------------------------------------------------- 5. bake
sc = bpy.context.scene
sc.render.engine = "CYCLES"
try:
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "METAL"; prefs.get_devices()
    for d in prefs.devices: d.use = True
    sc.cycles.device = "GPU"
except Exception as e:
    log("GPU setup failed, CPU bake:", e)
sc.cycles.samples = 16
bk = sc.render.bake
bk.use_selected_to_active = True; bk.use_cage = False
bk.cage_extrusion = CAGE_EXTRUSION; bk.max_ray_distance = MAX_RAY
bk.target = "IMAGE_TEXTURES"; bk.use_clear = False
bpy.ops.object.select_all(action="DESELECT")
meshA.select_set(True); meshB.select_set(True); bpy.context.view_layer.objects.active = meshB

def bake(kind, margin):
    route(kind)
    for n in ntB.nodes: n.select = False
    targets[kind].select = True; ntB.nodes.active = targets[kind]
    bk.margin = margin; bk.margin_type = "EXTEND"
    t = time.time()
    if kind == "normal":
        bk.normal_space = "TANGENT"
        bpy.ops.object.bake(type="NORMAL", margin=margin, use_selected_to_active=True, cage_extrusion=CAGE_EXTRUSION, max_ray_distance=MAX_RAY)
    else:
        bpy.ops.object.bake(type="EMIT", margin=margin, use_selected_to_active=True, cage_extrusion=CAGE_EXTRUSION, max_ray_distance=MAX_RAY)
    log(f"baked {kind} margin={margin} in {time.time()-t:.1f}s")

# 5a. coverage mask of B's UVs (raster, same as analysis) and ray-miss check (margin 0, magenta fill)
def uv_mask(N):
    me = meshB.data
    uv = np.empty(len(me.loops) * 2, np.float32); me.uv_layers[0].data.foreach_get("uv", uv); uv = uv.reshape(-1, 3, 2)
    m = np.zeros((N, N), bool)
    for t in uv:
        p = t * N - 0.5
        x0, y0 = np.floor(p.min(0)).astype(int); x1, y1 = np.ceil(p.max(0)).astype(int) + 1
        x0, y0 = max(x0, 0), max(y0, 0); x1, y1 = min(x1, N), min(y1, N)
        if x1 <= x0 or y1 <= y0: continue
        xs, ys = np.meshgrid(np.arange(x0, x1), np.arange(y0, y1))
        a, b, c = p; d = (b[1]-c[1])*(a[0]-c[0]) + (c[0]-b[0])*(a[1]-c[1])
        if abs(d) < 1e-12: continue
        l1 = ((b[1]-c[1])*(xs-c[0]) + (c[0]-b[0])*(ys-c[1])) / d
        l2 = ((c[1]-a[1])*(xs-c[0]) + (a[0]-c[0])*(ys-c[1])) / d
        m[y0:y1, x0:x1] |= (l1 >= 0) & (l2 >= 0) & (l1 + l2 <= 1)
    return m
bake("base", 0)
px = np.empty(RES * RES * 4, np.float32); targets["base"].image.pixels.foreach_get(px); px = px.reshape(RES, RES, 4)
mask = uv_mask(RES)
magenta = (px[..., 0] > 0.99) & (px[..., 1] < 0.01) & (px[..., 2] > 0.99)
miss = float((magenta & mask).sum() / mask.sum())
log(f"ray-miss texels inside B UV islands: {miss*100:.4f}% ({int((magenta & mask).sum())} of {int(mask.sum())})")
targets["base"].image.filepath_raw = os.path.join(INTER, "basecolor_margin0_missdetect.png"); targets["base"].image.file_format = "PNG"; targets["base"].image.save()
del px
# 5b. final bakes with margin
targets["base"].image.generated_color = (0, 0, 0, 1); targets["base"].image.source = "GENERATED"
for k in ("base", "metal", "rough", "normal"):
    bake(k, 16)
ntB.links.new(nmB.outputs["Normal"], bsdfB.inputs["Normal"])

# ---------------------------------------------------------------- 6. save textures, clean up, restore rig state
for k, node in targets.items():
    im = node.image
    im.filepath_raw = os.path.join(TEX_OUT, im.name + ".png"); im.file_format = "PNG"; im.save()
    im.source = "FILE"; im.filepath = im.filepath_raw; im.reload(); im.pack()
bpy.data.objects.remove(meshA)
for m in [matA] + [m for m in old_mats if m]:
    if m and m.users == 0: bpy.data.materials.remove(m)
for im in list(old_images) + [baseA, normA, roughA, metalA]:
    if im and im.name in bpy.data.images and im.users == 0: bpy.data.images.remove(im)
bpy.data.orphans_purge(do_recursive=True)
arm.data.pose_position = "POSE"
if orig_action:
    arm.animation_data.action = orig_action
    if orig_slot: arm.animation_data.action_slot = orig_slot
for a in bpy.data.actions: a.use_fake_user = True   # keep every clip in the .blend even when unassigned
sc.render.engine = "BLENDER_EEVEE"

after = rig_fingerprint()
diff = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
log("rig/mesh/weights/actions unchanged after restore:", not diff, "" if not diff else list(diff))
assert not diff, diff

blend = os.path.join(OUT, f"{STEM}.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend, compress=True)
log("saved", blend)
fbx = os.path.join(OUT, f"{STEM}.fbx")
bpy.ops.object.select_all(action="DESELECT")
arm.select_set(True); meshB.select_set(True); bpy.context.view_layer.objects.active = arm
# Blender's exporter names each take "<object>|<action>", which would grow a prefix on every round trip.
# Source B's takes are e.g. "Idle" (imported as "SmartRigArmature|Idle|BaseLayer"); export them under that exact name.
import io_scene_fbx.export_fbx_bin as efb
_orig_name = efb.get_blenderID_name
def take_name(a):
    n = a.name
    if n.startswith(arm.name + "|"): n = n[len(arm.name) + 1:]
    return n.rsplit("|", 1)[0] if n.count("|") else n
efb.get_blenderID_name = lambda bid: take_name(bid[1]) if isinstance(bid, tuple) and len(bid) == 2 and isinstance(bid[1], bpy.types.Action) else _orig_name(bid)
log("FBX take names:", sorted(take_name(a) for a in bpy.data.actions))
try:
  bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, object_types={"ARMATURE", "MESH"},
                         add_leaf_bones=False, bake_anim=True, bake_anim_use_all_actions=True,
                         bake_anim_use_nla_strips=False, bake_anim_force_startend_keying=True,
                         bake_anim_simplify_factor=0.0, path_mode="COPY", embed_textures=True,
                         mesh_smooth_type="FACE")
finally:
    efb.get_blenderID_name = _orig_name
log("saved", fbx)
json.dump({"before": before, "after": after, "ray_miss_fraction": miss, "cage_extrusion": CAGE_EXTRUSION,
           "max_ray_distance": MAX_RAY, "res": RES}, open(os.path.join(INTER, "restore_fingerprints.json"), "w"), indent=1)
open(os.path.join(INTER, "restore_log.txt"), "w").write("\n".join(log_lines))
