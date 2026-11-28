"""Export the restored rigged character to a web GLB for the Dev avatar app.
Blender -b --factory-startup --python export_glb.py -- <restored.blend> <out.glb> [tex_size]
Opens the .blend read-only (never saved). Clips are renamed "SmartRigArmature|Idle|BaseLayer" -> "Idle"
and textures are downscaled to tex_size (default 2048) for the export only."""
import bpy, sys, json
blend, out, *rest = sys.argv[sys.argv.index("--") + 1:]
size = int(rest[0]) if rest else 2048
bpy.ops.wm.open_mainfile(filepath=blend)
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
for a in bpy.data.actions:
    n = a.name[len(arm.name) + 1:] if a.name.startswith(arm.name + "|") else a.name
    a.name = n.rsplit("|", 1)[0] if "|" in n else n
for im in bpy.data.images:
    if im.size[0] > size: im.scale(size, size)
arm.data.pose_position = "POSE"
arm.animation_data.action = None  # no active clip: GLB rest pose = bind pose
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_image_format="WEBP", export_image_quality=90,
                          export_animations=True, export_animation_mode="ACTIONS", export_force_sampling=True,
                          export_optimize_animation_size=True, export_def_bones=False, export_skins=True,
                          export_yup=True, export_apply=False)
print("CLIPS", json.dumps(sorted(a.name for a in bpy.data.actions)))
