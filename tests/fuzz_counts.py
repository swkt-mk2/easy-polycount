# SPDX-License-Identifier: GPL-3.0-or-later
# Developer check (not part of run_tests.sh): random scenes vs depsgraph.object_instances.
# Run with BLENDER_USER_RESOURCES pointing at a profile where the extension is installed.
import bpy, importlib, random, collections
M="bl_ext.user_default.easy_polycount"
def scene(seed):
    R=random.Random(seed)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if M not in bpy.context.preferences.addons: bpy.ops.preferences.addon_enable(module=M)
    sc=bpy.context.scene; sc.epc_settings.auto_update=False
    colls=[]
    for k in range(R.randint(2,4)):
        c=bpy.data.collections.new(f"C{k}"); colls.append(c)
        (sc.collection if k==0 or R.random()<.6 else R.choice(colls[:-1])).children.link(c)
    meshes=[]
    for k in range(R.randint(3,6)):
        n=2+k; me=bpy.data.meshes.new(f"m{k}"); me.from_pydata([(i,i*i,0) for i in range(n+2)],[],[(0,i+1,i+2) for i in range(n)])
        o=bpy.data.objects.new(f"M{k}",me); R.choice(colls+[sc.collection]).objects.link(o); meshes.append(o)
    # Empties only instance strictly lower-index collections not containing them -> no cycles
    empties=[]
    for k in range(R.randint(1,3)):
        i=R.randrange(len(colls)); e=bpy.data.objects.new(f"E{k}",None)
        home=R.choice(colls[:i]+[sc.collection]) if i else sc.collection
        if colls[i] in home.children_recursive and home!=sc.collection: home=sc.collection
        home.objects.link(e); e.instance_type='COLLECTION'; e.instance_collection=colls[i]; e.show_instancer_for_viewport=R.random()<.5; empties.append(e)
    for k in range(R.randint(0,2)):
        me=bpy.data.meshes.new("h"); me.from_pydata([(0,0,0),(5,0,0)][:R.randint(1,2)],[],[])
        h=bpy.data.objects.new(f"H{k}",me); sc.collection.objects.link(h)
        ng=bpy.data.node_groups.new("g","GeometryNodeTree")
        for d in("INPUT","OUTPUT"): ng.interface.new_socket("Geometry",in_out=d,socket_type="NodeSocketGeometry")
        a=ng.nodes.new("NodeGroupInput"); b=ng.nodes.new("NodeGroupOutput"); p=ng.nodes.new("GeometryNodeInstanceOnPoints")
        if R.random()<.5:
            x=ng.nodes.new("GeometryNodeCollectionInfo"); x.inputs["Collection"].default_value=R.choice(colls); x.inputs["Separate Children"].default_value=R.random()<.5; out=x.outputs[0]
        else:
            x=ng.nodes.new("GeometryNodeObjectInfo"); x.inputs["Object"].default_value=R.choice(meshes+empties); x.inputs["As Instance"].default_value=True; out=x.outputs["Geometry"]
        ng.links.new(a.outputs[0],p.inputs["Points"]); ng.links.new(out,p.inputs["Instance"]); ng.links.new(p.outputs[0],b.inputs[0]); h.modifiers.new("g","NODES").node_group=ng
    for o in meshes+empties:
        r=R.random()
        if r<.2: o.hide_viewport=True
        elif r<.35:
            try:o.hide_set(True)
            except RuntimeError: pass
    for c in colls:
        if R.random()<.12: c.hide_viewport=True
    def walk(l):
        for ch in l.children:
            if R.random()<.4: ch.exclude=True
            walk(ch)
    walk(bpy.context.view_layer.layer_collection); bpy.context.view_layer.update()
    return sc
bad=collections.Counter(); ex={}; stat=collections.Counter()
for seed in range(1500):
    sc=scene(seed); sc.epc_settings.scope="SCENE"
    r=bpy.ops.epc.refresh(); st=bpy.context.window_manager.epc_state
    dg=bpy.context.evaluated_depsgraph_get(); placed=collections.Counter()
    for i in dg.object_instances:
        if i.object.type=="MESH" and (i.is_instance or i.show_self): placed[i.object.original.name]+=len(i.object.data.loops)-2*len(i.object.data.polygons)
    rows=collections.defaultdict(list)
    for x in st.rows: rows[x.object_name].append(x)
    vl={o.name for o in bpy.context.view_layer.objects if o}
    probs=[]
    if st.total_tris<sum(placed.values()): probs.append("total_low")
    for o in sc.objects:
        if o.type!="MESH" or o.name.startswith("H"): continue
        n=o.name; rs=rows[n]
        if not rs: probs.append("missing")
        ev=[x for x in rs if not x.is_unevaluated]; un=[x for x in rs if x.is_unevaluated]
        if len(ev)>1 or len(un)>1: probs.append("dup_same_kind")
        got=sum(x.tris for x in ev)
        if got<placed[n]: probs.append("eval_low")
        if got>placed[n] and n not in vl: probs.append("eval_high_excluded")
        if un: stat["uneval"]+=1
        if un and placed[n]: stat["both"]+=1; ex.setdefault("both",[]).append(seed)
    if any(x.is_unevaluated for x in st.rows) and st.overall_status=="OK": probs.append("ok_with_uneval")
    stat[st.overall_status]+=1
    for p in set(probs): bad[p]+=1; ex.setdefault(p,[]).append(seed)
print("FZ stats",dict(stat)); print("FZ bad",dict(bad)); print("FZ seeds",{k:v[:8] for k,v in ex.items()})
