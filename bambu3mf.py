"""Read and re-write a saved Bambu Studio project (.3mf).

Format notes (from real BambuStudio 02.09 projects):
- 3D/3dmodel.model: top-level objects made of <component>s that point into
  3D/Objects/*.model (listed in 3D/_rels/3dmodel.model.rels); build <item>s hold
  each object's world transform. Plates sit side by side in world coordinates.
- Metadata/model_settings.config: per-object settings (<metadata key=...>, e.g.
  name, extruder, enable_support, brim_type), per-part <part>s (name, subtype,
  matrix), <plate>s with their <model_instance>s, and the <assemble> view.
- Metadata/project_settings.config: JSON with the print/printer settings.
Everything else in the archive is copied through untouched.
"""
import copy
import json
import math
import re
import uuid
import zipfile
from pathlib import Path

import numpy as np
import trimesh
from lxml import etree
from shapely.geometry import Polygon

NS_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
NS_PROD = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
E = lambda tag: f"{{{NS_CORE}}}{tag}"        # noqa: E731
PATH = f"{{{NS_PROD}}}path"
UUID = f"{{{NS_PROD}}}UUID"
REL_MODEL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"


def xf(text):
    """3MF transform string -> 4x4 matrix (3MF uses row vectors)."""
    if not text:
        return np.eye(4)
    m = [float(v) for v in text.split()]
    return np.array([[m[0], m[3], m[6], m[9]],
                     [m[1], m[4], m[7], m[10]],
                     [m[2], m[5], m[8], m[11]],
                     [0, 0, 0, 1]])


def xf_str(M):
    """4x4 matrix -> 3MF transform string."""
    v = [M[0, 0], M[1, 0], M[2, 0], M[0, 1], M[1, 1], M[2, 1],
         M[0, 2], M[1, 2], M[2, 2], M[0, 3], M[1, 3], M[2, 3]]
    return " ".join(f"{x:.9g}" for x in v)


def matrix_str(M):
    """4x4 matrix -> model_settings 'matrix' value (row-major, 16 numbers)."""
    return " ".join(f"{x:.17g}" for x in np.asarray(M).flatten())


def matrix_parse(text):
    return np.array([float(v) for v in text.split()]).reshape(4, 4)


def _md(el, key):
    for m in el.findall("metadata"):
        if m.get("key") == key:
            return m.get("value")
    return None


def _set_md(el, key, value):
    for m in el.findall("metadata"):
        if m.get("key") == key:
            m.set("value", value)
            return
    new = etree.Element("metadata", key=key, value=value)
    first_part = el.find("part")
    (first_part.addprevious(new) if first_part is not None else el.append(new))


def model_xml(oid, mesh):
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


class BambuProject:
    MODEL = "3D/3dmodel.model"
    RELS = "3D/_rels/3dmodel.model.rels"
    CONFIG = "Metadata/model_settings.config"
    SETTINGS = "Metadata/project_settings.config"

    def __init__(self, path):
        self.path = Path(path)
        try:
            with zipfile.ZipFile(path) as z:
                self.infos = z.infolist()
                self.files = {i.filename: z.read(i.filename) for i in self.infos}
        except zipfile.BadZipFile:
            raise SystemExit(f"{path} is not a .3mf project file.")
        if self.CONFIG not in self.files or self.MODEL not in self.files:
            raise SystemExit(f"{self.path.name} is not a saved Bambu Studio project. "
                             "Open it in Bambu Studio and save it as a project first.")
        self.model = etree.fromstring(self.files[self.MODEL])
        self.config = etree.fromstring(self.files[self.CONFIG])
        try:
            self.settings = json.loads(self.files.get(self.SETTINGS, b"{}"))
        except ValueError:
            self.settings = {}
        self._docs = {}
        self.new_files = {}
        self.removed = set()
        self.merged = False

    # ------------------------------------------------------------ reading
    def _doc(self, p):
        p = p.lstrip("/")
        if p not in self._docs:
            self._docs[p] = self.model if p == self.MODEL else etree.fromstring(self.files[p])
        return self._docs[p]

    def _mesh(self, p, oid):
        for o in self._doc(p).iter(E("object")):
            if o.get("id") == str(oid):
                mesh = o.find(E("mesh"))
                v = np.array([[float(e.get("x")), float(e.get("y")), float(e.get("z"))]
                              for e in mesh.iter(E("vertex"))])
                t = np.array([[int(e.get("v1")), int(e.get("v2")), int(e.get("v3"))]
                              for e in mesh.iter(E("triangle"))])
                return trimesh.Trimesh(v, t, process=False)
        raise KeyError(f"object {oid} not found in {p}")

    def cfg_object(self, oid):
        for o in self.config.findall("object"):
            if o.get("id") == str(oid):
                return o
        return None

    def _tops(self):
        return {o.get("id"): o for o in self.model.find(E("resources")).findall(E("object"))}

    def _items(self):
        return {i.get("objectid"): i for i in self.model.find(E("build")).findall(E("item"))}

    def setting(self, key, oid=None):
        """A print setting: the object's own override if it has one, else the project's."""
        if oid is not None:
            cfg = self.cfg_object(oid)
            v = _md(cfg, key) if cfg is not None else None
            if v is not None:
                return v
        v = self.settings.get(key)
        return v[0] if isinstance(v, list) and v else v

    def plates(self):
        """plate id -> (name, [object ids])"""
        out = {}
        for pl in self.config.findall("plate"):
            ids = []
            for inst in pl.findall("model_instance"):
                ids.append(_md(inst, "object_id"))
            pid = _md(pl, "plater_id") or "1"
            out[pid] = (_md(pl, "plater_name") or f"Plate {pid}", ids)
        return out

    def objects(self):
        """Every printable object, with its parts in world coordinates:
        dict(id, name, plate, world (item transform), parts=[dict(id, name,
        subtype, mesh)]). mesh is None for modifiers / negative parts."""
        plate_of = {oid: pid for pid, (_, ids) in self.plates().items() for oid in ids}
        tops = self._tops()
        out = []
        for item in self.model.find(E("build")).findall(E("item")):
            if item.get("printable") == "0":
                continue
            oid = item.get("objectid")
            top, cfg = tops[oid], self.cfg_object(oid)
            meta = {}
            if cfg is not None:
                for part in cfg.findall("part"):
                    meta[part.get("id")] = (part.get("subtype", "normal_part"), _md(part, "name") or "")
            name = (_md(cfg, "name") if cfg is not None else None) or top.get("name") or f"Object {oid}"
            world = xf(item.get("transform"))
            parts = []
            comps = top.find(E("components"))
            if comps is None:
                m = self._mesh(self.MODEL, oid)
                m.apply_transform(world)
                parts.append(dict(id=oid, name=name, subtype="normal_part", mesh=m))
            else:
                for c in comps.findall(E("component")):
                    cid = c.get("objectid")
                    subtype, pname = meta.get(cid, ("normal_part", ""))
                    m = None
                    if subtype == "normal_part":
                        m = self._mesh(c.get(PATH) or self.MODEL, cid)
                        m.apply_transform(world @ xf(c.get("transform")))
                    parts.append(dict(id=cid, name=pname, subtype=subtype, mesh=m))
            out.append(dict(id=oid, name=name, plate=plate_of.get(oid, "1"), world=world, parts=parts))
        return out

    def bed_size(self):
        try:
            pts = [tuple(float(v) for v in p.split("x")) for p in self.settings["printable_area"]]
            xs, ys = zip(*pts)
            return min(xs), min(ys), max(xs), max(ys)
        except (KeyError, ValueError):
            return 0.0, 0.0, 256.0, 256.0

    def exclusion(self):
        """Bed area the printer won't print on (e.g. P1S/X1 front-left corner)."""
        try:
            pts = [tuple(float(v) for v in p.split("x")) for p in self.settings.get("bed_exclude_area", [])]
            return Polygon(pts) if len(pts) >= 3 else Polygon()
        except ValueError:
            return Polygon()

    def plate_origin(self, plate_id, n_plates=None):
        """World XY offset of a plate. Bambu lays plates out in a grid of
        ceil(sqrt(n)) columns, 1.2 x bed size apart; rows go towards -Y."""
        n = n_plates or max(len(self.plates()), 1)
        cols = math.ceil(math.sqrt(n))
        x0, y0, x1, y1 = self.bed_size()
        i = int(plate_id) - 1
        return (i % cols) * (x1 - x0) * 1.2, -(i // cols) * (y1 - y0) * 1.2

    # ------------------------------------------------------------ writing
    def _next_id(self):
        if not hasattr(self, "_id"):
            ids = [0]
            for d in [self.model] + [self._doc(p) for p in self.files if p.startswith("3D/Objects/")]:
                ids += [int(o.get("id")) for o in d.iter(E("object"))]
            ids += [int(o.get("id")) for o in self.config.iter("object")]
            ids += [int(p.get("id")) for p in self.config.iter("part")]
            self._id = max(ids)
        self._id += 1
        return self._id

    def move_object(self, oid, A):
        """Apply a world-space transform A to an object (its build item)."""
        item = self._items()[oid]
        item.set("transform", xf_str(A @ xf(item.get("transform"))))

    def set_plates(self, plates):
        """Replace the plate list. plates: [(plate name, [object ids])]."""
        old = self.config.findall("plate")
        template = old[0] if old else None
        instances = {}
        for pl in old:
            for inst in pl.findall("model_instance"):
                instances[_md(inst, "object_id")] = inst
            self.config.remove(pl)
        skip = {"plater_id", "plater_name", "thumbnail_file", "thumbnail_no_light_file",
                "top_file", "pick_file", "pattern_bbox_file", "pattern_file"}
        anchor = self.config.find("assemble")
        for i, (name, oids) in enumerate(plates):
            pl = etree.Element("plate")
            etree.SubElement(pl, "metadata", key="plater_id", value=str(i + 1))
            etree.SubElement(pl, "metadata", key="plater_name", value=name)
            if template is not None:
                for md in template.findall("metadata"):
                    if md.get("key") not in skip:
                        pl.append(copy.deepcopy(md))
            for oid in oids:
                inst = instances.get(oid)
                if inst is None:
                    inst = etree.Element("model_instance")
                    for k, v in (("object_id", oid), ("instance_id", "0")):
                        etree.SubElement(inst, "metadata", key=k, value=v)
                pl.append(inst)
            (anchor.addprevious(pl) if anchor is not None else self.config.append(pl))

    def _new_part(self, top, cfg_obj, name, local_mesh, extruder):
        """Add a part (mesh in object coordinates) to an object."""
        pid = self._next_id()
        sub = f"3D/Objects/sprue_{pid}.model"
        self.new_files[sub] = model_xml(pid, local_mesh)
        etree.SubElement(top.find(E("components")), E("component"),
                         {PATH: "/" + sub, "objectid": str(pid), UUID: str(uuid.uuid4()),
                          "transform": xf_str(np.eye(4))})
        part = etree.SubElement(cfg_obj, "part", id=str(pid), subtype="normal_part",
                                uuid=str(uuid.uuid4()))
        for k, v in (("name", name), ("matrix", matrix_str(np.eye(4))), ("extruder", extruder)):
            etree.SubElement(part, "metadata", key=k, value=v)
        etree.SubElement(part, "mesh_stat", face_count=str(len(local_mesh.faces)), edges_fixed="0",
                         degenerate_facets="0", facets_removed="0", facets_reversed="0",
                         backwards_edges="0")
        return pid

    def _rewrite_assemble(self, oid):
        """Regenerate the <assemble> view entries of one object."""
        asm = self.config.find("assemble")
        if asm is None:
            return
        for ai in asm.findall("assemble_item"):
            if ai.get("object_id") == oid:
                asm.remove(ai)
        item = self._items().get(oid)
        if item is None:
            return
        etree.SubElement(asm, "assemble_item", object_id=oid, instance_id="0",
                         transform=item.get("transform"), offset="0 0 0")
        for k, c in enumerate(self._tops()[oid].find(E("components")).findall(E("component"))):
            etree.SubElement(asm, "assemble_item", object_id=oid, volume_id=str(k),
                             transform=c.get("transform"))

    def _remove_object(self, oid):
        self.model.find(E("resources")).remove(self._tops()[oid])
        self.model.find(E("build")).remove(self._items()[oid])
        cfg = self.cfg_object(oid)
        if cfg is not None:
            self.config.remove(cfg)
        for pl in self.config.findall("plate"):
            for inst in pl.findall("model_instance"):
                if _md(inst, "object_id") == oid:
                    pl.remove(inst)
        asm = self.config.find("assemble")
        if asm is not None:
            for ai in asm.findall("assemble_item"):
                if ai.get("object_id") == oid:
                    asm.remove(ai)

    def assemble(self, label, merge_ids, new_parts, plate_id, obj_settings=None):
        """Make one object named `label` from every part of the objects
        `merge_ids` (which are then removed) plus `new_parts` [(name, world
        mesh)]. Parts keep their exact world positions. Returns the new id."""
        res, build = self.model.find(E("resources")), self.model.find(E("build"))
        lo = np.min([m.bounds[0] for _, m in new_parts], axis=0)
        hi = np.max([m.bounds[1] for _, m in new_parts], axis=0)
        T = np.eye(4)
        T[:3, 3] = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 0.0]
        Tinv = np.linalg.inv(T)

        top_id = self._next_id()
        top = etree.SubElement(res, E("object"), {"id": str(top_id), UUID: str(uuid.uuid4()),
                                                  "type": "model"})
        comps = etree.SubElement(top, E("components"))
        cfg_obj = etree.Element("object", id=str(top_id))
        etree.SubElement(cfg_obj, "metadata", key="name", value=label)

        tops, items = self._tops(), self._items()
        first_cfg = self.cfg_object(merge_ids[0]) if merge_ids else None
        if first_cfg is not None:      # per-object settings of the first object carry over
            for md in first_cfg.findall("metadata"):
                if md.get("key") not in (None, "name"):
                    cfg_obj.append(copy.deepcopy(md))
        extruder = (_md(first_cfg, "extruder") if first_cfg is not None else None) or "1"
        for oid in merge_ids:
            old_world = xf(items[oid].get("transform"))
            old_cfg = self.cfg_object(oid)
            old_parts = {p.get("id"): p for p in (old_cfg.findall("part") if old_cfg is not None else [])}
            if tops[oid].find(E("components")) is None:
                raise SystemExit(f"Object {oid} has an unexpected format; re-save the project "
                                 "in Bambu Studio and try again.")
            for c in tops[oid].find(E("components")).findall(E("component")):
                M = Tinv @ old_world @ xf(c.get("transform"))
                nc = copy.deepcopy(c)
                nc.set("transform", xf_str(M))
                comps.append(nc)
                pc = old_parts.get(c.get("objectid"))
                if pc is not None:
                    pc = copy.deepcopy(pc)
                    for md in pc.findall("metadata"):
                        if md.get("key") == "matrix":
                            md.set("value", matrix_str(Tinv @ old_world @ matrix_parse(md.get("value"))))
                    if _md(pc, "extruder") is None and old_cfg is not None and _md(old_cfg, "extruder"):
                        _set_md(pc, "extruder", _md(old_cfg, "extruder"))   # keep each object's colour
                    cfg_obj.append(pc)
            self._remove_object(oid)
        for name, mesh in new_parts:
            local = mesh.copy()
            local.apply_transform(Tinv)
            self._new_part(top, cfg_obj, name, local, extruder)
        for k, v in (obj_settings or {}).items():
            _set_md(cfg_obj, k, v)

        first_plate = self.config.find("plate")
        (first_plate.addprevious(cfg_obj) if first_plate is not None else self.config.append(cfg_obj))
        etree.SubElement(build, E("item"), {"objectid": str(top_id), UUID: str(uuid.uuid4()),
                                            "transform": xf_str(T), "printable": "1"})
        ident = max([int(m.get("value")) for m in self.config.iter("metadata")
                     if m.get("key") == "identify_id"] + [0]) + 1
        for pl in self.config.findall("plate"):
            if _md(pl, "plater_id") == str(plate_id):
                inst = etree.SubElement(pl, "model_instance")
                for k, v in (("object_id", str(top_id)), ("instance_id", "0"), ("identify_id", str(ident))):
                    etree.SubElement(inst, "metadata", key=k, value=v)
        self._rewrite_assemble(str(top_id))
        self.merged = True
        return str(top_id)

    def replace_part(self, oid, old_pid, name, world_mesh):
        """Swap one part of an object (old_pid may be None: just add)."""
        top, cfg = self._tops()[oid], self.cfg_object(oid)
        if old_pid is not None:
            for c in top.find(E("components")).findall(E("component")):
                if c.get("objectid") == old_pid:
                    path = (c.get(PATH) or "").lstrip("/")
                    top.find(E("components")).remove(c)
                    still_used = any((x.get(PATH) or "").lstrip("/") == path
                                     for x in self.model.iter(E("component")))
                    if path.startswith("3D/Objects/sprue_") and not still_used:
                        self.removed.add(path)
                        self.new_files.pop(path, None)
            for p in cfg.findall("part"):
                if p.get("id") == old_pid:
                    cfg.remove(p)
        local = world_mesh.copy()
        local.apply_transform(np.linalg.inv(xf(self._items()[oid].get("transform"))))
        self._new_part(top, cfg, name, local, _md(cfg, "extruder") or "1")
        self._rewrite_assemble(oid)

    def save(self, out_path):
        files = dict(self.files)
        files[self.MODEL] = etree.tostring(self.model, xml_declaration=True, encoding="UTF-8")
        files[self.CONFIG] = etree.tostring(self.config, xml_declaration=True, encoding="UTF-8")
        for p in self.removed:
            files.pop(p, None)
        files.update(self.new_files)
        if self.RELS in files:          # keep the sub-model list in step
            rels = etree.fromstring(files[self.RELS])
            ns = rels.nsmap.get(None, "")
            tag = f"{{{ns}}}Relationship" if ns else "Relationship"
            for r in rels.findall(tag):
                if r.get("Target", "").lstrip("/") in self.removed:
                    rels.remove(r)
            listed = {r.get("Target", "").lstrip("/") for r in rels.findall(tag)}
            k = 0
            for p in self.new_files:
                if p not in listed:
                    k += 1
                    while rels.find(f"{tag}[@Id='rel-sprue-{k}']") is not None:
                        k += 1
                    etree.SubElement(rels, tag, Target="/" + p, Id=f"rel-sprue-{k}", Type=REL_MODEL)
            files[self.RELS] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8")
        # cut info is indexed by object order, which assembling changes
        cut = "Metadata/cut_information.xml"
        if self.merged and cut in files:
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
