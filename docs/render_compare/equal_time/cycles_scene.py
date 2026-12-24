# Cycles side of the equal-time comparison; run by equal_time.py as
#   blender -b --factory-startup --python cycles_scene.py -- CONFIG.json OUT.png MODE VALUE DENOISE SEED
# MODE "spp": fixed samples, adaptive sampling off. MODE "time": Cycles' own time limit of
# VALUE seconds with its default adaptive sampling; "timefixed": the same without it. Imports the meshes Bob wrote
# (bob eval --scene --out x.glb), so geometry and shading normals are Bob's; lights, camera,
# world and materials come from CONFIG. Prints RENDER_SECONDS=<time around render()> and
# nothing else.
import bpy, json, math, os, sys, time
from mathutils import Vector

cfg_path, out, mode, value, denoise, seed = sys.argv[-6:]
cfg = json.load(open(cfg_path))
here = os.path.dirname(os.path.abspath(cfg_path))
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.gltf(filepath=os.path.join(here, cfg['glb']))
for o in list(bpy.data.objects):
    if o.type in ('LIGHT', 'CAMERA'):
        bpy.data.objects.remove(o, do_unlink=True)

for m in bpy.data.materials:
    spec = cfg['materials'].get(m.name.split('.')[0])
    if spec is None or not m.use_nodes:
        continue
    b = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if b is None:
        continue
    for k, v in spec.items():
        if k == 'subsurface_method':
            b.subsurface_method = v
            continue
        b.inputs[k].default_value = (*v, 1) if isinstance(v, list) and len(v) == 3 and k != 'Subsurface Radius' else v
    m.blend_method = 'OPAQUE'

def look(o, pos, at):
    o.location = pos
    o.rotation_euler = (Vector(at) - Vector(pos)).to_track_quat('-Z', 'Y').to_euler()

sc = bpy.context.scene
for i, l in enumerate(cfg['lights']):
    ld = bpy.data.lights.new('l%d' % i, 'AREA')
    ld.shape = 'SQUARE'
    ld.size = l['size']
    ld.energy = l['power']
    ld.color = l.get('color', (1, 1, 1))
    lo = bpy.data.objects.new('l%d' % i, ld)
    look(lo, l['at'], l['look'])
    sc.collection.objects.link(lo)

c = cfg['camera']
cd = bpy.data.cameras.new('cam')
cd.sensor_fit = 'VERTICAL'
cd.angle_y = math.radians(c['fov'])
cd.clip_start = 0.001
if c.get('aperture', 0) > 0:
    cd.dof.use_dof = True
    cd.dof.focus_distance = (Vector(c['look']) - Vector(c['at'])).length
    cd.dof.aperture_fstop = cd.lens / 1000 / c['aperture']
co = bpy.data.objects.new('cam', cd)
look(co, c['at'], c['look'])
sc.collection.objects.link(co)
sc.camera = co

w = bpy.data.worlds.new('w')
w.use_nodes = True
nt = w.node_tree
bg = nt.nodes['Background']
wd = cfg['world']
if 'hdri' in wd:
    env = nt.nodes.new('ShaderNodeTexEnvironment')
    env.image = bpy.data.images.load(os.path.join(here, wd['hdri']))
    mp = nt.nodes.new('ShaderNodeMapping')
    mp.vector_type = 'TEXTURE'
    mp.inputs['Rotation'].default_value = (0, 0, math.radians(wd.get('rotation', 0)))
    tc = nt.nodes.new('ShaderNodeTexCoord')
    nt.links.new(tc.outputs['Generated'], mp.inputs['Vector'])
    nt.links.new(mp.outputs['Vector'], env.inputs['Vector'])
    nt.links.new(env.outputs['Color'], bg.inputs['Color'])
    bg.inputs['Strength'].default_value = wd.get('strength', 1.0)
else:
    bg.inputs['Color'].default_value = (*wd['color'], 1)
    bg.inputs['Strength'].default_value = wd.get('strength', 1.0)
sc.world = w

sc.render.engine = 'CYCLES'
cy = sc.cycles
device = os.environ.get('CYCLES_DEVICE', 'CPU')  # or CUDA, OPTIX, HIP: every such card of the machine
cy.device = 'CPU' if device == 'CPU' else 'GPU'
if device != 'CPU':
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = device
    prefs.refresh_devices()
    for d in prefs.devices:
        d.use = d.type == device
    if not any(d.use for d in prefs.devices):
        sys.exit('Cycles finds no card for ' + device)
cy.max_bounces = cfg['bounces']
cy.diffuse_bounces = cy.glossy_bounces = cy.transmission_bounces = cy.volume_bounces = cfg['bounces']
cy.transparent_max_bounces = cfg['bounces']
cy.use_denoising = denoise == '1'
cy.seed = int(seed)
if mode == 'spp':
    cy.samples = int(value)
    cy.use_adaptive_sampling = False
    cy.time_limit = 0
else:
    cy.samples = 1 << 16
    cy.use_adaptive_sampling = mode == 'time'
    cy.time_limit = float(value)
sc.render.threads_mode = 'FIXED'
sc.render.threads = 4
sc.render.resolution_x, sc.render.resolution_y = cfg['size']
sc.render.resolution_percentage = 100
sc.view_settings.view_transform = 'Standard'
sc.view_settings.exposure = cfg.get('exposure', 0)
sc.render.image_settings.file_format = 'PNG'
sc.render.filepath = out
t = time.perf_counter()
bpy.ops.render.render(write_still=True)
print('RENDER_SECONDS=%.3f' % (time.perf_counter() - t))
