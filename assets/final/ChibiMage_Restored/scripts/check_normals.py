"""Diagnose B normals: custom corner normals vs face normals, and face-normal orientation vs outward direction."""
import bpy, sys, numpy as np
fb = sys.argv[sys.argv.index("--")+1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fb, use_anim=True)
o = next(o for o in bpy.data.objects if o.type=="MESH"); me=o.data
print("has_custom_normals", me.has_custom_normals)
fn = np.empty(len(me.polygons)*3,np.float32); me.polygons.foreach_get("normal",fn); fn=fn.reshape(-1,3)
cn = np.array([c.vector[:] for c in me.corner_normals])
li = np.empty(len(me.loops),np.int32); me.loops.foreach_get("vertex_index",li)
pl = np.repeat(np.arange(len(me.polygons)), 3)
d = (cn*fn[pl]).sum(1)
print("corner·face dot percentiles 0,1,5,50:", np.percentile(d,[0,1,5,50]).round(3))
print("fraction corners with dot<0:", (d<0).mean().round(4), " dot<0.5:", (d<0.5).mean().round(4))
