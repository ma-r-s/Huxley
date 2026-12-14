"""Studio renders of the shape proposals (Blender + Cycles).

    /Applications/Blender.app/Contents/MacOS/Blender --background \
        --python render/device_shapes.py -- out/shapes out/shapes [roll spine ...] [--quick] [--only hero,xray]

Reads out/shapes/<id>.glb (part names "<kind>__<name>"), one palette a shape.
Views: hero (the talk side), front, back, xray, and "family" (all of them,
today's HX-1 and a bank card, at one scale).
"""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

raw = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
QUICK = "--quick" in raw
ONLY = next((raw[i + 1].split(",") for i, a in enumerate(raw) if a == "--only"), None)
argv = [
    a for i, a in enumerate(raw) if not a.startswith("--") and (i == 0 or raw[i - 1] != "--only")
]
SRC, DST = Path(argv[0]), Path(argv[1])
ALL = ["roll", "spine", "bar", "pocket"]
IDS = argv[2:] or [*ALL, "family"]

# kind -> (linear rgb, roughness, metallic)
BLACK, STEEL = ((0.018, 0.018, 0.02), 0.42, 0.0), ((0.62, 0.62, 0.64), 0.28, 1.0)
PALETTES = {
    "roll": {
        "body": ((0.76, 0.74, 0.69), 0.5, 0.0),
        "body2": ((0.045, 0.046, 0.05), 0.46, 0.0),
        "talk": ((0.95, 0.13, 0.008), 0.38, 0.0),
        "dark": ((0.7, 0.68, 0.63), 0.4, 0.0),
        "print": (0.05, 0.05, 0.05),
        "bg": (0.78, 0.76, 0.71),
    },
    "spine": {
        "body": ((0.055, 0.058, 0.064), 0.48, 0.0),
        "talk": ((0.95, 0.52, 0.01), 0.38, 0.0),
        "dark": ((0.66, 0.65, 0.62), 0.36, 0.0),
        "print": (0.75, 0.75, 0.72),
        "bg": (0.7, 0.75, 0.82),
    },
    "bar": {
        "body": ((0.36, 0.46, 0.38), 0.5, 0.0),
        "body2": ((0.78, 0.76, 0.69), 0.5, 0.0),
        "talk": ((0.9, 0.1, 0.05), 0.38, 0.0),
        "dark": ((0.02, 0.02, 0.022), 0.42, 0.0),
        "print": (0.03, 0.05, 0.035),
        "bg": (0.9, 0.52, 0.42),
    },
    "pocket": {
        "body": ((0.02, 0.1, 0.42), 0.46, 0.0),
        "body2": ((0.8, 0.78, 0.72), 0.45, 0.0),
        "talk": ((0.95, 0.16, 0.01), 0.38, 0.0),
        "dark": ((0.02, 0.02, 0.022), 0.42, 0.0),
        "print": (0.8, 0.8, 0.78),
        "bg": (0.86, 0.86, 0.84),
    },
}
INSIDE = {
    "x_speaker": ((0.05, 0.05, 0.055), 0.4, 0.3),
    "x_cell": ((0.1, 0.42, 0.3), 0.35, 0.0),
    "x_chip": ((0.5, 0.5, 0.52), 0.3, 0.8),
    "x_jack": ((0.02, 0.02, 0.02), 0.35, 0.0),
    "x_switch": ((0.9, 0.35, 0.02), 0.4, 0.0),
    "x_board": ((0.02, 0.22, 0.07), 0.4, 0.0),
    "x_usb": ((0.62, 0.62, 0.64), 0.28, 1.0),
    "x_steel": ((0.62, 0.62, 0.64), 0.28, 1.0),
    "x_mic": ((0.85, 0.02, 0.03), 0.4, 0.0),
    "x_tube": ((0.85, 0.02, 0.03), 0.5, 0.0),
    "x_pot": ((0.16, 0.16, 0.18), 0.4, 0.2),
    "x_dock": ((0.85, 0.5, 0.05), 0.35, 0.4),
    "x_antenna": ((0.85, 0.5, 0.05), 0.35, 0.4),
}
# Camera azimuth from straight at the front (+ = toward the talk side), height.
HERO = {"roll": (34, 20), "spine": (36, 22), "bar": (34, 16), "pocket": (34, 18)}


def mat(name, base, rough=0.5, metal=0.0, emission=None, strength=0.0, alpha=1.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*base, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Alpha"].default_value = alpha
    if emission:
        b.inputs["Emission Color"].default_value = (*emission, 1)
        b.inputs["Emission Strength"].default_value = strength
    return m


def fine_grain(m, scale=900.0, strength=0.06):
    """A bead-blasted skin, so big faces don't read as plastic toy."""
    nt = m.node_tree
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = scale
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = 0.00005
    coord = nt.nodes.new("ShaderNodeTexCoord")
    nt.links.new(coord.outputs["Object"], tex.inputs["Vector"])
    nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], nt.nodes["Principled BSDF"].inputs["Normal"])


def material(sid, kind, xray=False):
    pal = PALETTES[sid]
    if kind in INSIDE:
        c, r, me = INSIDE[kind]
        return mat(f"{sid}_{kind}", c, r, me)
    if xray and kind in ("body", "body2", "cloth", "print", "glow", "screw"):
        return mat(
            f"{sid}_{kind}_ghost",
            (0.6, 0.7, 0.85),
            0.3,
            alpha=0.0 if kind != "body" and kind != "body2" else 0.06,
        )
    if kind == "glow":
        return mat(f"{sid}_glow", (1, 1, 1), 0.3, emission=(1.0, 0.93, 0.8), strength=6.0)
    if kind == "print":
        return mat(f"{sid}_print", pal["print"], 0.5)
    if kind == "mark":
        return mat(f"{sid}_mark", pal["talk"][0], 0.4)
    if kind == "cloth":
        return mat(f"{sid}_cloth", (0.012, 0.012, 0.012), 0.9)
    c, r, me = pal.get(kind) or (STEEL if kind in ("screw", "metal") else BLACK)
    m = mat(f"{sid}_{kind}", c, r, me)
    if kind in ("body", "body2"):
        fine_grain(m)
    return m


def reset(bg):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "METAL"
    prefs.get_devices()
    for d in prefs.devices:
        d.use = True
    sc.cycles.device = "GPU"
    sc.cycles.samples = 40 if QUICK else 160
    sc.cycles.use_denoising = True
    sc.cycles.transparent_max_bounces = 24
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - High Contrast"
    sc.view_settings.exposure = 0.2
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    n = world.node_tree.nodes["Background"]
    n.inputs["Color"].default_value = (*[0.5 + 0.5 * c for c in bg], 1)
    n.inputs["Strength"].default_value = 0.35
    return sc


def load(sid, at=(0, 0, 0), rot_x=0.0, xray=False, path=None):
    """Import one shape (mm) with its origin moved to `at`; returns objects."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path or SRC / f"{sid}.glb"))
    new = [o for o in bpy.data.objects if o not in before]
    roots = [o for o in new if o.parent is None]
    # glTF arrives in metres with y up turned to z up; keep metres / 1000 -> mm/10
    top = bpy.data.objects.new(f"{sid}_top", None)
    bpy.context.collection.objects.link(top)
    for r in roots:
        r.parent = top
    bpy.context.view_layer.update()
    meshes = [o for o in new if o.type == "MESH"]
    lo = Vector(
        min((o.matrix_world @ Vector(c))[i] for o in meshes for c in o.bound_box) for i in range(3)
    )
    hi = Vector(
        max((o.matrix_world @ Vector(c))[i] for o in meshes for c in o.bound_box) for i in range(3)
    )
    return top, meshes, lo, hi


def kind_of(o):
    n = o
    while n is not None:
        if "__" in n.name:
            return n.name.split("__")[0]
        n = n.parent
    return None


def dress(sid, meshes, xray=False, inside=False):
    cache, kept = {}, []
    for o in meshes:
        k = kind_of(o)
        if k is None:
            continue
        if k.startswith("x_") and not inside:
            bpy.data.objects.remove(o, do_unlink=True)
            continue
        if xray and k in ("cloth", "print", "glow", "screw", "mark"):
            bpy.data.objects.remove(o, do_unlink=True)
            continue
        if k not in cache:
            cache[k] = material(sid, k, xray)
        o.data.materials.clear()
        o.data.materials.append(cache[k])
        for p in o.data.polygons:
            p.use_smooth = True
        mod = o.modifiers.new("edges", "EDGE_SPLIT")
        mod.split_angle = math.radians(28)
        kept.append(o)
    return kept


def backdrop(bg, size, z=0.0, y=None):
    """A seamless paper sweep."""
    m = mat("paper", bg, 0.85)
    verts, faces, n = [], [], 24
    depth = size * 1.6 if y is None else y
    r = size * 0.9
    prof = [(-size * 6, z), (depth, z)]
    prof += [
        (depth + r * math.sin(a), z + r - r * math.cos(a))
        for a in [math.pi / 2 * i / n for i in range(1, n + 1)]
    ]
    prof += [(depth + r, z + size * 8)]
    for py, pz in prof:
        verts += [(-size * 9, py, pz), (size * 9, py, pz)]
    for i in range(len(prof) - 1):
        faces.append((2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2))
    me = bpy.data.meshes.new("sweep")
    me.from_pydata(verts, [], faces)
    for p in me.polygons:
        p.use_smooth = True
    o = bpy.data.objects.new("sweep", me)
    o.data.materials.append(m)
    bpy.context.collection.objects.link(o)


def area(loc, target, size, power, color=(1, 1, 1)):
    d = bpy.data.lights.new("a", "AREA")
    d.energy, d.size, d.color = power, size, color
    o = bpy.data.objects.new("a", d)
    o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(o)


def light_rig(c, s, side=1):
    """A big soft key from the talk side, a fill, a thin rim: s = size."""
    k = s * s
    area((c.x + side * s * 1.9, c.y - s * 1.6, c.z + s * 2.0), c, s * 1.3, 74 * k)
    area((c.x - side * s * 2.6, c.y - s * 1.4, c.z + s * 0.9), c, s * 2.2, 13 * k)
    area((c.x - side * s * 0.6, c.y + s * 1.4, c.z + s * 2.6), c, s * 1.2, 34 * k)


def camera(target, az, el, dist, lens=85, ortho=None):
    cam = bpy.data.cameras.new("c")
    cam.lens = lens
    cam.clip_start, cam.clip_end = 0.001, 1000
    if ortho:
        cam.type, cam.ortho_scale = "ORTHO", ortho
    o = bpy.data.objects.new("c", cam)
    a, e = math.radians(az), math.radians(el)
    off = Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))) * dist
    o.location = Vector(target) + off
    o.rotation_euler = (-off).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(o)
    bpy.context.scene.camera = o


def shoot(sc, path, res):
    q = 0.5 if QUICK else 1.0
    sc.render.resolution_x, sc.render.resolution_y = int(res[0] * q), int(res[1] * q)
    sc.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    print("RENDERED", path)


def jack_of(sid):
    """The jack's mouth (x, y, z mm) and which way it opens, from the model."""
    row = next(r for r in json.loads((SRC / "shapes.json").read_text()) if r["id"] == sid)
    *at, way = row["jack"]
    return at, int(way)


def headset(at, way, u):
    """A 3.5 mm plug home in the jack, with a run of cable."""
    col = mat("plug", (0.85, 0.85, 0.83), 0.35)
    x, y, z = (v * u for v in at)

    def rod(r, z0, z1, m):
        bpy.ops.mesh.primitive_cylinder_add(
            radius=r * u,
            depth=abs(z1 - z0) * u,
            vertices=64,
            location=(x, y, z + way * (z0 + z1) / 2 * u),
        )
        o = bpy.context.object
        o.data.materials.append(m)
        for p in o.data.polygons:
            p.use_smooth = True
        e = o.modifiers.new("b", "BEVEL")
        e.width, e.segments, e.limit_method = 0.5 * u, 3, "ANGLE"
        return o

    out = [rod(3.6, 1.2, 15, col), rod(1.75, -1, 1.2, mat("pin", *STEEL)), rod(1.7, 15, 21, col)]
    cu = bpy.data.curves.new("cable", "CURVE")
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution = "3D", 1.25 * u, 6
    sp = cu.splines.new("BEZIER")
    pts = [(0, 0, 20), (2, 0, 45), (34, 0, 78), (120, 0, 92)]
    sp.bezier_points.add(len(pts) - 1)
    for bp, (dx, dy, dz) in zip(sp.bezier_points, pts, strict=True):
        bp.co = (x + dx * u, y + dy * u, z + way * dz * u)
        bp.handle_left_type = bp.handle_right_type = "AUTO"
    o = bpy.data.objects.new("cable", cu)
    cu.materials.append(col)
    bpy.context.collection.objects.link(o)
    return [*out, o]


def lay(sid):
    """Flat on the paper, front up, its jack end near the camera."""
    from mathutils import Matrix

    pal = PALETTES[sid]
    sc = reset(pal["bg"])
    top, meshes, lo, hi = load(sid)
    meshes = dress(sid, meshes)
    u = 0.001
    at, way = jack_of(sid)
    extra = headset(at, way, u)
    # Front (-y) up: turn about x; then bring the jack end toward the camera.
    m = Matrix.Rotation(math.radians(-90), 4, "X")
    if way > 0:
        m = Matrix.Rotation(math.pi, 4, "Z") @ m
    top.matrix_world = m @ top.matrix_world
    for o in extra:
        o.matrix_world = m @ o.matrix_world
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    a = Vector([min(q[i] for q in pts) for i in range(3)])
    b = Vector([max(q[i] for q in pts) for i in range(3)])
    size, c = max(b - a), (a + b) / 2
    c.y -= size * 0.12
    backdrop(pal["bg"], size, a.z, y=size * 5)
    light_rig(c, size)
    camera(c, -24, 38, size * 4.0, 85)
    shoot(sc, DST / f"{sid}_jack.png", (1400, 1400))


def stage(sid, view):
    if view == "jack":
        return lay(sid)
    pal = PALETTES[sid]
    bg = pal["bg"] if view != "xray" else (0.3, 0.32, 0.36)
    sc = reset(bg)
    xray = view == "xray"
    top, meshes, lo, hi = load(sid)
    dress(sid, meshes, xray, inside=xray)
    size = max(hi - lo)
    floor = lo.z
    if sid == "roll" and view in ("hero", "back"):
        # Standing on its flat: the face leans back 12 deg about the roll's axis.
        r = 14.0 / 88.0 * (hi.z - lo.z)
        unit = r / 14.0
        axis = Vector((0, lo.y + 14.0 * unit, lo.z + 14.0 * unit))
        a = math.radians(-12)
        from mathutils import Matrix

        top.matrix_world = (
            Matrix.Translation(axis) @ Matrix.Rotation(a, 4, "X") @ Matrix.Translation(-axis)
        )
        floor = axis.z - (14.0 - 1.2) * unit
    c = (lo + hi) / 2
    if view == "back":
        from mathutils import Matrix

        turn = Matrix.Translation(c) @ Matrix.Rotation(math.pi, 4, "Z") @ Matrix.Translation(-c)
        top.matrix_world = turn @ top.matrix_world
    backdrop(bg, size, floor - size * 0.0005, y=size * 1.6)
    light_rig(c, size, side=1)
    if xray:
        sc.view_settings.exposure = 0.0
    az, el = HERO[sid]
    if view == "hero":
        camera(c, az, el, size * 3.7, 85)
    elif view == "front":
        camera(c, 0, 3, size * 3.9, 85)
    elif view == "back":
        camera(c, 30, 18, size * 3.7, 85)
    else:
        camera(c, 30, 16, size * 3.7, 85)
    shoot(sc, DST / f"{sid}_{view}.png", (1400, 1400))


def family():
    """All four, today's HX-1 and a bank card, one scale."""
    sc = reset((0.66, 0.66, 0.65))
    x, objs, tallest = 0.0, [], 0.0
    order = [("hx1", SRC / "today.glb"), *[(i, SRC / f"{i}.glb") for i in ALL]]
    unit = None
    for sid, path in order:
        top, meshes, lo, hi = load(sid, path=path)
        if sid == "hx1":
            grey = mat("today", (0.4, 0.41, 0.41), 0.55)
            dark = mat("today_dark", (0.03, 0.03, 0.03), 0.5)
            orange = mat("today_orange", (0.9, 0.12, 0.004), 0.4)
            keep = {
                "shell": grey,
                "shell_dark": dark,
                "accent": orange,
                "accent_dark": dark,
                "translucent": grey,
                "rubber": dark,
            }
            for o in meshes:
                k = kind_of(o)
                o.data.materials.clear()
                o.data.materials.append(keep.get(k, dark))
            unit = (hi.z - lo.z) / 104.0
        else:
            dress(sid, meshes)
        top.location = Vector((x - lo.x, -lo.y, -lo.z))
        x += (hi.x - lo.x) + 0.026
        tallest = max(tallest, hi.z - lo.z)
        objs.append(top)
    width = x - 0.026
    card = bpy.data.meshes.new("card")
    u = unit * 1.0
    w, h, t = 85.6 * u, 54.0 * u, 0.8 * u
    bpy.ops.mesh.primitive_cube_add(size=1, location=(width / 2, -0.07, t / 2))
    o = bpy.context.object
    o.scale = (w, h, t)
    b = o.modifiers.new("b", "BEVEL")
    b.width, b.segments, b.affect = 3 * u, 6, "EDGES"
    o.data.materials.append(mat("card", (0.25, 0.3, 0.36), 0.35))
    bpy.data.meshes.remove(card)
    c = Vector((width / 2, 0.0, tallest * 0.42))
    backdrop((0.66, 0.66, 0.65), width, -0.00005, y=width * 0.5)
    light_rig(c, width * 0.62)
    camera(c, 14, 14, width * 2.15, 70)
    shoot(sc, DST / "family.png", (2200, 1000))


for i in IDS:
    if i == "family":
        family()
    else:
        for v in ONLY or ["hero", "front", "back", "jack", "xray"]:
            stage(i, v)
