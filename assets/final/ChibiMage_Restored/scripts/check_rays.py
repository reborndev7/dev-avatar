"""Per-face exact distances B->A (aligned), via BVH nearest + ray along -normal from +ext offset."""
import bpy, sys, json, numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
fa, fb, al = sys.argv[sys.argv.index("--")+1:]
al = json.load(open(al))
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fb, use_anim=True)
arm = next(o for o in bpy.data.objects if o.type=="ARMATURE"); arm.data.pose_position="REST"
B = next(o for o in bpy.data.objects if o.type=="MESH")
pre=set(bpy.data.objects); bpy.ops.import_scene.fbx(filepath=fa)
A = next(o for o in bpy.data.objects if o not in pre and o.type=="MESH")
M = Matrix.Translation(al["t"]) @ Matrix.Diagonal((al["scale"],)*3+(1.0,)) @ Matrix(al["R"]).to_4x4()
mwA = M @ A.matrix_world
vs=[mwA@v.co for v in A.data.vertices]; ps=[tuple(p.vertices) for p in A.data.polygons]
bvh = BVHTree.FromPolygons(vs, ps)
dg=bpy.context.evaluated_depsgraph_get(); Be=B.evaluated_get(dg); me=Be.to_mesh()
mw=B.matrix_world; nm=mw.to_3x3().inverted().transposed()
near=[]; ray=[]; rayback=[]
for p in me.polygons:
    c=mw@p.center; n=(nm@p.normal).normalized()
    loc,_,_,d=bvh.find_nearest(c); near.append(d)
    h=bvh.ray_cast(c+n*0.01,-n,0.02); ray.append(h[3] if h[0] else np.nan)
near=np.array(near); ray=np.array(ray)
print("evaluated B bbox z", min((mw@v.co).z for v in me.vertices), max((mw@v.co).z for v in me.vertices))
print("nearest dist pct 50/95/99/max", np.percentile(near,[50,95,99,100]).round(5))
print("ray hit fraction (ext .01, dist .02):", np.isfinite(ray).mean().round(4))
print("ray hit depth pct", np.nanpercentile(ray,[5,50,95]).round(4))
