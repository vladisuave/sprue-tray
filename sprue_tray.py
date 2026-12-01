#!/usr/bin/env python3
"""
sprue_tray.py - arrange a class print job and add model-kit style sprues.

    python3 sprue_tray.py "Period 1.3mf"

1. In Bambu Studio, import the students' parts (object names start with the
   student's name: "Maya rocket.stl", "ava ready body.stl_1", "Leo_star"),
   set up supports (for the whole project or per object), and save.
2. Run this. Each student's parts are laid out in two rows with a name bar
   between them; every part is joined to the bar by breakaway sprues. The
   students' groups are packed onto as few plates as possible (parts and groups
   only turn by 90 degrees; parts with supports get more room). Each student
   becomes one object (parts + "name tag" + "sprues"). Writes
   "Period 1 sprues.3mf" and opens it in Bambu Studio.
3. Look it over. If you move things, save, and run this again on the
   "sprues" file: TWEAK mode keeps everything where you put it and only
   rebuilds the sprues from each name tag to the parts.

    --keep-layout   don't arrange: frame each student's parts where they are
"""
import argparse
import functools
import math
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import trimesh
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import nearest_points, polygonize, unary_union

from bambu3mf import BambuProject

# ---------------------------------------------------------------- settings
P = dict(
    layer_h=0.2,        # slicer layer height (first layer too)
    frame_layers=2,     # name bar, frame and sprues: this many layers tall
    text_layers=2,      # name stands up this many layers above the bar
    plate_d=12.0,       # depth of the name bar
    text_h=7.0,         # cap height of the name text
    gap=2.5,            # air gap between a part and the name bar / frame
    frame_w=5.0,        # frame bar width (--keep-layout only)
    runner_w=3.5,       # width of long sprues
    tab_root=2.2,       # sprue width where a short sprue meets the bar
    tab_neck=0.8,       # width at the break point, just outside the part
    tab_bite=0.4,       # how far the sprue overlaps into the part
    part_gap=3.0,       # space between parts in a row
    group_gap=4.0,      # space between different students' groups
    support_gap=1.5,    # extra room around parts that get supports
    edge=1.0,           # clearance from the plate edge / no-print corner
)
TAG = " name tag"        # part names inside each student's object
SPRUES = " sprues"
LEGACY = " sprue tray"   # single-part trays from the first version


# ---------------------------------------------------------------- small helpers
def frame_h():
    return P["frame_layers"] * P["layer_h"]


def _polys(g):
    if g is None or g.is_empty:
        return []
    return list(g.geoms) if hasattr(g, "geoms") else [g]


def extrude(poly, h, z0=0.0):
    """Extrude a shapely (Multi)Polygon to a mesh between z0 and z0+h."""
    meshes = [trimesh.creation.extrude_polygon(p.simplify(0.005), h) for p in _polys(poly)]
    m = trimesh.util.concatenate(meshes)
    m.apply_translation([0, 0, z0])
    return m


def safe_union(meshes):
    """Boolean-union clean (closed) meshes; messy ones are kept as overlapping
    shells, which Bambu Studio merges when slicing."""
    meshes = [m for m in meshes if m is not None and len(m.faces)]
    if len(meshes) == 1:
        return meshes[0]
    clean = [m for m in meshes if m.is_volume]
    messy = [m for m in meshes if not m.is_volume]
    out = []
    if clean:
        try:
            out.append(trimesh.boolean.union(clean, engine="manifold"))
        except Exception:
            out += clean
    return trimesh.util.concatenate(out + messy)


@functools.lru_cache(maxsize=256)
def text_polygon(text, height):
    """Name text as shapely polygons (bold sans), cap height ~= height."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath
    font = FontProperties(family="DejaVu Sans", weight="bold")
    shape = Polygon()
    for ring in TextPath((0, 0), text, size=10, prop=font).to_polygons():
        if len(ring) >= 3:
            shape = shape.symmetric_difference(Polygon(ring).buffer(0))  # even-odd fill
    s = height / TextPath((0, 0), "H", size=10, prop=font).get_extents().height
    return affinity.scale(shape, s, s, origin=(0, 0))


def fit_text(label, length):
    """Name text that fits a bar `length` long (shrinks a little if needed)."""
    h = P["text_h"]
    t = text_polygon(label, h)
    w = t.bounds[2] - t.bounds[0]
    if w > length - 6:
        h = max(5.0, h * (length - 6) / w)
        t = text_polygon(label, h)
    return t


def student_of(object_name):
    """Student name = first word of the object name.
    'ava ready body.stl_1' -> 'ava', 'Maya.stl' -> 'Maya',
    'Maya - rocket' -> 'Maya', 'Leo_star.stl' -> 'Leo'."""
    n = re.sub(r"(_\d+)$", "", object_name.strip())                 # Bambu copy suffix
    n = re.sub(r"\.(stl|obj|3mf|step|stp|ply|off|amf)(_\d+)?$", "", n, flags=re.I)
    cut = [i for i in (n.find(s) for s in (" ", "_", "-")) if i > 0]
    return (n[:min(cut)] if cut else n).strip()


def M2(A):
    """4x4 matrix -> shapely affine_transform parameters (XY only)."""
    return [A[0, 0], A[0, 1], A[1, 0], A[1, 1], A[0, 3], A[1, 3]]


def rot90():
    return trimesh.transformations.rotation_matrix(math.pi / 2, [0, 0, 1])


def translate(x, y):
    return trimesh.transformations.translation_matrix([x, y, 0])


# ---------------------------------------------------------------- outlines
def bed_footprint(meshes, z=0.1):
    """Outline (world XY) of meshes, cut at height z (default: first layer)."""
    shapes = []
    for m in meshes:
        if m.bounds[0][2] > z or m.bounds[1][2] < z:
            continue
        try:
            segs = trimesh.intersections.mesh_plane(m, [0, 0, 1], [0, 0, z])
            lines = [LineString(np.round(sg[:, :2], 3)) for sg in segs]
            shape = Polygon()
            for p in polygonize(unary_union([l for l in lines if l.length > 0])):
                shape = shape.symmetric_difference(Polygon(p.exterior))   # even-odd: keeps holes
            shape = shape.buffer(0)
            if not shape.is_empty and shape.area > 0.5:
                shapes.append(shape)
                continue
        except Exception:
            pass
        low = m.vertices[np.abs(m.vertices[:, 2] - z) < 0.3][:, :2]
        if z < 0.2 and len(low) >= 3:
            shapes.append(MultiPoint(low).convex_hull)
    return unary_union(shapes)


def physical_parts(meshes):
    """Split meshes into physical parts: shells whose 3D bounding boxes touch
    count as one part. Returns a list of lists of shells."""
    shells = []
    for m in meshes:
        shells += [s for s in m.split(only_watertight=False) if len(s.faces)] or [m]
    parent = list(range(len(shells)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    b = np.array([s.bounds for s in shells])
    for i in range(len(shells)):
        touch = np.all(b[i, 0] <= b[:, 1] + 0.01, axis=1) & np.all(b[:, 0] <= b[i, 1] + 0.01, axis=1)
        for j in np.nonzero(touch)[0]:
            if j > i:
                parent[find(i)] = find(j)
    groups = {}
    for i, s in enumerate(shells):
        groups.setdefault(find(i), []).append(s)
    return list(groups.values())


def hull_of(meshes):
    return unary_union([MultiPoint(m.vertices[:, :2]).convex_hull for m in meshes])


def needs_support(proj, obj):
    """Will this object get supports? Uses the object's own setting if set,
    else the project's. With 'auto' supports, only if it has real overhangs."""
    if proj.setting("enable_support", obj["id"]) != "1":
        return False
    stype = proj.setting("support_type", obj["id"]) or "auto"
    if "manual" in stype:        # only where you've painted support enforcers
        return False
    if "auto" not in stype:
        return True
    area = 0.0
    for m in obj["meshes"]:
        down = (m.face_normals[:, 2] < -0.87) & (m.triangles_center[:, 2] > 0.3)
        area += m.area_faces[down].sum()
    return area > 3.0


# ---------------------------------------------------------------- sprues
def sprue_poly(hit, e, q, L):
    """Sprue from `hit` on the bar/frame to a part L mm away in direction e
    (q = perpendicular): a bar, then a taper to the breakaway neck, which
    bites tab_bite into the part. Returns (polygon, runner part or None)."""
    R, root, neck = P["runner_w"] / 2, P["tab_root"] / 2, P["tab_neck"] / 2
    taper = 2.5
    s_neck = max(L - 0.4, 0.2)
    if L > taper + 0.5:
        prof = [(-0.3, R), (L - taper, R), (s_neck, neck), (L + P["tab_bite"], neck)]
    else:
        prof = [(-0.3, root), (s_neck, neck), (L + P["tab_bite"], neck)]
    pt = lambda s, u: (hit[0] + e[0] * s + q[0] * u, hit[1] + e[1] * s + q[1] * u)   # noqa: E731
    ring = [pt(s, w) for s, w in prof] + [pt(s, -w) for s, w in reversed(prof)]
    runner = None
    if L > taper + 0.5:
        runner = Polygon([pt(-0.3, R), pt(L - taper, R), pt(L - taper, -R), pt(-0.3, -R)])
    return Polygon(ring).buffer(0), runner


def connect_piece(piece, network, obstacles):
    """Straight sprues (1-3 depending on size) from the network to one part,
    on the side where they're shortest. [(polygon, runner, length)]"""
    minx, miny, maxx, maxy = piece.bounds
    best = None
    for d in [(0, -1), (0, 1), (-1, 0), (1, 0)]:          # from the part towards the network
        axis = 0 if d[0] == 0 else 1
        lo, hi = (minx, maxx) if axis == 0 else (miny, maxy)
        w = hi - lo
        n = 1 if w < 12 else (2 if w < 40 else 3)
        found = []
        for k in range(n):
            u = lo + w * (k + 1) / (n + 1)
            span = LineString([(u, miny - 1), (u, maxy + 1)] if axis == 0 else [(minx - 1, u), (maxx + 1, u)])
            inter = piece.intersection(span)
            if inter.is_empty:
                continue
            ib = inter.bounds
            c = {(0, -1): (u, ib[1]), (0, 1): (u, ib[3]), (-1, 0): (ib[0], u), (1, 0): (ib[2], u)}[d]
            hitg = network.intersection(LineString([c, (c[0] + d[0] * 1000, c[1] + d[1] * 1000)]))
            if hitg.is_empty:
                continue
            L = min(Point(c).distance(Point(p)) for g in _polys(hitg) if hasattr(g, "coords")
                    for p in g.coords) if any(hasattr(g, "coords") for g in _polys(hitg)) else \
                Point(c).distance(hitg)
            hit = (c[0] + d[0] * L, c[1] + d[1] * L)
            poly, runner = sprue_poly(hit, (-d[0], -d[1]), (-d[1], d[0]), L)
            # mustn't touch other parts, nor run alongside this one (away from the contact)
            if obstacles.intersects(poly) or \
                    poly.difference(Point(c).buffer(2.8)).buffer(-0.05).intersects(piece):
                continue
            found.append((poly, runner, L))
        if found:
            score = (n - len(found), sum(f[2] for f in found) / len(found))
            if best is None or score < best[0]:
                best = (score, found)
    if best:
        return best[1]
    # boxed in: one straight sprue at any angle to the nearest point of the network
    c, hit = nearest_points(piece, network)
    L = c.distance(hit)
    if L > 0.1:
        e = ((c.x - hit.x) / L, (c.y - hit.y) / L)
        poly, runner = sprue_poly((hit.x, hit.y), e, (-e[1], e[0]), L)
        if not obstacles.intersects(poly):
            return [(poly, runner, L)]
    return []


def make_sprues(network, meshes):
    """Sprues from `network` (name bar / frame outline) to every part.
    Returns (sprue polygons, first-layer pieces, unconnected pieces)."""
    pieces, part_of = [], []
    for k, part in enumerate(physical_parts(meshes)):
        for p in _polys(bed_footprint(part)):
            if p.area > 1.0:
                pieces.append(p)
                part_of.append(k)
    # sprues keep clear of other parts' low overhangs, so they can't fuse to them
    low = _polys(unary_union([bed_footprint(meshes, z) for z in (0.7, 1.3)] + pieces))
    order = sorted(range(len(pieces)), key=lambda k: pieces[k].distance(network))
    sprues, failed, connected = [], [], set()
    for k in order:
        piece = pieces[k]
        others = unary_union([p.buffer(0.8) for j, p in enumerate(pieces) if j != k] +
                             [l.buffer(0.5) for l in low if not l.intersects(piece)])
        found = connect_piece(piece, network, others)
        if not found:
            failed.append((part_of[k], piece))
            continue
        connected.add(part_of[k])
        for poly, runner, _ in found:
            sprues.append(poly)
            if runner is not None:
                network = network.union(runner)     # later parts may join this runner
    return sprues, pieces, [p for part, p in failed if part not in connected]


def tray_meshes(label, tag_poly, text, sprues):
    """(name tag mesh, sprues mesh) for a student."""
    th = P["text_layers"] * P["layer_h"]
    tag = safe_union([extrude(tag_poly, frame_h()), extrude(text, th, frame_h() - 0.01)])
    sp = extrude(unary_union(sprues), frame_h()) if sprues else None
    return [(label + TAG, tag)] + ([(label + SPRUES, sp)] if sp is not None else [])


# ---------------------------------------------------------------- arranging
class Bin:
    """One plate's free space (MaxRects, bottom-left placement)."""

    def __init__(self, W, H, blocked=()):
        self.free = [(0.0, 0.0, W, H)]
        for r in blocked:
            self.take(r)

    def find(self, w, h):
        best = None
        for fx, fy, fw, fh in self.free:
            for rot, (ww, hh) in ((False, (w, h)), (True, (h, w))):
                if ww <= fw + 1e-6 and hh <= fh + 1e-6:
                    score = (fy + hh, fx)
                    if best is None or score < best[0]:
                        best = (score, (fx, fy, ww, hh, rot))
        return best[1] if best else None

    def take(self, r):
        x, y, w, h = r
        out = []
        for f in self.free:
            fx, fy, fw, fh = f
            if x >= fx + fw or x + w <= fx or y >= fy + fh or y + h <= fy:
                out.append(f)
                continue
            if x > fx:
                out.append((fx, fy, x - fx, fh))
            if x + w < fx + fw:
                out.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy:
                out.append((fx, fy, fw, y - fy))
            if y + h < fy + fh:
                out.append((fx, y + h, fw, fy + fh - y - h))
        self.free = [a for i, a in enumerate(out) if a[2] > 0.5 and a[3] > 0.5 and not any(
            j != i and b[0] <= a[0] and b[1] <= a[1] and b[0] + b[2] >= a[0] + a[2]
            and b[1] + b[3] >= a[1] + a[3] and (b != a or j < i) for j, b in enumerate(out))]


def make_unit(obj, pad):
    """An object, turned so its long side runs along X. L maps world -> unit
    coordinates (unit's bounding box starts at 0,0)."""
    v = np.vstack([m.vertices for m in obj["meshes"]])
    ext = np.ptp(v[:, :2], axis=0)
    R = rot90() if ext[1] > ext[0] * 1.15 else np.eye(4)
    vr = v @ R[:3, :3].T
    lo, hi = vr.min(0), vr.max(0)
    L = translate(-lo[0], -lo[1]) @ R
    return dict(obj=obj, L=L, w=hi[0] - lo[0], d=hi[1] - lo[1], pad=pad)


def build_strip(label, units):
    """Two rows of parts with the name bar between them (strip coordinates).
    Sets each unit's 'L' to its final strip position; returns the strip."""
    g, gap = P["gap"], P["part_gap"]

    def row_len(r):
        return sum(u["w"] for u in r) + sum(gap + a["pad"] + b["pad"] for a, b in zip(r, r[1:]))

    # deepest parts together in one row, so the other row stays shallow
    top, bot = [], []
    half = row_len(units) / 2
    for u in sorted(units, key=lambda u: -u["d"]):
        (top if row_len(top) < half else bot).append(u)
    text = text_polygon(label, P["text_h"])
    W = max(row_len(top), row_len(bot), text.bounds[2] - text.bounds[0] + 8)
    dB = max((u["d"] for u in bot), default=0.0)
    dT = max((u["d"] for u in top), default=0.0)
    y0 = dB + g if bot else 0.0
    y1 = y0 + P["plate_d"]
    for r, is_top in ((top, True), (bot, False)):
        x = (W - row_len(r)) / 2
        for i, u in enumerate(r):
            y = y1 + g if is_top else y0 - g - u["d"]
            u["L"] = translate(x, y) @ u["L"]
            x += u["w"] + (gap + u["pad"] + r[i + 1]["pad"] if i + 1 < len(r) else 0)
    H = y1 + (g + dT if top else 0.0)
    tb = text.bounds
    text = affinity.translate(text, W / 2 - (tb[0] + tb[2]) / 2, (y0 + y1) / 2 - (tb[1] + tb[3]) / 2)
    pad = P["group_gap"] / 2 + max(u["pad"] for u in units)
    return dict(label=label, units=units, W=W, H=H, pad=pad, bar=box(0, y0, W, y1), text=text)


def pack(strips, BW, BH, blocked):
    """First-fit onto as few plates as possible. Sets plate/spot/rot on each
    strip; returns (number of plates, strips that fit nowhere)."""
    bins, left = [], []
    for s in sorted(strips, key=lambda s: (-max(s["W"], s["H"]), -s["W"] * s["H"])):
        w, h = s["W"] + 2 * s["pad"], s["H"] + 2 * s["pad"]
        for i in range(len(bins) + 1):
            if i == len(bins):
                b = Bin(BW, BH, blocked)
                if b.find(w, h) is None:
                    left.append(s)
                    break
                bins.append(b)
            spot = bins[i].find(w, h)
            if spot:
                x, y, ww, hh, rot = spot
                bins[i].take((x, y, ww, hh))
                s.update(plate=str(i + 1), spot=(x, y), rot=rot)
                break
    return len(bins), left


def arrange(proj, objs):
    """Group objects by student into strips and pack them onto as few plates
    as possible, trying several strip lengths. Moves the objects.
    Returns (strips with plate + world transform S, n_plates, problems)."""
    bx0, by0, bx1, by1 = proj.bed_size()
    E = P["edge"]
    BW, BH = bx1 - bx0 - 2 * E, by1 - by0 - 2 * E
    excl = proj.exclusion()
    blocked = []
    if not excl.is_empty:
        ex = excl.bounds
        blocked.append((ex[0] - bx0 - 2 * E, ex[1] - by0 - 2 * E, ex[2] - ex[0] + 2 * E, ex[3] - ex[1] + 2 * E))

    students = {}
    for o in objs:
        name = student_of(o["name"])
        students.setdefault(name.lower(), (name, []))[1].append(o)
    base = {key: (label, [make_unit(o, P["support_gap"] if o["support"] else 0.0) for o in os_])
            for key, (label, os_) in students.items()}

    def total(key):
        return sum(u["w"] + P["part_gap"] + 2 * u["pad"] for u in base[key][1])

    def layout(kmap):
        """Student `key` split into kmap[key] strips (rows of about equal length)."""
        strips = []
        for key in sorted(base):
            label, units = base[key]
            units = [dict(u) for u in units]
            k = min(kmap[key], len(units))
            groups = [[] for _ in range(k)]
            for i, u in enumerate(sorted(units, key=lambda u: -u["w"])):
                groups[i % k].append(u)
            strips += [build_strip(label, g) for g in groups if g]
        n, left = pack(strips, BW, BH, blocked)
        area = sum((s["W"] + 2 * s["pad"]) * (s["H"] + 2 * s["pad"]) for s in strips)
        # fewest plates first; then fewest trays (a student is split only if it saves a plate)
        return (len(left), n, len(strips), area), strips, n, left

    # try a range of row lengths for everyone, then merge split students back where possible
    longest = max(BW, BH) - P["group_gap"] - 2 * P["support_gap"]
    kmin = {key: max(1, math.ceil(total(key) / (2 * longest))) for key in base}
    best = None
    for f in (1.0, 0.85, 0.7, 0.6, 0.5, 0.42, 0.35):
        kmap = {key: max(kmin[key], math.ceil(total(key) / (2 * longest * f))) for key in base}
        r = layout(kmap)
        if best is None or r[0] < best[0][0]:
            best = (r, kmap)
    (score, strips, n, left), kmap = best
    improved = True
    while improved:
        improved = False
        for key in sorted(base, key=lambda k: -kmap[k]):
            if kmap[key] > kmin[key]:
                trial = dict(kmap, **{key: kmap[key] - 1})
                r = layout(trial)
                if r[0][:2] <= score[:2]:
                    (score, strips, n, left), kmap, improved = r, trial, True

    problems = 0
    for s in left:      # can't be placed: leave them where they are, on a plate of their own
        print(f"  ! {s['label']}: a group of {s['W']:.0f} x {s['H']:.0f} mm doesn't fit on a plate - "
              "left where it was, on its own plate")
        problems += 1
        s.update(plate=str(n + 1), S=None)
    n += 1 if left else 0
    for s in strips:
        if s in left:
            continue
        ox, oy = proj.plate_origin(s["plate"], n)
        x, y = s["spot"]
        X, Y = ox + bx0 + E + x + s["pad"], oy + by0 + E + y + s["pad"]
        s["S"] = translate(X + s["H"], Y) @ rot90() if s["rot"] else translate(X, Y)
        for u in s["units"]:
            A = s["S"] @ u["L"]
            proj.move_object(u["obj"]["id"], A)
            for m in u["obj"]["meshes"]:
                m.apply_transform(A)
    return strips, n, problems


# ---------------------------------------------------------------- checks + preview
def check(proj, built):
    """Trays must stay on the plate, out of the no-print corner, and clear of
    other students' parts and trays."""
    problems = 0
    bx0, by0, bx1, by1 = proj.bed_size()
    for i, a in enumerate(built):
        ox, oy = proj.plate_origin(a["plate"])
        tb = unary_union([a["tray"], a["hull"]]).bounds
        if tb[0] < ox + bx0 or tb[1] < oy + by0 or tb[2] > ox + bx1 or tb[3] > oy + by1:
            print(f"  ! Plate {a['plate']} · {a['label']}: goes off the edge of the plate")
            problems += 1
        excl = affinity.translate(proj.exclusion(), ox, oy)
        if not excl.is_empty and a["tray"].buffer(2).intersects(excl):
            print(f"  ! Plate {a['plate']} · {a['label']}: runs into the printer's no-print corner")
            problems += 1
        for b in built[i + 1:]:
            if a["plate"] == b["plate"] and (a["tray"].intersects(b["tray"]) or
                                             a["tray"].intersects(b["hull"]) or
                                             b["tray"].intersects(a["hull"])):
                print(f"  ! Plate {a['plate']}: {a['label']} and {b['label']} run into each other")
                problems += 1
    return problems


def save_plate_preview(built, origin, bed, path, title):
    """Top-down picture of one plate: parts, name tags, sprues."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import PathPatch, Rectangle
    from matplotlib.path import Path as MPath

    fig, ax = plt.subplots(figsize=(8, 8))

    def patch(geom, **kw):
        for p in _polys(geom):
            verts, codes = [], []
            for ring in [p.exterior, *p.interiors]:
                c = list(ring.coords)
                verts += c
                codes += [MPath.MOVETO] + [MPath.LINETO] * (len(c) - 2) + [MPath.CLOSEPOLY]
            ax.add_patch(PathPatch(MPath(verts, codes), **kw))

    ox, oy = origin
    ax.add_patch(Rectangle((ox + bed[0], oy + bed[1]), bed[2] - bed[0], bed[3] - bed[1],
                           fill=False, ec="#999", ls="--"))
    colors = ["#4c8bd6", "#5bb36a", "#c9567b", "#8a6ad1", "#d1a93a", "#3ab0b0"]
    for i, b in enumerate(built):
        c = colors[i % len(colors)]
        patch(b["hull"], fc=c, ec="none", alpha=0.25)
        patch(b["tag"], fc="#b9c2cc", ec="#4a5562", lw=0.6)
        for s in b["sprues"]:
            patch(s, fc="#e8833a", ec="#a0521c", lw=0.4)
        for p in b["pieces"]:
            patch(p, fc=c, ec="#222", lw=0.5)
        patch(b["text"], fc="#2b2f36", ec="none")
    ax.set_xlim(ox + bed[0] - 5, ox + bed[2] + 5)
    ax.set_ylim(oy + bed[1] - 5, oy + bed[3] + 5)
    ax.set_aspect("equal")
    ax.set_title(f"{title}  (shaded = part seen from above, solid = first layer, orange = sprues)",
                 fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------- the three modes
def _load(proj):
    """Objects with their printed meshes; also tells whether trays exist."""
    objs = proj.objects()
    for o in objs:
        o["meshes"] = [p["mesh"] for p in o["parts"] if p["mesh"] is not None
                       and not p["name"].endswith((TAG, SPRUES, LEGACY))]
        o["tag"] = next((p for p in o["parts"] if p["name"].endswith(TAG)), None)
        o["sprue_part"] = next((p for p in o["parts"] if p["name"].endswith(SPRUES)), None)
        o["legacy"] = any(p["name"].endswith(LEGACY) for p in o["parts"])
    return [o for o in objs if o["meshes"] or o["tag"]]


def mode_arrange(proj, objs):
    for o in objs:
        o["support"] = needs_support(proj, o)
    n_sup = sum(o["support"] for o in objs)
    if n_sup:
        print(f"{n_sup} of {len(objs)} objects will get supports - they get extra room.")
    strips, n, problems = arrange(proj, objs)
    # plates: list the students on each
    proj.set_plates([(", ".join(dict.fromkeys(s["label"] for s in strips if s["plate"] == str(i + 1))),
                      [u["obj"]["id"] for s in strips if s["plate"] == str(i + 1) for u in s["units"]])
                     for i in range(n)])
    built = []
    for s in strips:
        if s["S"] is None:
            continue
        A = M2(s["S"])
        bar = affinity.affine_transform(s["bar"], A)
        text = affinity.affine_transform(s["text"], A)
        meshes = [m for u in s["units"] for m in u["obj"]["meshes"]]
        sprues, pieces, lonely = make_sprues(bar, meshes)
        settings = {"brim_type": "no_brim"}
        if any(u["obj"]["support"] for u in s["units"]):
            settings["enable_support"] = "1"
        proj.assemble(s["label"], [u["obj"]["id"] for u in s["units"]],
                      tray_meshes(s["label"], bar, text, sprues), s["plate"], settings)
        built.append(dict(plate=s["plate"], label=s["label"], objs=[u["obj"] for u in s["units"]],
                          tag=bar, text=text, sprues=sprues, pieces=pieces, lonely=lonely,
                          tray=unary_union([bar] + sprues), hull=hull_of(meshes)))
    return built, problems


def mode_keep_layout(proj, objs):
    """Frame each student's parts where they are (nothing moves)."""
    g, F = P["gap"], P["frame_w"]
    groups = {}
    for o in objs:
        label = student_of(o["name"])
        groups.setdefault((o["plate"], label.lower()), (label, []))[1].append(o)
    built = []
    for (plate, _), (label, os_) in sorted(groups.items()):
        meshes = [m for o in os_ for m in o["meshes"]]
        b = np.array([m.bounds for m in meshes])
        x0, y0 = b[:, 0, 0].min() - g, b[:, 0, 1].min() - g
        x1, y1 = b[:, 1, 0].max() + g, b[:, 1, 1].max() + g
        text = fit_text(label, x1 - x0 + 2 * F)
        tw = text.bounds[2] - text.bounds[0]
        if tw > x1 - x0 + 2 * F - 6:
            grow = (tw - (x1 - x0 + 2 * F - 6)) / 2
            x0, x1 = x0 - grow, x1 + grow
        plate_d = max(P["plate_d"], text.bounds[3] - text.bounds[1] + 5)
        frame = box(x0 - F, y0 - plate_d, x1 + F, y1 + F).difference(box(x0, y0, x1, y1))
        tb = text.bounds
        text = affinity.translate(text, (x0 + x1) / 2 - (tb[0] + tb[2]) / 2,
                                  y0 - plate_d / 2 - (tb[1] + tb[3]) / 2)
        sprues, pieces, lonely = make_sprues(frame, meshes)
        proj.assemble(label, [o["id"] for o in os_], tray_meshes(label, frame, text, sprues), plate,
                      {"brim_type": "no_brim"})
        built.append(dict(plate=plate, label=label, objs=os_, tag=frame, text=text, sprues=sprues,
                          pieces=pieces, lonely=lonely, tray=unary_union([frame] + sprues),
                          hull=hull_of(meshes)))
    return built, 0


def mode_tweak(proj, objs):
    """Keep everything where it is; rebuild each student's sprues from their
    name tag to wherever their parts are now."""
    built, problems = [], 0
    for o in objs:
        if o["tag"] is None:
            print(f"  ! '{o['name']}' has no name tag, so it's left as it is. To include it, add it "
                  "to the original project and run that instead.")
            problems += 1
            continue
        label = o["tag"]["name"][:-len(TAG)]
        tag_outline = bed_footprint([o["tag"]["mesh"]])
        sprues, pieces, lonely = make_sprues(tag_outline, o["meshes"])
        if sprues:
            proj.replace_part(o["id"], o["sprue_part"]["id"] if o["sprue_part"] else None,
                              label + SPRUES, extrude(unary_union(sprues), frame_h()))
        built.append(dict(plate=o["plate"], label=label, objs=[o], tag=tag_outline,
                          text=Polygon(), sprues=sprues, pieces=pieces, lonely=lonely,
                          tray=unary_union([tag_outline] + sprues), hull=hull_of(o["meshes"])))
    return built, problems


def process(path, out=None, keep_layout=False, preview_dir=None):
    """Run on a saved project. Picks the mode, writes the result.
    Returns dict(out, mode, problems)."""
    path = Path(path)
    proj = BambuProject(path)
    objs = _load(proj)
    if not objs:
        raise SystemExit("No printable objects found in the project.")
    if any(o["legacy"] for o in objs):
        raise SystemExit("This file was made by an older version of the sprue tool. "
                         "Run it on the original project instead.")

    if any(o["tag"] for o in objs):
        mode = "tweak"
        out = Path(out) if out else path
        print("This project already has sprues: TWEAK mode - keeping every part where it is "
              "and rebuilding the sprues.")
        built, problems = mode_tweak(proj, objs)
    else:
        mode = "keep-layout" if keep_layout else "arrange"
        out = Path(out) if out else path.with_name(f"{path.stem} sprues.3mf")
        if out.resolve() == path.resolve():
            raise SystemExit("Refusing to overwrite the original project; pick another output name.")
        built, problems = (mode_keep_layout if keep_layout else mode_arrange)(proj, objs)

    for b in sorted(built, key=lambda b: (int(b["plate"]), b["label"].lower())):
        print(f"Plate {b['plate']} · {b['label']}: {sum(len(o['meshes']) for o in b['objs'])} "
              f"part(s), {len(b['sprues'])} sprue(s)")
        for p in b["lonely"]:
            c = p.centroid
            print(f"  ! {b['label']}: a part at ({c.x:.0f}, {c.y:.0f}) has no sprue (boxed in by "
                  "other parts) - move it a little, save, and run again")
            problems += 1
    problems += check(proj, built)

    if mode == "tweak" and out.resolve() == path.resolve():
        shutil.copy2(path, path.with_name(f"{path.stem} (before tweak).3mf"))
    proj.save(out)
    if preview_dir:
        Path(preview_dir).mkdir(parents=True, exist_ok=True)
        for plate in sorted({b["plate"] for b in built}, key=int):
            save_plate_preview([b for b in built if b["plate"] == plate], proj.plate_origin(plate),
                               proj.bed_size(), Path(preview_dir) / f"plate_{plate}.png", f"Plate {plate}")
    return dict(out=out, mode=mode, problems=problems)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", help="saved Bambu Studio project (.3mf)")
    ap.add_argument("-o", "--out", help="output file (default: '<project> sprues.3mf'; "
                                        "in tweak mode the file itself, with a backup)")
    ap.add_argument("--keep-layout", action="store_true",
                    help="don't arrange: put a frame around each student's parts where they are")
    ap.add_argument("--previews", action="store_true", help="also save top-down PNGs of each plate")
    ap.add_argument("--no-open", action="store_true", help="don't open the result in Bambu Studio")
    ap.add_argument("--layer-h", type=float, default=P["layer_h"], help="layer height in mm (default 0.2)")
    ap.add_argument("--frame-layers", type=int, default=P["frame_layers"],
                    help="name bar / sprue height in layers (default 2)")
    args = ap.parse_args()
    P.update(layer_h=args.layer_h, frame_layers=args.frame_layers)

    src = Path(args.project)
    out = Path(args.out) if args.out else None
    previews = None
    if args.previews:
        base = out or (src if "sprues" in src.stem else src.with_name(f"{src.stem} sprues.3mf"))
        previews = base.with_name(f"{base.stem} previews")
    r = process(src, out, keep_layout=args.keep_layout, preview_dir=previews)
    print(f"Wrote {r['out']}" + (f"  (previews in {previews})" if previews else ""))
    if r["problems"]:
        print(f"{r['problems']} problem(s) above - check them in Bambu Studio before slicing.")
    if not args.no_open and sys.platform == "darwin":
        import subprocess
        subprocess.run(["open", "-a", "BambuStudio", str(r["out"])], check=False)


if __name__ == "__main__":
    main()
