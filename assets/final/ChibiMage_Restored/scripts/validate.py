"""Validate restored character against Source A.

Blender -b --factory-startup --python validate.py -- <restored.blend> <restored.fbx> <fbx_A> <align.json> <out_dir>

1. Open restored .blend, import Source A, align it (same transform used for baking), render both with
   identical camera/lights (rest pose), compute pixel-difference metrics, compose side-by-side images.
2. Render restored character in poses from several animation clips.
3. Re-import the exported FBX in a clean scene: check bones/actions/mesh/textures and render it too.
"""
import bpy, sys, os, json, math
import numpy as np
from mathutils import Vector, Matrix

BLEND, FBX_R, FBX_A, ALIGN, OUT = sys.argv[sys.argv.index("--") + 1:]
os.makedirs(OUT, exist_ok=True)
W, H = 900, 1100
report = {}

def setup(center, height):
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE"
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, H, 100
    sc.render.film_transparent = True
    sc.view_settings.view_transform = "Standard"
    w = bpy.data.worlds.new("ValWorld"); sc.world = w
    bg = w.node_tree.nodes.get("Background") or w.node_tree.nodes.new("ShaderNodeBackground")
    bg.inputs[0].default_value = (0.55, 0.55, 0.58, 1); bg.inputs[1].default_value = 1.0
    cam = bpy.data.objects.new("ValCam", bpy.data.cameras.new("ValCam")); sc.collection.objects.link(cam); sc.camera = cam
    cam.data.type = "ORTHO"
    sun = bpy.data.objects.new("ValSun", bpy.data.lights.new("ValSun", "SUN")); sc.collection.objects.link(sun)
    sun.data.energy = 2.5
    return cam, sun

VIEWS = {  # name: (yaw deg, z fraction of height for center, ortho scale fraction)
    "front": (0, 0.5, 1.1), "back": (180, 0.5, 1.1), "left": (90, 0.5, 1.1), "right": (-90, 0.5, 1.1),
    "front34": (35, 0.5, 1.1), "face": (0, 0.74, 0.36), "torso_hands": (0, 0.45, 0.6), "orb_accessory": (20, 0.62, 0.4),
}
def place(cam, sun, lo, hi, view):
    yaw, zf, of = VIEWS[view]
    ctr = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z + (hi.z - lo.z) * zf))
    a = math.radians(yaw)
    if view == "orb_accessory": ctr.x = lo.x + (hi.x - lo.x) * 0.15
    cam.data.ortho_scale = (hi.z - lo.z) * of
    cam.location = ctr + Vector((math.sin(a) * 6, -math.cos(a) * 6, 0)); cam.rotation_euler = (math.radians(90), 0, a)
    sun.rotation_euler = (math.radians(45), 0, a + math.radians(25))

def render(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(path, check_existing=False)
    px = np.empty(W * H * 4, np.float32); im.pixels.foreach_get(px); bpy.data.images.remove(im)
    return px.reshape(H, W, 4)

def save_rgba(arr, path):
    h, w = arr.shape[:2]
    im = bpy.data.images.new(os.path.basename(path), w, h, alpha=True)
    im.pixels.foreach_set(arr.astype(np.float32).ravel()); im.filepath_raw = path; im.file_format = "PNG"; im.save()
    bpy.data.images.remove(im)

def over_bg(a, col=(0.55, 0.55, 0.58)):
    out = a.copy(); al = a[..., 3:4]
    out[..., :3] = a[..., :3] * al + np.array(col) * (1 - al); out[..., 3] = 1; return out

def bbox(objs):
    pts = []
    dg = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        oe = o.evaluated_get(dg); me = oe.to_mesh()
        co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
        mw = np.array(o.matrix_world); pts.append(co @ mw[:3, :3].T + mw[:3, 3]); oe.to_mesh_clear()
    p = np.concatenate(pts); return Vector(p.min(0)), Vector(p.max(0))

def rig_summary():
    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    mesh = next(o for o in bpy.data.objects if o.type == "MESH")
    mats = []
    for s in mesh.material_slots:
        m = s.material
        imgs = [(n.image.name, list(n.image.size), n.image.colorspace_settings.name, [l.to_socket.name for l in n.outputs[0].links])
                for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.image]
        mats.append({"material": m.name, "images": imgs})
    return {"armature": arm.name, "bones": len(arm.data.bones), "mesh": mesh.name, "verts": len(mesh.data.vertices),
            "polys": len(mesh.data.polygons), "vertex_groups": len(mesh.vertex_groups),
            "armature_modifier": [m.object.name for m in mesh.modifiers if m.type == "ARMATURE"],
            "actions": {a.name: [round(x, 1) for x in a.frame_range] for a in bpy.data.actions},
            "fps": bpy.context.scene.render.fps, "materials": mats}

# ============================================================ 1. restored blend vs Source A
bpy.ops.wm.open_mainfile(filepath=BLEND)
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
meshR = next(o for o in bpy.data.objects if o.type == "MESH")
report["blend"] = rig_summary()
fps = bpy.context.scene.render.fps
pre = set(bpy.data.objects)
bpy.ops.import_scene.fbx(filepath=FBX_A)
bpy.context.scene.render.fps = fps
newA = [o for o in bpy.data.objects if o not in pre]
meshA = next(o for o in newA if o.type == "MESH")
al = json.load(open(ALIGN))
M = Matrix.Translation(al["t"]) @ Matrix.Diagonal((al["scale"],) * 3 + (1.0,)) @ Matrix(al["R"]).to_4x4()
wm = meshA.matrix_world.copy(); meshA.parent = None; meshA.matrix_world = M @ wm
for o in newA:
    if o is not meshA: bpy.data.objects.remove(o)
arm.data.pose_position = "REST"
lo, hi = bbox([meshR])
cam, sun = setup((lo + hi) / 2, hi.z - lo.z)
metrics = {}
for view in VIEWS:
    place(cam, sun, lo, hi, view)
    meshA.hide_render, meshR.hide_render = False, True
    a = render(os.path.join(OUT, f"_A_{view}.png"))
    meshA.hide_render, meshR.hide_render = True, False
    r = render(os.path.join(OUT, f"_R_{view}.png"))
    both = (a[..., 3] > 0.5) & (r[..., 3] > 0.5); either = (a[..., 3] > 0.5) | (r[..., 3] > 0.5)
    d = np.abs(a[..., :3] - r[..., :3]).mean(-1)[both] * 255
    metrics[view] = {"silhouette_IoU": round(float(both.sum() / max(1, either.sum())), 4),
                     "mean_abs_rgb_diff_0_255": round(float(d.mean()), 2), "median_diff": round(float(np.median(d)), 2),
                     "pct_pixels_diff_gt_40": round(float((d > 40).mean() * 100), 2)}
    heat = np.zeros_like(a); dd = np.abs(a[..., :3] - r[..., :3]).mean(-1)
    heat[..., 0] = np.clip(dd * 3, 0, 1); heat[..., 1] = np.clip(1 - dd * 3, 0, 1) * both; heat[..., 3] = either
    save_rgba(np.concatenate([over_bg(a), over_bg(r), over_bg(heat, (0, 0, 0))], 1), os.path.join(OUT, f"compare_{view}.png"))
    for f in (f"_A_{view}.png", f"_R_{view}.png"): os.remove(os.path.join(OUT, f))
report["comparison_rest_pose"] = metrics
bpy.data.objects.remove(meshA)

# ============================================================ 2. animation poses
arm.data.pose_position = "POSE"
pick = [n for n in ("Idle", "Casual_Walk", "Running", "Triple_Combo_Attack", "Boom_Dance", "Dead")]
acts = [a for p in pick for a in bpy.data.actions if f"|{p}|" in a.name]
tiles = []; anim = {}
place(cam, sun, lo - Vector((0.3, 0.3, 0)), hi + Vector((0.3, 0.3, 0.05)), "front34")
for act in acts:
    arm.animation_data.action = act
    if act.slots: arm.animation_data.action_slot = act.slots[0]
    f0, f1 = act.frame_range
    fr = int(f0 + (f1 - f0) * 0.4)
    bpy.context.scene.frame_set(fr)
    dg = bpy.context.evaluated_depsgraph_get()
    hips = arm.pose.bones.get("mixamorig:Hips")
    rest_hips = arm.data.bones["mixamorig:Hips"].head_local
    lo2, hi2 = bbox([meshR])
    anim[act.name] = {"frame": fr, "range": [f0, f1], "posed_bbox_h": round(hi2.z - lo2.z, 3),
                      "hips_moved_from_rest_m": round((hips.head - rest_hips).length, 3) if hips else None}
    tiles.append(over_bg(render(os.path.join(OUT, "_anim.png"))))
os.remove(os.path.join(OUT, "_anim.png"))
save_rgba(np.concatenate(tiles, 1), os.path.join(OUT, "animation_poses.png"))
report["animation_check"] = anim

# ============================================================ 3. FBX re-import
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=FBX_R, use_anim=True)
report["fbx_reimport"] = rig_summary()
armF = next(o for o in bpy.data.objects if o.type == "ARMATURE"); armF.data.pose_position = "REST"
meshF = next(o for o in bpy.data.objects if o.type == "MESH")
loF, hiF = bbox([meshF])
cam, sun = setup((loF + hiF) / 2, hiF.z - loF.z)
place(cam, sun, loF, hiF, "front")
f = render(os.path.join(OUT, "_F.png")); os.remove(os.path.join(OUT, "_F.png"))
save_rgba(over_bg(f), os.path.join(OUT, "fbx_reimport_front.png"))
report["fbx_reimport"]["bbox"] = [list(loF), list(hiF)]
# clip-name check: source take "Idle" imports as "SmartRigArmature|Idle|BaseLayer"; our FBX take "Idle" imports as "SmartRigArmature|Idle"
def take(n, arm="SmartRigArmature"):
    n = n[len(arm) + 1:] if n.startswith(arm + "|") else n
    return n.rsplit("|", 1)[0] if n.count("|") else n
bt = {take(k): v for k, v in report["blend"]["actions"].items()}
ft = {take(k): v for k, v in report["fbx_reimport"]["actions"].items()}
report["fbx_clip_names_and_ranges_match_source"] = bt == ft
report["fbx_take_names"] = sorted(ft)
json.dump(report, open(os.path.join(OUT, "validation_report.json"), "w"), indent=1, default=str)
print(json.dumps(report, indent=1, default=str))
