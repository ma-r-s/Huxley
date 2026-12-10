"""Renders of the walkie board's rough floorplan in HX-1 (T1.64 gate 3), for sign-off.

    uv run python -m huxcase.board_floorplan out/floorplan
    /Applications/Blender.app/Contents/MacOS/Blender --background \
        --python render/floorplan.py -- out/floorplan/floorplan.glb out/floorplan

Writes fp_front.png (front face in the case, faceplate off), fp_back.png (the
board from behind), fp_hero.png (x-ray from above: roof antennas) and
fp_below.png (the dock in the floor).
"""

import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1 :]
GLB, DST = Path(argv[0]), Path(argv[1])
DST.mkdir(parents=True, exist_ok=True)


def mat(
    name, base, rough=0.5, metal=0.0, transmission=0.0, alpha=1.0, emission=None, strength=0.0
):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    lin = tuple(
        ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in base
    )  # sRGB in
    b.inputs["Base Color"].default_value = (*lin, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Transmission Weight"].default_value = transmission
    b.inputs["Alpha"].default_value = alpha
    if emission:
        b.inputs["Emission Color"].default_value = (*emission, 1)
        b.inputs["Emission Strength"].default_value = strength
    return m


bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "METAL"
prefs.get_devices()
for d in prefs.devices:
    d.use = True
sc.cycles.device = "GPU"
sc.cycles.samples = 64
sc.cycles.use_denoising = True
sc.view_settings.view_transform = "Standard"
sc.view_settings.exposure = -0.4
world = bpy.data.worlds.new("w")
sc.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.75, 0.75, 0.73, 1)
world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.35

GROUP_RGB = {
    "lte": (0.85, 0.16, 0.12),
    "core": (0.12, 0.32, 0.86),
    "power": (0.95, 0.6, 0.05),
    "audio": (0.0, 0.62, 0.58),
    "conn": (0.92, 0.92, 0.88),
    "test": (0.85, 0.7, 0.3),
    "led": (0.6, 0.3, 0.9),
}
M = {
    "ghost": mat("ghost", (0.55, 0.57, 0.6), 0.3, alpha=0.06),
    "ghost2": mat("ghost2", (0.6, 0.6, 0.62), 0.4, alpha=0.25),
    "pcb": mat("pcb", (0.05, 0.2, 0.1), 0.35),
    "metal": mat("metal", (0.7, 0.7, 0.72), 0.25, metal=1.0),
    "cell": mat("cell", (0.12, 0.36, 0.3), 0.35),
    "dark": mat("dark", (0.03, 0.03, 0.03), 0.45),
    "orange": mat("orange", (0.95, 0.25, 0.02), 0.4),
    "ant": mat("ant", (0.85, 0.5, 0.08), 0.3, metal=0.4),
    "ant_wifi": mat("ant_wifi", (0.2, 0.55, 0.95), 0.3, metal=0.4),
    "dock": mat("dock", (0.95, 0.75, 0.2), 0.2, metal=1.0),
}
for g, rgb in GROUP_RGB.items():
    M[g] = mat(g, rgb, 0.45)

bpy.ops.import_scene.gltf(filepath=str(GLB))
objs = [o for o in bpy.data.objects if o.type == "MESH"]
KIND = {}
for o in objs:
    kind, _, name = o.name.partition("__")
    KIND[o.name] = kind
    o.data.materials.clear()
    if kind.startswith("grp_"):
        m = M[kind[4:]]
    elif kind == "newpcb":
        m = M["pcb"]
    elif kind == "ant_lte":
        m = M["ant"]
    elif kind == "ant_wifi":
        m = M["ant_wifi"]
    elif kind == "dock":
        m = M["dock"]
    elif kind in ("cell",):
        m = M["cell"]
    elif kind in ("metal", "screw"):
        m = M["metal"]
    elif kind in ("speaker", "cone", "black", "shell_dark", "rubber"):
        m = M["dark"]
    elif kind == "accent":
        m = M["orange"]
    else:
        m = M["ghost"]
    o.data.materials.append(m)

lo = Vector(
    (
        min((o.matrix_world @ Vector(c)).x for o in objs for c in o.bound_box),
        min((o.matrix_world @ Vector(c)).y for o in objs for c in o.bound_box),
        min((o.matrix_world @ Vector(c)).z for o in objs for c in o.bound_box),
    )
)
hi = Vector(
    (
        max((o.matrix_world @ Vector(c)).x for o in objs for c in o.bound_box),
        max((o.matrix_world @ Vector(c)).y for o in objs for c in o.bound_box),
        max((o.matrix_world @ Vector(c)).z for o in objs for c in o.bound_box),
    )
)
print("BOUNDS", tuple(lo), tuple(hi))
S = (hi.z - lo.z) / 104.04  # model units per mm
C = (lo + hi) / 2


def dev(x, y, z):
    """Device mm -> scene units (the importer keeps x, y, z; check by the bounds)."""
    return Vector((x * S, y * S, z * S))


def light_rig():
    for o in [o for o in bpy.data.objects if o.type == "LIGHT"]:
        bpy.data.objects.remove(o)
    for loc, e in (((-0.15, -0.25, 0.3), 14.0), ((0.2, -0.1, 0.15), 6.0), ((0.0, 0.25, 0.2), 8.0)):
        bpy.ops.object.light_add(type="AREA", location=Vector(loc) * (S * 1000))
        lamp = bpy.context.object
        lamp.data.energy = e * (S * 1000) ** 2
        lamp.data.size = 0.2 * S * 1000
        d = C - lamp.location
        lamp.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def cam_at(loc, target, ortho=None, res=(1400, 1400)):
    for o in [o for o in bpy.data.objects if o.type == "CAMERA"]:
        bpy.data.objects.remove(o)
    bpy.ops.object.camera_add(location=loc)
    cam = bpy.context.object
    cam.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()
    if ortho:
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = ortho
    else:
        cam.data.lens = 70
    cam.data.clip_start = 0.001 * S * 1000
    cam.data.clip_end = 10 * S * 1000
    sc.camera = cam
    sc.render.resolution_x, sc.render.resolution_y = res


def show(pred):
    for o in objs:
        o.hide_render = not pred(o)


def render(name):
    sc.render.filepath = str(DST / f"{name}.png")
    bpy.ops.render.render(write_still=True)
    print("wrote", sc.render.filepath)


light_rig()
FACE_KINDS = {"shell", "shell_dark", "shell_inner"}
is_face = lambda o: o.name.split("__")[1].startswith(("faceplate", "grille", "case_screws_face"))  # noqa: E731

# 1. Front, straight on, faceplate off: the front face of the board in the case.
show(lambda o: not is_face(o))
cam_at(dev(-1, -400, 72), dev(-1, 0, 72), ortho=75 * S, res=(1200, 1300))
render("fp_front")

# 2. The board alone from behind: the back face.
show(lambda o: KIND[o.name] in ("newpcb",) or KIND[o.name].startswith("grp_"))
cam_at(dev(-1, 400, 72.8), dev(-1, 0, 72.8), ortho=68 * S, res=(1300, 1300))
render("fp_back")

# 3. Three-quarter x-ray from above: board, antennas on the roof, cells, lever.
show(lambda o: True)
for o in objs:
    if is_face(o) or KIND[o.name] in ("shell", "translucent", "shell_inner"):
        o.data.materials.clear()
        o.data.materials.append(M["ghost"])
cam_at(dev(170, -230, 330), dev(0, 2, 66), res=(1400, 1500))
render("fp_hero")

# 4. Straight from below: the dock contacts and magnets in the floor.
show(
    lambda o: (
        KIND[o.name]
        in ("dock", "cell", "black", "speaker", "metal", "screw", "tub", "shell", "translucent")
        and not is_face(o)
    )
)
cam_at(dev(-1, 1.6, -400), dev(-1, 1.6, 0), ortho=78 * S, res=(1400, 900))
render("fp_below")
