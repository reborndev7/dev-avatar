"""Blender automation: rig the chibi mage (Dev) FBX, with cloth-aware cape skinning, and export an animated GLB.

Run headless with Blender 4.2+ / 5.x:
  blender -b --factory-startup --python rig_and_animate_mages.py -- <input.fbx> <output.glb> [preview_dir]

Pipeline
  1. Import, bake the FBX's Y-up parent transform, WELD the UV-seam splits (the importer opens ~100k seam
     edges; decimating an unwelded mesh pulls those seams apart into visible cracks), then decimate.
     The run fails if the result has any open (boundary) edges.
  2. Armature from LANDMARKS (measured on this character: chibi, head ~35% of height), an `astrolabe`
     bone for the floating orb, and cloth chains: cape.B (back cape) and coat.L / coat.R (coat panels).
  3. Skinning:
       - body bones: Blender's bone-heat weights on the closed mesh;
       - arms/legs keep only geometry inside a tight capsule around the limb (cape layers behind a limb
         count as farther away), so raising an arm or striding no longer drags the cape along;
       - everything outside the body core below the shoulders blends to the cloth chains by angle around
         the body (back / left / right) and by height (anchor -> segment 1 -> segment 2);
       - the orb follows only its own bone; weights limited to 4 per vertex and normalized (glTF limit).
  4. Clips keyed as world-axis rotations converted to bone-local space (independent of bone roll), with
     secondary cape/coat motion in each clip; every bone is keyed so a clip fully defines the pose.
     One NLA track per clip -> one glTF animation per clip.
  5. GLB export (2K WebP textures, Draco) and, with preview_dir, front/side/back renders of each clip.

Heuristic rig; inspect in Blender before production use.
"""
import bpy, bmesh, os, sys, math
from mathutils import Vector, Quaternion
from mathutils.geometry import intersect_point_line

# ── Tuning knobs ─────────────────────────────────────────────────────────────
TARGET_TRIS = 75_000 if os.environ.get('PAISAA_APP') == '1' else 150_000   # app build: smaller avatar, smaller APK
WELD_DIST = 1e-5           # metres; merges the importer's UV-seam vertex splits
TEXTURE_MAX = 1024 if os.environ.get('PAISAA_APP') == '1' else 2048
FPS = 24

# Landmarks: fractions of the bounding box. x across (0 = the character's right side, as seen from the
# front), z up (0 = soles), y depth (0 = front, 1 = back of the cape hem).
# ponytail: hand-measured from front/side/back renders of chibi_mage_character.fbx; re-measure for other models.
LANDMARKS = {
    'pelvis': (0.50, 0.29, 0.37), 'spine': (0.50, 0.40, 0.37), 'chest': (0.50, 0.50, 0.37),
    'neck': (0.50, 0.605, 0.42), 'head': (0.50, 0.66, 0.48), 'head_top': (0.50, 0.98, 0.48),
    'shoulder.R': (0.25, 0.575, 0.40), 'elbow.R': (0.13, 0.47, 0.40), 'wrist.R': (0.09, 0.405, 0.40), 'hand_tip.R': (0.09, 0.33, 0.40),
    'hip.R': (0.43, 0.255, 0.39), 'knee.R': (0.415, 0.157, 0.39), 'ankle.R': (0.40, 0.075, 0.39), 'toe.R': (0.40, 0.02, 0.13),
    'astrolabe': (0.115, 0.72, 0.45), 'astrolabe_top': (0.115, 0.80, 0.45),
    # cloth chains (top -> mid -> hem)
    'cape.0': (0.50, 0.58, 0.58), 'cape.1': (0.50, 0.36, 0.72), 'cape.2': (0.50, 0.10, 0.95),
    'coat.R.0': (0.27, 0.52, 0.42), 'coat.R.1': (0.22, 0.32, 0.42), 'coat.R.2': (0.20, 0.10, 0.45),
}
ASTROLABE_BOX = ((0.0, 0.19), (0.66, 0.87))   # (x range, z range): orb vertices -> astrolabe bone

# Skinning shape (metres, scaled by height/1.9 so the numbers stay meaningful for this 1.9 m-tall model).
# Per-bone capsules: the limb keeps its weight fully inside r0 and none beyond r1. The upper arm is wide so
# the sleeve and the cape draped over the shoulder come along; forearm/hand are narrow so the coat panel the
# hands rest against stays on the body.
LIMB_R = {'upper_arm': (0.085, 0.145), 'forearm': (0.060, 0.100), 'hand': (0.045, 0.075),
          'thigh': (0.080, 0.120), 'shin': (0.070, 0.105), 'foot': (0.070, 0.100)}
BEHIND_PENALTY = 2.2       # cape behind a limb counts as this many times farther away
INWARD_PENALTY = 1.8       # forearm/hand: geometry on the body side (the coat) counts as farther away
TORSO_R = (0.150, 0.095)   # torso core ellipse (x, y radii, metres): inside = pure body
TORSO_FADE = 1.45          # ...becoming pure cloth at this multiple of the ellipse
CLOTH_TOP = 0.585          # z fraction: no cloth weights above this (collar stays on chest/neck)
CLOTH_FADE = 0.06          # z fraction over which cloth weights fade in below CLOTH_TOP


def args():
    a = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    if len(a) < 2:
        raise SystemExit('usage: blender -b --python rig_and_animate_mages.py -- <input.fbx> <output.glb> [preview_dir]')
    return a[0], a[1], (a[2] if len(a) > 2 else None)


def select_only(objs, active=None):
    bpy.ops.object.select_all(action='DESELECT')
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active or objs[0]


def edge_report(mesh, label):
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    open_edges = sum(1 for e in bm.edges if e.is_boundary)
    bad = sum(1 for e in bm.edges if not e.is_manifold)
    print(f'{label}: {len(bm.faces)} faces, {open_edges} open edges, {bad} non-manifold edges')
    bm.free()
    return open_edges


def import_mesh(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=path)
    meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH']
    if not meshes:
        raise RuntimeError('No mesh objects found in ' + path)
    # The FBX parents the mesh to an empty carrying the Y-up -> Z-up rotation: keep it when unparenting.
    select_only(meshes)
    bpy.ops.object.parent_clear(type='CLEAR_KEEP_TRANSFORM')
    for o in list(bpy.context.scene.objects):
        if o.type != 'MESH':
            bpy.data.objects.remove(o, do_unlink=True)
    select_only(meshes)
    if len(meshes) > 1:
        bpy.ops.object.join()
    mesh = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    mesh.name = 'Dev'
    return mesh


def weld_and_decimate(mesh):
    edge_report(mesh, 'imported')
    bm = bmesh.new()
    bm.from_mesh(mesh.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=WELD_DIST)   # UVs live on loops, so seams survive
    bm.to_mesh(mesh.data)
    bm.free()
    edge_report(mesh, 'welded')
    tris = sum(len(p.vertices) - 2 for p in mesh.data.polygons)
    if tris > TARGET_TRIS:
        mod = mesh.modifiers.new('decimate', 'DECIMATE')
        mod.ratio = TARGET_TRIS / tris
        mod.use_collapse_triangulate = True
        select_only([mesh])
        bpy.ops.object.modifier_apply(modifier=mod.name)
    if edge_report(mesh, 'decimated'):
        raise RuntimeError('Mesh has open edges after decimation')
    for p in mesh.data.polygons:
        p.use_smooth = True


def bounds(obj):
    pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    mn = Vector([min(p[i] for p in pts) for i in range(3)])
    mx = Vector([max(p[i] for p in pts) for i in range(3)])
    return mn, mx


BODY_BONES = ['pelvis', 'spine', 'chest', 'neck', 'head'] + [f'{b}.{s}' for s in 'LR' for b in
             ('upper_arm', 'forearm', 'hand', 'thigh', 'shin', 'foot')]
CLOTH_CHAINS = {'B': ('cape.B.1', 'cape.B.2'), 'L': ('coat.L.1', 'coat.L.2'), 'R': ('coat.R.1', 'coat.R.2')}


def make_rig(mesh):
    mn, mx = bounds(mesh)
    size = mx - mn

    def L(key, mirror=False):
        fx, fz, fy = LANDMARKS[key]
        return Vector((mn.x + (1 - fx if mirror else fx) * size.x, mn.y + fy * size.y, mn.z + fz * size.z))

    arm_data = bpy.data.armatures.new('Dev_Armature')
    rig = bpy.data.objects.new('Dev_Rig', arm_data)
    bpy.context.collection.objects.link(rig)
    select_only([rig])
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm_data.edit_bones

    def bone(name, head, tail, parent=None, deform=True, connect=False):
        b = eb.new(name)
        b.head, b.tail = head, tail
        if parent:
            b.parent = eb[parent]
            b.use_connect = connect
        b.use_deform = deform

    floor = Vector((L('pelvis').x, L('pelvis').y, mn.z))
    bone('root', floor, floor + Vector((0, 0, size.z * 0.08)), deform=False)
    bone('pelvis', L('pelvis'), L('spine'), 'root')
    bone('spine', L('spine'), L('chest'), 'pelvis', connect=True)
    bone('chest', L('chest'), L('neck'), 'spine', connect=True)
    bone('neck', L('neck'), L('head'), 'chest', connect=True)
    bone('head', L('head'), L('head_top'), 'neck', connect=True)
    bone('astrolabe', L('astrolabe'), L('astrolabe_top'), 'head')
    for side, mirror in (('R', False), ('L', True)):
        bone('upper_arm.' + side, L('shoulder.R', mirror), L('elbow.R', mirror), 'chest')
        bone('forearm.' + side, L('elbow.R', mirror), L('wrist.R', mirror), 'upper_arm.' + side, connect=True)
        bone('hand.' + side, L('wrist.R', mirror), L('hand_tip.R', mirror), 'forearm.' + side, connect=True)
        bone('thigh.' + side, L('hip.R', mirror), L('knee.R', mirror), 'pelvis')
        bone('shin.' + side, L('knee.R', mirror), L('ankle.R', mirror), 'thigh.' + side, connect=True)
        bone('foot.' + side, L('ankle.R', mirror), L('toe.R', mirror), 'shin.' + side, connect=True)
        bone(f'coat.{side}.1', L('coat.R.0', mirror), L('coat.R.1', mirror), 'pelvis')
        bone(f'coat.{side}.2', L('coat.R.1', mirror), L('coat.R.2', mirror), f'coat.{side}.1', connect=True)
    bone('cape.B.1', L('cape.0'), L('cape.1'), 'chest')
    bone('cape.B.2', L('cape.1'), L('cape.2'), 'cape.B.1', connect=True)
    bpy.ops.armature.select_all(action='SELECT')
    bpy.ops.armature.calculate_roll(type='GLOBAL_POS_Y')
    bpy.ops.object.mode_set(mode='OBJECT')
    return rig, mn, size


def smoothstep(a, b, x):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def skin(mesh, rig, mn, size):
    unit = size.z / 1.9
    bones = rig.data.bones
    cloth_bones = [b for chain in CLOTH_CHAINS.values() for b in chain]

    # 1) Bone-heat weights for the body only (cloth chains are assigned procedurally below).
    for b in cloth_bones + ['astrolabe']:
        bones[b].use_deform = False
    select_only([mesh, rig], active=rig)
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    for b in cloth_bones + ['astrolabe']:
        bones[b].use_deform = True
    for name in cloth_bones + ['astrolabe']:
        if name not in mesh.vertex_groups:
            mesh.vertex_groups.new(name=name)
    missing = [b for b in BODY_BONES if b not in mesh.vertex_groups]
    if missing:
        raise RuntimeError(f'Bone heat produced no weights for {missing}')

    groups = {g.index: g.name for g in mesh.vertex_groups}
    vg = mesh.vertex_groups
    seg = {n: (bones[n].head_local.copy(), bones[n].tail_local.copy()) for n in bones.keys()}

    def limb_keep(p, names):
        """How much a limb chain may keep at p: 1 inside its bones' capsules, fading to 0 outside."""
        best = 0.0
        for n in names:
            a, b = seg[n]
            q, t = intersect_point_line(p, a, b)
            q = a if t < 0 else b if t > 1 else q
            d = p - q
            if d.y > 0:
                d.y *= BEHIND_PENALTY
            kind = n.split('.')[0]
            if kind in ('forearm', 'hand') and d.x * (q.x - axis_x) < 0:
                d.x *= INWARD_PENALTY
            r0, r1 = LIMB_R[kind]
            best = max(best, 1 - smoothstep(r0 * unit, r1 * unit, d.length))
        return best

    arms = {s: [f'upper_arm.{s}', f'forearm.{s}', f'hand.{s}'] for s in 'LR'}
    legs = {s: [f'thigh.{s}', f'shin.{s}', f'foot.{s}'] for s in 'LR'}
    axis_x, axis_y = mn.x + 0.5 * size.x, mn.y + LANDMARKS['pelvis'][2] * size.y
    z_top = mn.z + CLOTH_TOP * size.z
    z_hem = mn.z + LANDMARKS['cape.2'][1] * size.z
    z_mid = mn.z + LANDMARKS['cape.1'][1] * size.z
    rx0, ry0 = TORSO_R

    for v in mesh.data.vertices:
        p = v.co
        w = {groups[g.group]: g.weight for g in v.groups if g.weight > 0}
        # Limb ownership: how much each limb may keep (1 inside its capsule, 0 outside).
        keep = {}
        for s in 'LR':
            keep[('arm', s)] = limb_keep(p, arms[s])
            keep[('leg', s)] = limb_keep(p, legs[s])
        freed = 0.0
        for name in list(w):
            for (kind, s), k in keep.items():
                if name in (arms[s] if kind == 'arm' else legs[s]):
                    freed += w[name] * (1 - k)
                    w[name] *= k
        # Clothness: outside the torso core ellipse, below the shoulders, not inside any limb.
        ex, ey = (p.x - axis_x), (p.y - axis_y)
        radial = smoothstep(1.0, TORSO_FADE, math.sqrt((ex / (rx0 * unit)) ** 2 + (ey / (ry0 * unit)) ** 2))
        vertical = smoothstep(z_top, z_top - CLOTH_FADE * size.z, p.z)
        limb_hold = max(keep.values())
        cloth = radial * vertical * (1 - limb_hold)
        # Freed limb weight that isn't cloth goes to the torso part at this height.
        body = 'chest' if p.z > mn.z + LANDMARKS['chest'][1] * size.z else 'spine' if p.z > mn.z + LANDMARKS['spine'][1] * size.z else 'pelvis'
        if sum(w.values()) + freed <= 0:
            freed = 1.0                               # bone heat left it unweighted: hand it to the torso
        w[body] = w.get(body, 0) + freed
        w = {k: x * (1 - cloth) for k, x in w.items()}
        if cloth > 0:
            # Around the body: back -> cape, sides/front -> coat panels.
            ang = math.atan2(ex, ey)                  # 0 = straight back, +90deg = character's left
            sector = {'B': max(0.0, math.cos(ang)) ** 1.5, 'L': max(0.0, math.sin(ang)), 'R': max(0.0, -math.sin(ang))}
            ssum = sum(sector.values()) or 1.0
            t = min(1.0, max(0.0, (z_top - p.z) / (z_top - z_hem)))     # 0 at shoulders, 1 at hem
            tm = (z_top - z_mid) / (z_top - z_hem)
            nodes = [(0.0, None), (tm, 0), (1.0, 1)]                       # anchor, seg 1, seg 2
            for side, frac in sector.items():
                if frac <= 0:
                    continue
                share = cloth * frac / ssum
                for (t0, i0), (t1, i1) in zip(nodes, nodes[1:]):
                    if t0 <= t <= t1:
                        u = (t - t0) / (t1 - t0)
                        for i, f in ((i0, 1 - u), (i1, u)):
                            name = body if i is None else CLOTH_CHAINS[side][i]
                            w[name] = w.get(name, 0) + share * f
                        break
        # write back
        for g in list(v.groups):
            vg[groups[g.group]].remove([v.index])
        for name, x in w.items():
            if x > 1e-4:
                vg[name].add([v.index], x, 'REPLACE')

    # Orb follows only its own bone.
    (x0, x1), (z0, z1) = ASTROLABE_BOX
    orb = [v.index for v in mesh.data.vertices
           if x0 <= (v.co.x - mn.x) / size.x <= x1 and z0 <= (v.co.z - mn.z) / size.z <= z1]
    for g in mesh.vertex_groups:
        g.remove(orb)
    vg['astrolabe'].add(orb, 1.0, 'REPLACE')
    print('ORB verts', len(orb))

    select_only([mesh])
    bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
    bpy.ops.object.vertex_group_smooth(group_select_mode='ALL', factor=0.5, repeat=6)
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    # Re-pin the orb after smoothing bled neighbours into it.
    for g in mesh.vertex_groups:
        g.remove(orb)
    vg['astrolabe'].add(orb, 1.0, 'REPLACE')
    if not any(m.type == 'ARMATURE' for m in mesh.modifiers):
        mod = mesh.modifiers.new('Armature', 'ARMATURE')
        mod.object = rig


# ── Animation ────────────────────────────────────────────────────────────────
# World axes: +X = character's left, -Y = forward (faces -Y), +Z = up.
X, Y, Z = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))


def local_quat(rig, bone_name, turns):
    rest = rig.data.bones[bone_name].matrix_local.to_3x3()
    q = Quaternion()
    for axis, deg in turns:
        q = Quaternion((rest.inverted() @ axis).normalized(), math.radians(deg)) @ q
    return q


def raise_arm(side, deg):          # lift an arm out to the side (positive = up)
    return [(Y, -deg if side == 'L' else deg)]


def swing(deg):                    # limbs: positive = forward
    return [(X, -deg)]


def flare(deg):                    # hanging cloth: positive = backward
    return [(X, deg)]


def out(side, deg):                # hanging cloth: positive = away from the body sideways
    return [(Y, -deg if side == 'L' else deg)]


def new_clip(rig, name, keys, frame_end):
    """keys: {frame: {bone: [(axis, deg), ...]}}. Every bone gets a neutral key at 1 and frame_end."""
    rig.animation_data_create()
    rig.animation_data.action = None
    bpy.context.scene.frame_set(1)
    for pb in rig.pose.bones:
        pb.rotation_mode = 'QUATERNION'
        pb.rotation_quaternion = Quaternion()
        for f in (1, frame_end):
            pb.keyframe_insert('rotation_quaternion', frame=f, group=pb.name)
    for frame, pose in sorted(keys.items()):
        for b, turns in pose.items():
            pb = rig.pose.bones[b]
            pb.rotation_quaternion = local_quat(rig, b, turns)
            pb.keyframe_insert('rotation_quaternion', frame=frame, group=b)
    act = rig.animation_data.action
    act.name = name
    act.use_fake_user = True
    return act


def merge(*poses):
    out_ = {}
    for p in poses:
        for b, t in p.items():
            out_[b] = out_.get(b, []) + t
    return out_


def animate(rig):
    clips = {}
    # Cloth idles hang slightly back and breathe a little, lagging the chest.
    clips['idle'] = new_clip(rig, 'idle', {
        12: {'cape.B.1': flare(1.5), 'cape.B.2': flare(1)},
        24: {'chest': [(X, 2.5)], 'head': [(Z, 4), (X, -2)], 'astrolabe': [(Z, 180)], 'cape.B.1': flare(3), 'cape.B.2': flare(2.5)},
        36: {'cape.B.1': flare(1.5), 'cape.B.2': flare(3)},
        48: {'astrolabe': [(Z, 359)]},
    }, 48)
    # Friendly hello for the app's login screen: hand comes up in front of the chest and waves, so the
    # cape (draped behind the arm) isn't pulled.
    clips['greet'] = new_clip(rig, 'greet', {
        8: {'upper_arm.R': swing(35) + raise_arm('R', 15), 'forearm.R': swing(80), 'head': [(Z, -6), (X, 4)], 'cape.B.1': flare(1.5)},
        12: {'hand.R': raise_arm('R', 22)}, 16: {'hand.R': raise_arm('R', -18)},
        20: {'hand.R': raise_arm('R', 22)}, 24: {'hand.R': raise_arm('R', -18)},
        28: {'upper_arm.R': swing(35) + raise_arm('R', 15), 'forearm.R': swing(80), 'head': [(Z, -6), (X, 4)], 'cape.B.2': flare(2)},
    }, 40)
    clips['wave'] = new_clip(rig, 'wave', {
        # elbow out to the side, forearm up, hand waving: reads clearly without hauling the cape overhead
        8: {'upper_arm.R': raise_arm('R', 70), 'forearm.R': raise_arm('R', 80), 'cape.B.1': flare(2)},
        12: {'hand.R': raise_arm('R', 20)}, 16: {'hand.R': raise_arm('R', -20)},
        20: {'hand.R': raise_arm('R', 20)},
        24: {'hand.R': raise_arm('R', -20), 'upper_arm.R': raise_arm('R', 70), 'forearm.R': raise_arm('R', 80), 'cape.B.1': flare(2)},
    }, 32)
    clips['stretch'] = new_clip(rig, 'stretch', {
        12: {'upper_arm.L': swing(70) + raise_arm('L', 25), 'upper_arm.R': swing(70) + raise_arm('R', 25),
             'chest': [(X, -6)], 'cape.B.1': flare(4), 'cape.B.2': flare(2)},
        20: {'upper_arm.L': swing(95) + raise_arm('L', 30), 'upper_arm.R': swing(95) + raise_arm('R', 30),
             'forearm.L': swing(20), 'forearm.R': swing(20), 'chest': [(X, -10)], 'head': [(X, -10)],
             'cape.B.1': flare(7), 'cape.B.2': flare(5)},
        26: {'cape.B.1': flare(3), 'cape.B.2': flare(6)},     # hem settles after the body
    }, 32)
    clips['yawn'] = new_clip(rig, 'yawn', {
        8: {'head': [(X, -14)], 'upper_arm.R': swing(40), 'forearm.R': swing(75), 'cape.B.1': flare(2)},
        18: {'head': [(X, -18)], 'upper_arm.R': swing(45), 'forearm.R': swing(85), 'cape.B.1': flare(3), 'cape.B.2': flare(2)},
    }, 28)

    def stride(d, lag):
        # Legs/arms swing; the cape streams back and flutters a beat behind; coat panels follow the
        # thighs at half amplitude and a little late.
        return {
            'thigh.L': swing(d), 'thigh.R': swing(-d),
            'shin.L': swing(-abs(d) * 0.8 if d < 0 else 0), 'shin.R': swing(-abs(d) * 0.8 if d > 0 else 0),
            'upper_arm.L': swing(-d * 0.8), 'upper_arm.R': swing(d * 0.8), 'chest': [(X, 5)],
            'cape.B.1': flare(14 + lag * 4), 'cape.B.2': flare(10 - lag * 6),
            'coat.L.1': swing(lag * d * 0.45), 'coat.R.1': swing(-lag * d * 0.45),
            'coat.L.2': swing(lag * d * 0.25), 'coat.R.2': swing(-lag * d * 0.25),
        }
    clips['jog'] = new_clip(rig, 'jog', {4: stride(28, 1), 7: {'cape.B.2': flare(16)}, 10: stride(-28, 1),
                                         13: {'cape.B.2': flare(16)}, 16: stride(28, 1)}, 16)

    def bop(up):
        sway = 1 if up else -1
        return {'upper_arm.L': raise_arm('L', 65 if up else 25), 'upper_arm.R': raise_arm('R', 25 if up else 65),
                'forearm.L': raise_arm('L', 35 if up else 0), 'forearm.R': raise_arm('R', 0 if up else 35),
                'chest': [(Y, 6 * sway)], 'head': [(Y, -8 * sway)], 'pelvis': [(Y, -4 * sway)],
                # cloth swings opposite to the hips (it lags), outer panel flares out
                'cape.B.1': [(Y, 5 * sway)] + flare(3), 'cape.B.2': [(Y, 7 * sway)] + flare(2),
                'coat.L.1': out('L', 6 if up else 1), 'coat.R.1': out('R', 1 if up else 6)}
    clips['dance'] = new_clip(rig, 'dance', {6: bop(True), 12: bop(False), 18: bop(True), 24: bop(False), 30: bop(True)}, 36)

    rig.animation_data.action = None
    for name, act in clips.items():
        track = rig.animation_data.nla_tracks.new()
        track.name = name
        strip = track.strips.new(name, 1, act)
        if hasattr(strip, 'action_slot') and getattr(act, 'slots', None):
            strip.action_slot = act.slots[0]
        strip.extrapolation = 'NOTHING'
    return clips


def shrink_textures():
    for img in bpy.data.images:
        if max(img.size) > TEXTURE_MAX:
            s = TEXTURE_MAX / max(img.size)
            img.scale(int(img.size[0] * s), int(img.size[1] * s))


def export(rig, mesh, out_path):
    select_only([rig, mesh], active=rig)
    # PAISAA_APP=1: JPEG textures and no Draco, for the Android app's Filament renderer.
    app = os.environ.get('PAISAA_APP') == '1'
    opts = dict(filepath=out_path, export_format='GLB', use_selection=True, export_animations=True,
                export_skins=True, export_image_format='JPEG' if app else 'WEBP', export_draco_mesh_compression_enable=not app)
    try:
        bpy.ops.export_scene.gltf(**opts, export_animation_mode='NLA_TRACKS')
    except TypeError:
        bpy.ops.export_scene.gltf(**opts, export_nla_strips=True)
    print('EXPORTED', out_path, os.path.getsize(out_path))


def previews(rig, mesh, clips, out_dir):
    """Front, side and back renders of each clip at its key frame, to check limb and cape deformation."""
    os.makedirs(out_dir, exist_ok=True)
    mn, mx = bounds(mesh)
    h = mx.z - mn.z
    c = (mn + mx) / 2
    cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
    bpy.context.scene.collection.objects.link(cam)
    cam.data.type = 'ORTHO'
    cam.data.ortho_scale = h * 1.4
    sc = bpy.context.scene
    sc.camera = cam
    sc.render.engine = 'BLENDER_WORKBENCH'
    sc.display.shading.color_type = 'TEXTURE'
    sc.render.resolution_x = sc.render.resolution_y = 480
    views = {'front': ((c.x, mn.y - 5 * h, c.z + h * 0.08), (math.pi / 2, 0, 0)),
             'side': ((mx.x + 5 * h, c.y, c.z + h * 0.08), (math.pi / 2, 0, math.pi / 2)),
             'back': ((c.x, mx.y + 5 * h, c.z + h * 0.08), (math.pi / 2, 0, math.pi))}
    frames = {'idle': 24, 'greet': 16, 'wave': 16, 'stretch': 20, 'yawn': 18, 'jog': 4, 'dance': 6}
    for track in rig.animation_data.nla_tracks:
        track.mute = True
    for name, act in clips.items():
        rig.animation_data.action = act
        if hasattr(rig.animation_data, 'action_slot') and getattr(act, 'slots', None):
            rig.animation_data.action_slot = act.slots[0]
        sc.frame_set(frames.get(name, 1))
        for view, (loc, rot) in views.items():
            cam.location, cam.rotation_euler = loc, rot
            sc.render.filepath = os.path.join(out_dir, f'{name}_{view}.png')
            bpy.ops.render.render(write_still=True)
    rig.animation_data.action = None
    for track in rig.animation_data.nla_tracks:
        track.mute = False
    bpy.data.objects.remove(cam, do_unlink=True)


def main():
    src, out_path, preview_dir = args()
    bpy.context.scene.render.fps = FPS
    mesh = import_mesh(src)
    weld_and_decimate(mesh)
    rig, mn, size = make_rig(mesh)
    skin(mesh, rig, mn, size)
    clips = animate(rig)
    shrink_textures()
    if preview_dir:
        previews(rig, mesh, clips, preview_dir)
    export(rig, mesh, out_path)
    print('DONE')


main()
