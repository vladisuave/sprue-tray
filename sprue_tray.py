#!/usr/bin/env python3
"""
sprue_tray.py - add model-kit style "sprue" trays to a class print job.

Main workflow (saved Bambu Studio project):
  1. In Bambu Studio, lay out each student's parts in their own area of a
     plate (leave ~10 mm around each group, ~20 mm in front for the name),
     over as many plates as needed. Object names start with the student's
     name ("Maya rocket.stl", "ava ready body.stl_1", "Leo_star").
  2. Save the project.
  3. python3 sprue_tray.py "Period 1.3mf"
     For each student on each plate this draws a frame around their parts
     with their name on the front, joins every part to the nearest side of
     the frame with breakaway sprues, and assembles parts + tray into one
     object named after the student. Nothing is moved or deleted.
     Writes "Period 1 sprues.3mf" (printer/filament settings kept) plus
     top-down previews, and opens it in Bambu Studio.
  4. Check the trays in Bambu Studio, slice, print.

Older mode (packs parts into new trays; parts are re-arranged):
    python3 sprue_tray.py students/ -o trays/          # students/<Name>/*.stl
    python3 sprue_tray.py --name "Maya" part1.stl part2.stl -o trays/
"""

import argparse
import math
import re
import sys
from pathlib import Path

import numpy as np
import trimesh
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

# ---------------------------------------------------------------- settings
P = dict(
    gap=2.5,            # air gap between a part and the runner below it
    spacing=4.0,        # space between neighbouring parts in a row
    layer_h=0.2,        # slicer layer height (first layer too)
    frame_layers=2,     # frame, runners, name plate and tabs: this many layers tall
    frame_w=5.0,        # width of the outer frame bars (wide = stiffer at 2 layers)
    runner_w=3.5,       # width of the runners between rows
    plate_d=12.0,       # depth (Y) of the name plate along the front
    text_h=7.0,         # cap height of the name text
    text_layers=2,      # name stands up this many layers above the plate
    tab_root=2.2,       # tab width where it meets the runner
    tab_neck=0.8,       # tab width where it meets the part (break point)
    tab_bite=0.4,       # how far the tab overlaps into the part
    max_inner_w=150.0,  # max width of the packed parts area
    bed=256.0,          # bed size, for the fit warning (A1 mini: 180)
)

MODEL_EXT = {".stl", ".obj", ".3mf", ".glb", ".gltf", ".ply", ".off"}


# ---------------------------------------------------------------- helpers
def frame_h():
    return P["frame_layers"] * P["layer_h"]


def extrude(poly, h, z0=0.0):
    """Extrude a shapely (Multi)Polygon to a mesh between z0 and z0+h."""
    polys = poly.geoms if isinstance(poly, MultiPolygon) else [poly]
    meshes = [trimesh.creation.extrude_polygon(p.simplify(0.005), h) for p in polys if not p.is_empty]
    m = trimesh.util.concatenate(meshes)
    m.apply_translation([0, 0, z0])
    return m


def safe_union(meshes):
    """Boolean-union the clean (closed) meshes; any messy mesh is kept as an
    overlapping shell, which Bambu Studio / OrcaSlicer merge when slicing."""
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


def load_parts(files):
    """Load model files and split them into physical parts.

    A Tinkercad export is often one file with several shells. Shells whose
    3D bounding boxes touch are treated as one part (overlapping shapes);
    separate ones become separate parts. Each part is dropped onto the bed.
    """
    parts = []
    for f in files:
        loaded = f if isinstance(f, trimesh.Trimesh) else trimesh.load(str(f), force="mesh")
        shells = [s for s in loaded.split(only_watertight=False) if len(s.faces) > 0]
        parts += _group_shells(shells)
    return parts


def _group_shells(shells):
    # group shells by overlapping bounding boxes (union-find)
    n = len(shells)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    eps = 0.01
    bounds = [s.bounds for s in shells]
    for i in range(n):
        for j in range(i + 1, n):
            a, b = bounds[i], bounds[j]
            if np.all(a[0] <= b[1] + eps) and np.all(b[0] <= a[1] + eps):
                parent[find(i)] = find(j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(shells[i])

    parts = []
    for g in groups.values():
        m = safe_union(g)
        m.apply_translation([0, 0, -m.bounds[0][2]])  # sit on the bed
        parts.append(m)
    return parts


def footprint(mesh):
    """Shape of the part where it touches the bed (first layer)."""
    from shapely.ops import polygonize
    try:
        segs = trimesh.intersections.mesh_plane(mesh, [0, 0, 1], [0, 0, 0.1])
        shape = Polygon()
        lines = [LineString(np.round(sg[:, :2], 3)) for sg in segs]
        lines = [l for l in lines if l.length > 0]
        for p in polygonize(unary_union(lines)):
            shape = shape.symmetric_difference(Polygon(p.exterior))  # even-odd: keeps holes
        shape = shape.buffer(0)
        if not shape.is_empty and shape.area > 0.5:
            return shape
    except Exception:
        pass
    return Polygon(mesh.vertices[:, :2]).convex_hull


def orient_long_side_x(mesh):
    """If a part is deeper than it is wide, turn it 90 degrees so rows pack well.
    (Only quarter turns, so students still recognise their parts.)"""
    ext = mesh.extents
    if ext[1] > ext[0] * 1.15:
        mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [0, 0, 1]))
    return mesh


def text_polygon(text, height):
    """Name text as shapely polygons (bold sans), cap height ~= height."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath

    tp = TextPath((0, 0), text, size=10, prop=FontProperties(family="DejaVu Sans", weight="bold"))
    shape = Polygon()
    for ring in tp.to_polygons():
        if len(ring) >= 3:
            shape = shape.symmetric_difference(Polygon(ring).buffer(0))  # even-odd fill
    cap = TextPath((0, 0), "H", size=10, prop=FontProperties(family="DejaVu Sans", weight="bold"))
    cap_h = cap.get_extents().height
    s = height / cap_h
    return affinity.scale(shape, s, s, origin=(0, 0))


def tab_poly(x, y_root, y_part):
    """Tapered tab from the runner edge (y_root) up into the part (y_part)."""
    r, k = P["tab_root"] / 2, P["tab_neck"] / 2
    y0 = y_root - 0.3                    # bite into the runner
    y1 = y_part + P["tab_bite"]          # bite into the part
    y_neck = y_part - 0.4                # narrowest point just outside the part
    return Polygon([(x - r, y0), (x + r, y0), (x + k, y_neck), (x + k, y1),
                    (x - k, y1), (x - k, y_neck)])


def contact_y(fp, x, y_root):
    """Lowest point of footprint fp along the vertical line at x (None if missed)."""
    line = LineString([(x, y_root - 1), (x, y_root + 1000)])
    hit = fp.intersection(line)
    if hit.is_empty:
        return None
    return hit.bounds[1]



# ---------------------------------------------------------------- Bambu Studio project, sprues added in place
NS_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
NS_PROD = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
TRAY_SUFFIX = " sprue tray"   # name of the added part; also how a re-run is detected


def _xf(text):
    """3MF transform string -> 4x4 matrix (3MF uses row vectors)."""
    if not text:
        return np.eye(4)
    m = [float(v) for v in text.split()]
    return np.array([[m[0], m[3], m[6], m[9]],
                     [m[1], m[4], m[7], m[10]],
                     [m[2], m[5], m[8], m[11]],
                     [0, 0, 0, 1]])


def _xf_str(M):
    """4x4 matrix -> 3MF transform string."""
    v = [M[0, 0], M[1, 0], M[2, 0], M[0, 1], M[1, 1], M[2, 1],
         M[0, 2], M[1, 2], M[2, 2], M[0, 3], M[1, 3], M[2, 3]]
    return " ".join(f"{x:.9g}" for x in v)


def _matrix_str(M):
    """4x4 matrix -> Bambu's model_settings 'matrix' value (row-major, 16 numbers)."""
    return " ".join(f"{x:.17g}" for x in np.asarray(M).flatten())


def student_of(object_name):
    """Student name = first word of the object name.
    'ava ready body.stl_1' -> 'ava', 'Maya.stl' -> 'Maya',
    'Maya - rocket' -> 'Maya', 'Leo_star.stl' -> 'Leo'."""
    n = re.sub(r"(_\d+)$", "", object_name.strip())                 # Bambu copy suffix
    n = re.sub(r"\.(stl|obj|3mf|step|stp|ply|off|amf)(_\d+)?$", "", n, flags=re.I)
    cut = [i for i in (n.find(s) for s in (" ", "_", "-")) if i > 0]
    return (n[:min(cut)] if cut else n).strip()


class BambuProject:
    """A saved Bambu Studio project (.3mf), read and re-written in place.

    Everything in the archive is kept byte-for-byte except the files that
    describe objects: 3D/3dmodel.model, its .rels, Metadata/model_settings.config
    (and cut_information.xml, dropped when objects are assembled).
    """

    MODEL = "3D/3dmodel.model"
    RELS = "3D/_rels/3dmodel.model.rels"
    CONFIG = "Metadata/model_settings.config"

    def __init__(self, path):
        import zipfile
        from lxml import etree
        self.path = Path(path)
        with zipfile.ZipFile(path) as z:
            self.infos = z.infolist()
            self.files = {i.filename: z.read(i.filename) for i in self.infos}
        if self.CONFIG not in self.files:
            raise SystemExit(f"{path} is not a saved Bambu Studio project "
                             "(no Metadata/model_settings.config). Save it from Bambu Studio first.")
        self.model = etree.fromstring(self.files[self.MODEL])
        self.config = etree.fromstring(self.files[self.CONFIG])
        self._docs = {}
        self.new_files = {}

    # ---------- reading
    def _doc(self, p):
        from lxml import etree
        p = p.lstrip("/")
        if p not in self._docs:
            self._docs[p] = self.model if p == self.MODEL else etree.fromstring(self.files[p])
        return self._docs[p]

    def _mesh(self, p, oid):
        for o in self._doc(p).iter(f"{{{NS_CORE}}}object"):
            if o.get("id") == str(oid):
                mesh = o.find(f"{{{NS_CORE}}}mesh")
                v = np.array([[float(e.get("x")), float(e.get("y")), float(e.get("z"))]
                              for e in mesh.iter(f"{{{NS_CORE}}}vertex")])
                t = np.array([[int(e.get("v1")), int(e.get("v2")), int(e.get("v3"))]
                              for e in mesh.iter(f"{{{NS_CORE}}}triangle")])
                return trimesh.Trimesh(v, t, process=False)
        raise KeyError(f"object {oid} not found in {p}")

    def _cfg_object(self, oid):
        for o in self.config.findall("object"):
            if o.get("id") == str(oid):
                return o
        return None

    def plates(self):
        """plate id -> (name, [object ids])"""
        out = {}
        for pl in self.config.findall("plate"):
            md = {m.get("key"): m.get("value") for m in pl.findall("metadata")}
            ids = []
            for inst in pl.findall("model_instance"):
                im = {m.get("key"): m.get("value") for m in inst.findall("metadata")}
                ids.append(im.get("object_id"))
            pid = md.get("plater_id", "1")
            out[pid] = (md.get("plater_name") or f"Plate {pid}", ids)
        return out

    def objects(self):
        """Every printable object on the build plate, with its parts in world coordinates."""
        plate_of = {oid: pid for pid, (_, ids) in self.plates().items() for oid in ids}
        tops = {o.get("id"): o for o in self.model.iter(f"{{{NS_CORE}}}object")}
        out = []
        for item in self.model.iter(f"{{{NS_CORE}}}item"):
            if item.get("printable") == "0":
                continue
            oid = item.get("objectid")
            top, cfg = tops[oid], self._cfg_object(oid)
            subtype, pname = {}, {}
            if cfg is not None:
                for part in cfg.findall("part"):
                    subtype[part.get("id")] = part.get("subtype", "normal_part")
                    pname[part.get("id")] = next((m.get("value") for m in part.findall("metadata")
                                                  if m.get("key") == "name"), "")
            name = next((m.get("value") for m in (cfg.findall("metadata") if cfg is not None else [])
                         if m.get("key") == "name"), None) or top.get("name") or f"Object {oid}"
            world = _xf(item.get("transform"))
            meshes = []
            comps = top.find(f"{{{NS_CORE}}}components")
            if comps is None:
                m = self._mesh(self.MODEL, oid)
                m.apply_transform(world)
                meshes.append(m)
            else:
                for c in comps.findall(f"{{{NS_CORE}}}component"):
                    cid = c.get("objectid")
                    if subtype.get(cid, "normal_part") != "normal_part":
                        continue  # modifier / negative part / blocker: not printed
                    m = self._mesh(c.get(f"{{{NS_PROD}}}path") or self.MODEL, cid)
                    m.apply_transform(world @ _xf(c.get("transform")))
                    meshes.append(m)
            if any(n.endswith(TRAY_SUFFIX) for n in pname.values()) or name.endswith(TRAY_SUFFIX):
                raise SystemExit(f"'{name}' already has a sprue tray. Run this on the project "
                                 "*before* sprues were added.")
            if meshes:
                out.append(dict(id=oid, name=name, plate=plate_of.get(oid, "1"),
                                world=world, meshes=meshes))
        return out

    def bed_size(self):
        import json
        try:
            s = json.loads(self.files["Metadata/project_settings.config"])
            pts = [tuple(float(v) for v in p.split("x")) for p in s["printable_area"]]
            xs, ys = zip(*pts)
            return min(xs), min(ys), max(xs), max(ys)
        except Exception:
            return 0.0, 0.0, P["bed"], P["bed"]

    def exclusion(self):
        """Bed areas the printer won't print on (e.g. P1S/X1 front-left corner)."""
        import json
        try:
            s = json.loads(self.files["Metadata/project_settings.config"])
            pts = [tuple(float(v) for v in p.split("x")) for p in s.get("bed_exclude_area", [])]
            return Polygon(pts) if len(pts) >= 3 else Polygon()
        except Exception:
            return Polygon()

    def plate_origin(self, plate_id):
        """World XY of a plate's corner. Bambu lays plates out in a grid,
        ceil(sqrt(n)) columns, 20% gap between plates."""
        n = max(len(self.plates()), 1)
        cols = math.ceil(math.sqrt(n))
        x0, y0, x1, y1 = self.bed_size()
        i = int(plate_id) - 1
        return (i % cols) * (x1 - x0) * 1.2, -(i // cols) * (y1 - y0) * 1.2

    # ---------- writing
    def _next_id(self):
        ids = [0]
        for d in [self.model] + [self._doc(p) for p in self.files if p.startswith("3D/Objects/")]:
            ids += [int(o.get("id")) for o in d.iter(f"{{{NS_CORE}}}object")]
        ids += [int(o.get("id")) for o in self.config.iter("object")]
        ids += [int(p.get("id")) for p in self.config.iter("part")]
        self._id = getattr(self, "_id", max(ids)) + 1
        return self._id

    def add_tray(self, label, tray_mesh, plate_id, merge_ids):
        """Add one object for a student: the tray part, plus (when merge_ids is
        given) every part of those objects, which are then removed. Nothing
        moves: each part's world position is kept exactly."""
        import copy
        import uuid
        from lxml import etree
        E = lambda tag: f"{{{NS_CORE}}}{tag}"
        res = self.model.find(E("resources"))
        build = self.model.find(E("build"))

        # object origin: centre of the tray, on the bed
        b = tray_mesh.bounds
        T = np.eye(4)
        T[:3, 3] = [(b[0][0] + b[1][0]) / 2, (b[0][1] + b[1][1]) / 2, 0.0]
        Tinv = np.linalg.inv(T)

        # the tray mesh, in its own sub-model file
        part_id, top_id = self._next_id(), self._next_id()
        local = tray_mesh.copy()
        local.apply_transform(Tinv)
        sub_path = f"3D/Objects/object_{top_id}.model"
        while sub_path in self.files or sub_path in self.new_files:
            sub_path = sub_path.replace(".model", "_1.model")
        self.new_files[sub_path] = _model_xml(part_id, local)

        top = etree.SubElement(res, E("object"), {"id": str(top_id),
                                                  f"{{{NS_PROD}}}UUID": str(uuid.uuid4()),
                                                  "type": "model"})
        comps = etree.SubElement(top, E("components"))
        cfg_obj = etree.Element("object", id=str(top_id))
        parts_cfg, assemble = [], []

        first_cfg = None
        tops = {o.get("id"): o for o in res.findall(E("object"))}
        items = {i.get("objectid"): i for i in build.findall(E("item"))}
        for oid in merge_ids:
            old_world = _xf(items[oid].get("transform"))
            old_cfg = self._cfg_object(oid)
            first_cfg = first_cfg if first_cfg is not None else old_cfg
            old_parts = {p.get("id"): p for p in (old_cfg.findall("part") if old_cfg is not None else [])}
            for c in tops[oid].find(E("components")).findall(E("component")):
                M = Tinv @ old_world @ _xf(c.get("transform"))
                nc = copy.deepcopy(c)
                nc.set("transform", _xf_str(M))
                comps.append(nc)
                pc = old_parts.get(c.get("objectid"))
                if pc is not None:
                    pc = copy.deepcopy(pc)
                    for md in pc.findall("metadata"):
                        if md.get("key") == "matrix":
                            md.set("value", _matrix_str(Tinv @ old_world @ _matrix_parse(md.get("value"))))
                    parts_cfg.append(pc)
                assemble.append(M)
            # remove the old object everywhere
            res.remove(tops[oid])
            build.remove(items[oid])
            if old_cfg is not None:
                self.config.remove(old_cfg)
            for pl in self.config.findall("plate"):
                for inst in pl.findall("model_instance"):
                    if any(m.get("key") == "object_id" and m.get("value") == oid
                           for m in inst.findall("metadata")):
                        pl.remove(inst)
            asm = self.config.find("assemble")
            if asm is not None:
                for ai in asm.findall("assemble_item"):
                    if ai.get("object_id") == oid:
                        asm.remove(ai)

        # tray component + part settings
        etree.SubElement(comps, E("component"), {f"{{{NS_PROD}}}path": "/" + sub_path,
                                                 "objectid": str(part_id),
                                                 f"{{{NS_PROD}}}UUID": str(uuid.uuid4()),
                                                 "transform": _xf_str(np.eye(4))})
        assemble.append(np.eye(4))
        extruder = "1"
        if first_cfg is not None:
            extruder = next((m.get("value") for m in first_cfg.findall("metadata")
                             if m.get("key") == "extruder"), "1")
        tray_cfg = etree.Element("part", id=str(part_id), subtype="normal_part",
                                 uuid=str(uuid.uuid4()))
        for k, v in (("name", label + TRAY_SUFFIX), ("matrix", _matrix_str(np.eye(4))),
                     ("extruder", extruder)):
            etree.SubElement(tray_cfg, "metadata", key=k, value=v)
        etree.SubElement(tray_cfg, "mesh_stat", face_count=str(len(local.faces)), edges_fixed="0",
                         degenerate_facets="0", facets_removed="0", facets_reversed="0",
                         backwards_edges="0")
        parts_cfg.append(tray_cfg)

        # object settings: name; other per-object settings copied from the first merged object
        etree.SubElement(cfg_obj, "metadata", key="name", value=label if merge_ids else label + TRAY_SUFFIX)
        if first_cfg is not None:
            for md in first_cfg.findall("metadata"):
                if md.get("key") not in (None, "name"):
                    cfg_obj.append(copy.deepcopy(md))
        else:
            etree.SubElement(cfg_obj, "metadata", key="extruder", value=extruder)
        for pc in parts_cfg:
            cfg_obj.append(pc)
        first_plate = self.config.find("plate")
        if first_plate is not None:
            first_plate.addprevious(cfg_obj)
        else:
            self.config.append(cfg_obj)

        etree.SubElement(build, E("item"), {"objectid": str(top_id),
                                            f"{{{NS_PROD}}}UUID": str(uuid.uuid4()),
                                            "transform": _xf_str(T), "printable": "1"})

        # plate membership
        ident = max([int(m.get("value")) for m in self.config.iter("metadata")
                     if m.get("key") == "identify_id"] + [0]) + 1
        for pl in self.config.findall("plate"):
            if any(m.get("key") == "plater_id" and m.get("value") == str(plate_id)
                   for m in pl.findall("metadata")):
                inst = etree.Element("model_instance")
                for k, v in (("object_id", str(top_id)), ("instance_id", "0"), ("identify_id", str(ident))):
                    etree.SubElement(inst, "metadata", key=k, value=v)
                last = pl.findall("model_instance")
                (last[-1].addnext(inst) if last else pl.append(inst))

        # assembly view: keep it consistent with the new object
        asm = self.config.find("assemble")
        if asm is not None:
            etree.SubElement(asm, "assemble_item", object_id=str(top_id), instance_id="0",
                             transform=_xf_str(T), offset="0 0 0")
            for k, M in enumerate(assemble):
                etree.SubElement(asm, "assemble_item", object_id=str(top_id), volume_id=str(k),
                                 transform=_xf_str(M))
        return top_id

    def save(self, out_path, merged=True):
        import zipfile
        from lxml import etree
        files = dict(self.files)
        files[self.MODEL] = etree.tostring(self.model, xml_declaration=True, encoding="UTF-8")
        files[self.CONFIG] = etree.tostring(self.config, xml_declaration=True, encoding="UTF-8")
        if self.new_files and self.RELS in files:   # list the new sub-models like Bambu does
            rels = etree.fromstring(files[self.RELS])
            ns = rels.nsmap.get(None, "")
            for k, p in enumerate(self.new_files):
                etree.SubElement(rels, f"{{{ns}}}Relationship" if ns else "Relationship",
                                 Target="/" + p, Id=f"rel-sprue-{k + 1}",
                                 Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel")
            files[self.RELS] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8")
        files.update(self.new_files)
        # cut info is indexed by object order; assembling changes that order
        cut = "Metadata/cut_information.xml"
        if merged and cut in files:
            if re.search(rb'cut_id id="(?!0")', files[cut]):
                print("  ! this project has cut objects; their cut information is dropped")
            del files[cut]
        order = [i.filename for i in self.infos if i.filename in files] + \
                [p for p in files if p not in {i.filename for i in self.infos}]
        tmp = Path(str(out_path) + ".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for p in order:
                z.writestr(p, files[p])
        tmp.replace(out_path)


def _matrix_parse(text):
    return np.array([float(v) for v in text.split()]).reshape(4, 4)


def _model_xml(oid, mesh):
    import uuid
    v = "\n".join(f'     <vertex x="{a:.7g}" y="{b:.7g}" z="{c:.7g}"/>' for a, b, c in mesh.vertices)
    t = "\n".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in mesh.faces)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<model unit="millimeter" xml:lang="en-US" xmlns="{NS_CORE}" '
            f'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" xmlns:p="{NS_PROD}" '
            f'requiredextensions="p">\n'
            f' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
            f'  <object id="{oid}" p:UUID="{uuid.uuid4()}" type="model">\n   <mesh>\n'
            f'    <vertices>\n{v}\n    </vertices>\n    <triangles>\n{t}\n    </triangles>\n'
            f'   </mesh>\n  </object>\n </resources>\n <build/>\n</model>\n').encode()


# ---------------------------------------------------------------- sprues around parts that stay put
def bed_footprint(meshes, z=0.1):
    """Outline (world XY) of a set of meshes, cut at height z (default: first layer)."""
    from shapely.ops import polygonize
    shapes = []
    for m in meshes:
        if m.bounds[0][2] > z or m.bounds[1][2] < z:
            continue  # doesn't reach this height
        try:
            segs = trimesh.intersections.mesh_plane(m, [0, 0, 1], [0, 0, z])
            lines = [LineString(np.round(sg[:, :2], 3)) for sg in segs]
            lines = [l for l in lines if l.length > 0]
            shape = Polygon()
            for p in polygonize(unary_union(lines)):
                shape = shape.symmetric_difference(Polygon(p.exterior))  # even-odd: keeps holes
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


def _polys(g):
    if g.is_empty:
        return []
    return list(g.geoms) if hasattr(g, "geoms") else [g]


def sprue_poly(hit, e, q, L):
    """Sprue from a point `hit` on the frame/runner network to a part `L` mm away
    in direction e (unit), q = perpendicular. A runner-width bar, then a taper
    down to the breakaway neck, which bites tab_bite into the part."""
    R, root, neck = P["runner_w"] / 2, P["tab_root"] / 2, P["tab_neck"] / 2
    taper = 2.5
    s_neck = max(L - 0.4, 0.2)
    if L > taper + 0.5:
        prof = [(-0.3, R), (L - taper, R), (s_neck, neck), (L + P["tab_bite"], neck)]
    else:
        prof = [(-0.3, root), (s_neck, neck), (L + P["tab_bite"], neck)]
    pt = lambda s, u: (hit[0] + e[0] * s + q[0] * u, hit[1] + e[1] * s + q[1] * u)
    ring = [pt(s, w) for s, w in prof] + [pt(s, -w) for s, w in reversed(prof)]
    bar = None
    if L > taper + 0.5:
        bar = Polygon([pt(-0.3, R), pt(L - taper, R), pt(L - taper, -R), pt(-0.3, -R)])
    return Polygon(ring).buffer(0), bar


def connect_piece(piece, network, obstacles):
    """Find sprues from the frame/runner network to one part, on its closest side.
    Returns a list of (sprue polygon, runner bar or None, length)."""
    DIRS = [(0, -1), (0, 1), (-1, 0), (1, 0)]   # direction from the part towards the frame
    minx, miny, maxx, maxy = piece.bounds
    best = None
    for d in DIRS:
        axis = 0 if d[0] == 0 else 1           # coordinate that varies across the part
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
            if d == (0, -1):
                c = (u, ib[1])
            elif d == (0, 1):
                c = (u, ib[3])
            elif d == (-1, 0):
                c = (ib[0], u)
            else:
                c = (ib[2], u)
            ray = LineString([c, (c[0] + d[0] * 1000, c[1] + d[1] * 1000)])
            hitg = network.intersection(ray)
            if hitg.is_empty:
                continue
            L = min(Point(c).distance(Point(p)) for g in _polys(hitg) for p in
                    (g.coords if hasattr(g, "coords") else []))
            hit = (c[0] + d[0] * L, c[1] + d[1] * L)
            e, q = (-d[0], -d[1]), (-d[1], d[0])
            poly, bar = sprue_poly(hit, e, q, L)
            # must not touch any other part, nor run alongside / through this one
            # (away from the contact point itself)
            if obstacles.intersects(poly) or \
                    poly.difference(Point(c).buffer(2.8)).buffer(-0.05).intersects(piece):
                continue
            found.append((poly, bar, L))
        if not found:
            continue
        score = (n - len(found), sum(f[2] for f in found) / len(found))
        if best is None or score < best[0]:
            best = (score, found)
    if best:
        return best[1]
    # boxed in on all four sides: try one straight sprue, at any angle,
    # to the nearest point of the frame / runners
    from shapely.ops import nearest_points
    c, hit = nearest_points(piece, network)
    L = c.distance(hit)
    if L > 0.1:
        e = ((c.x - hit.x) / L, (c.y - hit.y) / L)
        poly, bar = sprue_poly((hit.x, hit.y), e, (-e[1], e[0]), L)
        if not obstacles.intersects(poly):
            return [(poly, bar, L)]
    return []


def build_frame_in_place(label, pieces, bounds_xy, low=(), part_of=None):
    """Frame + name plate + sprues around parts that stay where they are.

    pieces: first-layer outlines of the parts (world XY)
    part_of: for each piece, which physical part it belongs to (a part can
             touch the bed in several spots; one connected spot is enough)
    bounds_xy: (minx, miny, maxx, maxy) of everything, incl. overhangs
    low: outlines of the parts a little above the bed; sprues keep clear of
         other parts' low overhangs so they can't fuse to them
    Returns (tray polygon, text polygon, sprue list, unconnected pieces).
    """
    g, F = P["gap"], P["frame_w"]
    x0, y0, x1, y1 = bounds_xy
    x0, y0, x1, y1 = x0 - g, y0 - g, x1 + g, y1 + g          # inner edge of the frame

    # name plate along the front; shrink text a little, then widen the frame if needed
    text_h = P["text_h"]
    name = text_polygon(label, text_h)
    avail = (x1 - x0) + 2 * F - 6
    tw = name.bounds[2] - name.bounds[0]
    if tw > avail:
        text_h = max(5.0, text_h * avail / tw)
        name = text_polygon(label, text_h)
        tw = name.bounds[2] - name.bounds[0]
    if tw > avail:
        grow = (tw - avail) / 2
        x0, x1 = x0 - grow, x1 + grow
    plate_d = max(P["plate_d"], text_h + 5)
    outer = box(x0 - F, y0 - plate_d, x1 + F, y1 + F)
    frame = outer.difference(box(x0, y0, x1, y1))
    tb = name.bounds
    name = affinity.translate(name, (x0 + x1) / 2 - (tb[0] + tb[2]) / 2,
                              y0 - plate_d / 2 - (tb[1] + tb[3]) / 2)

    # sprues: parts nearest the frame first, so inner parts can join their runners
    inner = box(x0, y0, x1, y1).exterior
    part_of = list(part_of) if part_of is not None else list(range(len(pieces)))
    idx = sorted(range(len(pieces)), key=lambda k: pieces[k].distance(inner))
    order = [pieces[k] for k in idx]
    network, sprues, lonely, connected = frame, [], [], set()
    for i, piece in enumerate(order):
        others = unary_union([p.buffer(0.8) for j, p in enumerate(order) if j != i] +
                             [l.buffer(0.5) for l in low if not l.intersects(piece)])
        found = connect_piece(piece, network, others)
        if not found:
            lonely.append((part_of[idx[i]], piece))
            continue
        connected.add(part_of[idx[i]])
        for poly, bar, _ in found:
            sprues.append(poly)
            if bar is not None:
                network = network.union(bar)
    tray = unary_union([frame] + sprues)
    lonely = [p for part, p in lonely if part not in connected]
    return tray, name, sprues, lonely


def physical_parts(meshes):
    """Split meshes into physical parts: shells whose 3D bounding boxes touch
    count as one part. Returns a list of lists of shells."""
    shells = []
    for m in meshes:
        shells += [s for s in m.split(only_watertight=False) if len(s.faces)] or [m]
    n = len(shells)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    b = np.array([s.bounds for s in shells])
    for i in range(n):
        touch = np.all(b[i, 0] <= b[:, 1] + 0.01, axis=1) & np.all(b[:, 0] <= b[i, 1] + 0.01, axis=1)
        for j in np.nonzero(touch)[0]:
            if j > i:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(shells[i])
    return list(groups.values())


def sprue_project(path, out_path, by_plate=False, preview_dir=None):
    """Add a sprue tray around each student's parts, in place, and assemble
    the parts + tray into one object per student (separate overlapping
    objects give G-code conflicts in Bambu Studio)."""
    proj = BambuProject(path)
    objs = proj.objects()
    if not objs:
        raise SystemExit("No printable objects found.")
    plates = proj.plates()

    groups = {}   # (plate, key) -> dict(label, objs)
    for o in objs:
        if by_plate:
            key, label = "plate", plates.get(o["plate"], (f"Plate {o['plate']}",))[0]
        else:
            label = student_of(o["name"])
            key = label.lower()
        g = groups.setdefault((o["plate"], key), dict(label=label, objs=[]))
        g["objs"].append(o)

    built = []
    for (plate, _), g in sorted(groups.items()):
        meshes = [m for o in g["objs"] for m in o["meshes"]]
        allb = np.array([m.bounds for m in meshes])
        bxy = (allb[:, 0, 0].min(), allb[:, 0, 1].min(), allb[:, 1, 0].max(), allb[:, 1, 1].max())
        pieces, part_of = [], []
        for k, part in enumerate(physical_parts(meshes)):
            for p in _polys(bed_footprint(part)):
                if p.area > 1.0:
                    pieces.append(p)
                    part_of.append(k)
        low = _polys(unary_union([bed_footprint(meshes, z) for z in (0.7, 1.3)] + pieces))
        tray, text, sprues, lonely = build_frame_in_place(g["label"], pieces, bxy, low, part_of)
        names = ", ".join(o["name"] for o in g["objs"])
        print(f"Plate {plate} · {g['label']}: {len(g['objs'])} object(s), {len(pieces)} piece(s) "
              f"on the bed, {len(sprues)} sprue(s)   [{names}]")
        for p in lonely:
            c = p.centroid
            print(f"  ! {g['label']}: a part at ({c.x:.0f}, {c.y:.0f}) could not be connected "
                  "(boxed in by other parts) - move it a little and re-run")
        built.append(dict(plate=plate, label=g["label"], objs=g["objs"], tray=tray, text=text,
                          sprues=sprues, pieces=pieces,
                          hull=unary_union([MultiPoint(m.vertices[:, :2]).convex_hull for m in meshes])))

    # checks: trays must not run into another student's parts or tray, and stay on the plate
    problems = 0
    bx0, by0, bx1, by1 = proj.bed_size()
    for i, a in enumerate(built):
        ox, oy = proj.plate_origin(a["plate"])
        tb = a["tray"].bounds
        if tb[0] < ox + bx0 or tb[1] < oy + by0 or tb[2] > ox + bx1 or tb[3] > oy + by1:
            print(f"  ! Plate {a['plate']} · {a['label']}: the tray goes off the edge of the plate")
            problems += 1
        excl = affinity.translate(proj.exclusion(), ox, oy)
        if not excl.is_empty and a["tray"].buffer(2).intersects(excl):
            print(f"  ! Plate {a['plate']} · {a['label']}: the tray runs into the printer's "
                  "no-print corner (front left) - move the parts away from it")
            problems += 1
        for b in built[i + 1:]:
            if a["plate"] != b["plate"]:
                continue
            if a["tray"].intersects(b["tray"]) or a["tray"].intersects(b["hull"]) \
                    or b["tray"].intersects(a["hull"]):
                print(f"  ! Plate {a['plate']}: the trays of {a['label']} and {b['label']} overlap "
                      "- spread their parts apart in Bambu Studio and re-run")
                problems += 1

    th = P["text_layers"] * P["layer_h"]
    for b in built:
        mesh = safe_union([extrude(b["tray"], frame_h()), extrude(b["text"], th, frame_h() - 0.01)])
        proj.add_tray(b["label"], mesh, b["plate"], [o["id"] for o in b["objs"]])
    proj.save(out_path)

    if preview_dir:
        for plate in sorted({b["plate"] for b in built}):
            save_plate_preview([b for b in built if b["plate"] == plate], proj.plate_origin(plate),
                               proj.bed_size(), Path(preview_dir) / f"plate_{plate}_preview.png",
                               f"Plate {plate}")
    return problems


# ---------------------------------------------------------------- the tray
def build_tray(name, parts):
    g, sp, F, R = P["gap"], P["spacing"], P["frame_w"], P["runner_w"]

    # orient + footprint each part, normalise footprint to origin
    items = []
    for m in parts:
        m = orient_long_side_x(m)
        fp = footprint(m)
        minx, miny, _, _ = fp.bounds
        m.apply_translation([-minx, -miny, 0])
        fp = affinity.translate(fp, -minx, -miny)
        items.append((m, fp))
    items.sort(key=lambda it: it[1].bounds[3], reverse=True)  # tallest first

    # shelf-pack into rows
    rows, row, row_w = [], [], 0.0
    for m, fp in items:
        w = fp.bounds[2]
        if row and row_w + sp + w > P["max_inner_w"]:
            rows.append(row)
            row, row_w = [], 0.0
        row_w += (sp if row else 0) + w
        row.append((m, fp))
    if row:
        rows.append(row)

    inner_w = max(sum(fp.bounds[2] for _, fp in r) + sp * (len(r) - 1) for r in rows)
    name_shape = text_polygon(name, P["text_h"])
    inner_w = max(inner_w, name_shape.bounds[2] - name_shape.bounds[0] + 6)
    W = inner_w + 2 * (F + g)

    frame_shapes, placed, tabs = [], [], []
    y = P["plate_d"]                                 # top edge of name plate
    frame_shapes.append(box(0, 0, W, P["plate_d"]))  # name plate (front bar)
    for i, r in enumerate(rows):
        runner_top = y
        x = F + g
        row_h = max(fp.bounds[3] for _, fp in r)
        for m, fp in r:
            dx, dy = x, runner_top + g
            m = m.copy()
            m.apply_translation([dx, dy, 0])
            pfp = affinity.translate(fp, dx, dy)
            placed.append((m, pfp))
            # tabs down to the runner below
            w = fp.bounds[2]
            n_tabs = 1 if w < 12 else (2 if w < 40 else 3)
            xs = [pfp.bounds[0] + w * (k + 1) / (n_tabs + 1) for k in range(n_tabs)]
            made = 0
            for tx in xs:
                cy = contact_y(pfp, tx, runner_top)
                if cy is not None and cy - runner_top < g + 6:
                    tabs.append(tab_poly(tx, runner_top, cy))
                    made += 1
            if made == 0:  # odd shape: aim at the lowest point of the part
                lowest = min(pfp.exterior.coords if isinstance(pfp, Polygon)
                             else [c for p in pfp.geoms for c in p.exterior.coords],
                             key=lambda c: c[1])
                tabs.append(tab_poly(lowest[0], runner_top, lowest[1]))
            x += w + sp
        y = runner_top + g + row_h + g
        if i < len(rows) - 1:
            frame_shapes.append(box(F, y, W - F, y + R))   # runner between rows
            y += R
    H = y + F
    frame_shapes += [box(0, y, W, H),            # back bar
                     box(0, 0, F, H),            # left bar
                     box(W - F, 0, W, H)]        # right bar
    frame_poly = unary_union(frame_shapes)

    # name text centred on the plate
    tb = name_shape.bounds
    name_shape = affinity.translate(name_shape, (W - (tb[2] - tb[0])) / 2 - tb[0],
                                    (P["plate_d"] - P["text_h"]) / 2 - tb[1])

    meshes = [extrude(frame_poly, frame_h()),
              extrude(name_shape, P["text_layers"] * P["layer_h"], frame_h() - 0.01)]
    meshes += [extrude(t, frame_h()) for t in tabs]
    meshes += [m for m, _ in placed]
    tray = safe_union(meshes)
    tray.metadata["name"] = name

    layout = dict(frame=frame_poly, text=name_shape, tabs=tabs,
                  parts=[fp for _, fp in placed], W=W, H=H)
    if max(W, H) > P["bed"] - 10:
        print(f"  ! {name}: tray is {W:.0f} x {H:.0f} mm - may not fit a {P['bed']:.0f} mm bed")
    return tray, layout


# ---------------------------------------------------------------- output
def save_preview(name, layout, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MPath

    def patch(geom, **kw):
        polys = geom.geoms if hasattr(geom, "geoms") else [geom]
        for p in polys:
            if p.is_empty:
                continue
            verts, codes = [], []
            for ring in [p.exterior, *p.interiors]:
                c = list(ring.coords)
                verts += c
                codes += [MPath.MOVETO] + [MPath.LINETO] * (len(c) - 2) + [MPath.CLOSEPOLY]
            ax.add_patch(PathPatch(MPath(verts, codes), **kw))

    fig, ax = plt.subplots(figsize=(7, 7 * layout["H"] / layout["W"] + 0.6))
    patch(layout["frame"], fc="#b9c2cc", ec="#4a5562", lw=0.8)
    for t in layout["tabs"]:
        patch(t, fc="#e8833a", ec="#a0521c", lw=0.6)
    colors = ["#4c8bd6", "#5bb36a", "#c9567b", "#8a6ad1", "#d1a93a", "#3ab0b0"]
    for i, fp in enumerate(layout["parts"]):
        patch(fp, fc=colors[i % len(colors)], ec="#222", lw=0.6, alpha=0.9)
    patch(layout["text"], fc="#2b2f36", ec="none")
    ax.set_xlim(-3, layout["W"] + 3)
    ax.set_ylim(-3, layout["H"] + 3)
    ax.set_aspect("equal")
    ax.set_title(f"{name}: {layout['W']:.0f} x {layout['H']:.0f} mm  "
                 f"(orange = breakaway tabs)", fontsize=10)
    ax.set_xlabel("mm")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def export_named(meshes_by_name, path):
    """3MF with one named object per student (Orca/Bambu show these names)."""
    scene = trimesh.Scene()
    for name, mesh in meshes_by_name.items():
        scene.add_geometry(mesh, geom_name=name, node_name=name)
    scene.export(str(path))


def save_plate_preview(built, origin, bed, path, title):
    """Top-down picture of one plate: parts, frames, sprues, names."""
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
        patch(b["hull"], fc=colors[i % len(colors)], ec="none", alpha=0.25)
        patch(b["tray"], fc="#b9c2cc", ec="#4a5562", lw=0.6)
        for s in b["sprues"]:
            patch(s, fc="#e8833a", ec="#a0521c", lw=0.4)
        for p in b["pieces"]:
            patch(p, fc=colors[i % len(colors)], ec="#222", lw=0.5)
        patch(b["text"], fc="#2b2f36", ec="none")
    ax.set_xlim(ox + bed[0] - 5, ox + bed[2] + 5)
    ax.set_ylim(oy + bed[1] - 5, oy + bed[3] + 5)
    ax.set_aspect("equal")
    ax.set_title(f"{title}  (shaded = part outline from above, solid = first layer, orange = sprues)",
                 fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+",
                    help="a saved Bambu Studio project (.3mf), a students/ folder, "
                         "or model files with --name")
    ap.add_argument("--name", help="student name (when passing model files directly)")
    ap.add_argument("--by-plate", action="store_true",
                    help="project mode: one tray per plate, named after the plate "
                         "(default: one tray per student, from the first word of each object name)")
    ap.add_argument("-o", "--out", help="output project / folder (default: '<project> sprues.3mf' "
                                        "next to the input)")
    ap.add_argument("--no-open", action="store_true", help="project mode: don't open the result in Bambu Studio")
    ap.add_argument("--layer-h", type=float, default=P["layer_h"], help="layer height in mm (default 0.2)")
    ap.add_argument("--frame-layers", type=int, default=P["frame_layers"],
                    help="frame / runner / tab height in layers (default 2)")
    ap.add_argument("--bed", type=float, default=P["bed"], help="bed size in mm for the fit warning")
    ap.add_argument("--no-previews", action="store_true", help="skip the preview PNGs")
    args = ap.parse_args()
    P.update(bed=args.bed, layer_h=args.layer_h, frame_layers=args.frame_layers)

    first = Path(args.inputs[0])
    if not args.name and first.suffix.lower() == ".3mf" and first.is_file():
        out = Path(args.out) if args.out else first.with_name(f"{first.stem} sprues.3mf")
        if out.resolve() == first.resolve():
            sys.exit("Refusing to overwrite the input project; pick another -o name.")
        previews = None
        if not args.no_previews:
            previews = out.with_name(f"{out.stem} previews")
            previews.mkdir(exist_ok=True)
        problems = sprue_project(first, out, by_plate=args.by_plate, preview_dir=previews)
        print(f"Wrote {out}" + (f"  (previews in {previews})" if previews else ""))
        if problems:
            print(f"{problems} problem(s) above - check them in Bambu Studio before slicing.")
        if not args.no_open and sys.platform == "darwin":
            import subprocess
            subprocess.run(["open", "-a", "BambuStudio", str(out)], check=False)
        return

    jobs = {}  # student name -> list of model files
    if args.name:
        jobs[args.name] = [Path(f) for f in args.inputs]
    else:
        for d in sorted(p for p in first.iterdir() if p.is_dir()):
            files = sorted(f for f in d.iterdir() if f.suffix.lower() in MODEL_EXT)
            if files:
                jobs[d.name] = files
    out = Path(args.out or "trays")
    if not jobs:
        sys.exit("Nothing to do: no student folders / model files found.")

    out.mkdir(parents=True, exist_ok=True)
    trays, x = {}, 0.0
    for name, items in jobs.items():
        parts = load_parts(items)
        print(f"{name}: {len(parts)} part(s)")
        tray, layout = build_tray(name, parts)
        if not args.no_previews:
            save_preview(name, layout, out / f"{name}_preview.png")
        placed = tray.copy()
        placed.apply_translation([x, 0, 0])  # side by side; press Arrange in the slicer
        trays[name] = placed
        x += layout["W"] + 8
    result = out / "class_plate.3mf"
    export_named(trays, result)
    print(f"Wrote {len(trays)} tray(s) -> {result}")


if __name__ == "__main__":
    main()
