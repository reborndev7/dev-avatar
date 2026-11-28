"""Diagnostic preview: import FBX, put armature in REST, render front/back/side + UV layout.
Blender -b --factory-startup --python preview.py -- <fbx> <out_prefix>"""
import bpy, sys, math
from mathutils import Vector
fbx, prefix = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fbx, use_anim=True)
sc = bpy.context.scene
for o in sc.objects:
    if o.type == "ARMATURE": o.data.pose_position = "REST"
meshes = [o for o in sc.objects if o.type == "MESH"]
dg = bpy.context.evaluated_depsgraph_get()
pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
lo = Vector([min(p[i] for p in pts) for i in range(3)]); hi = Vector([max(p[i] for p in pts) for i in range(3)])
ctr = (lo + hi) / 2; h = hi.z - lo.z
sc.render.engine = "BLENDER_EEVEE"
sc.render.resolution_x, sc.render.resolution_y = 800, 1000
sc.view_settings.view_transform = "Standard"
w = bpy.data.worlds.new("W"); sc.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.6, 0.6, 0.6, 1); w.node_tree.nodes["Background"].inputs[1].default_value = 1.0
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam")); sc.collection.objects.link(cam); sc.camera = cam
cam.data.type = "ORTHO"; cam.data.ortho_scale = h * 1.1
sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN")); sc.collection.objects.link(sun)
sun.data.energy = 2.0
for name, ang in (("front", 0), ("back", 180), ("side", 90)):
    a = math.radians(ang)
    cam.location = ctr + Vector((math.sin(a) * 5, -math.cos(a) * 5, 0))
    cam.rotation_euler = (math.radians(90), 0, a)
    sun.rotation_euler = (math.radians(50), 0, a + math.radians(20))
    sc.render.filepath = f"{prefix}_{name}.png"; bpy.ops.render.render(write_still=True)
# face close-up
cam.data.ortho_scale = h * 0.4
cam.location = Vector((ctr.x, ctr.y - 5, lo.z + h * 0.72)); cam.rotation_euler = (math.radians(90), 0, 0)
sun.rotation_euler = (math.radians(50), 0, math.radians(20))
sc.render.filepath = f"{prefix}_face.png"; bpy.ops.render.render(write_still=True)
# UV layout export
o = meshes[0]; bpy.context.view_layer.objects.active = o; o.select_set(True)
bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.export_layout(filepath=f"{prefix}_uv.png", size=(1024, 1024), opacity=0.0, export_all=True)
bpy.ops.object.mode_set(mode="OBJECT")
