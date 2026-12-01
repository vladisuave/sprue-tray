#!/usr/bin/env python3
"""Put each student's objects on their own plate (helper for messy projects).

    python3 tools/split_by_student.py "Period 1.3mf"
      -> "Period 1 by student.3mf"   (the original isn't changed)

Students are found from the start of each object name, the same way as
sprue_tray.py. Each student gets a plate named after them, with their parts
packed in rows and room left for the sprue frame, the name plate along the
front, and the printer's no-print corner. Parts are only moved, never rotated.
If one student's parts don't fit on one plate, they continue on another plate
("Name (2)"). Then open the result in Bambu Studio, adjust if you like, save,
and run sprue_tray.py on it.
"""
import argparse
import copy
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sprue_tray as st  # noqa: E402

SPACING = 7.0     # between parts: leaves room for a sprue to pass between them
EDGE = 3.0        # extra clearance from the plate edge / no-print corner


def pack(objs, x0, y0, x1, y1):
    """Shelf-pack objects (by XY bounding box) into the rectangle. Returns
    (placed [(obj, dx, dy)], leftover objs)."""
    placed, left = [], []
    x = y = row_h = 0.0
    W, H = x1 - x0, y1 - y0
    for o in sorted(objs, key=lambda o: (-o["size"][1], -o["size"][0])):
        w, h = o["size"]
        if w > W or h > H:
            print(f"  ! {o['name']} is {w:.0f} x {h:.0f} mm - too big for the space on a plate")
            left.append(o)
            continue
        if x > 0 and x + w > W:
            x, y, row_h = 0.0, y + row_h + SPACING, 0.0
        if y + h > H:
            left.append(o)
            continue
        placed.append((o, x - o["lo"][0], y - o["lo"][1]))
        x += w + SPACING
        row_h = max(row_h, h)
    # centre the group (with its frame and front name plate) on the plate,
    # staying inside the usable area
    if placed:
        bw = max(dx + o["hi"][0] for o, dx, _ in placed)
        bh = max(dy + o["hi"][1] for o, _, dy in placed)
        cx, cy = (BED[0] + BED[2]) / 2, (BED[1] + BED[3]) / 2
        sx = min(max(cx - bw / 2, x0), x1 - bw)
        sy = min(max(cy - (bh + MARGIN[1] - MARGIN[0]) / 2, y0), y1 - bh)
        placed = [(o, dx + sx, dy + sy) for o, dx, dy in placed]
    return placed, left


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", help="saved Bambu Studio project (.3mf)")
    ap.add_argument("-o", "--out", help="output file (default: '<project> by student.3mf')")
    args = ap.parse_args()

    src = Path(args.project)
    out = Path(args.out) if args.out else src.with_name(f"{src.stem} by student.3mf")
    if out.resolve() == src.resolve():
        sys.exit("Refusing to overwrite the input project; pick another -o name.")

    proj = st.BambuProject(src)
    objs = proj.objects()
    if not objs:
        sys.exit("No printable objects found.")
    for o in objs:
        b = np.array([m.bounds for m in o["meshes"]])
        o["lo"], o["hi"] = b[:, 0].min(0), b[:, 1].max(0)
        o["size"] = (o["hi"] - o["lo"])[:2]

    students = {}
    for o in objs:
        name = st.student_of(o["name"])
        students.setdefault(name.lower(), (name, []))[1].append(o)

    # usable area on a plate: room for gap + frame on the sides and back,
    # gap + name plate in front, and the no-print corner on the left
    bx0, by0, bx1, by1 = proj.bed_size()
    side = st.P["gap"] + st.P["frame_w"] + EDGE
    front = st.P["gap"] + max(st.P["plate_d"], st.P["text_h"] + 5) + EDGE
    excl = proj.exclusion()
    left = side
    if not excl.is_empty:
        left = max(side, excl.bounds[2] - bx0 + EDGE + st.P["gap"] + st.P["frame_w"])
    area = (bx0 + left, by0 + front, bx1 - side, by1 - side)
    global BED, MARGIN
    BED, MARGIN = (bx0, by0, bx1, by1), (front, side)

    # assign plates (in local plate coordinates for now)
    plates = []   # (plate name, [(obj, dx, dy)])
    for key in sorted(students):
        name, os_ = students[key]
        k = 1
        while os_:
            placed, os_ = pack(os_, *area)
            if not placed:
                for o in os_:
                    print(f"  ! couldn't place {o['name']} - left where it was")
                break
            plates.append((name if k == 1 else f"{name} ({k})", placed))
            k += 1

    # rebuild the plate list; Bambu lays plates out in a grid in world space
    n = len(plates)
    cols = math.ceil(math.sqrt(n))
    pitch_x, pitch_y = (bx1 - bx0) * 1.2, (by1 - by0) * 1.2
    cfg = proj.config
    old_plates = cfg.findall("plate")
    template = old_plates[0] if old_plates else None
    instances = {}
    for pl in old_plates:
        for inst in pl.findall("model_instance"):
            oid = next(m.get("value") for m in inst.findall("metadata") if m.get("key") == "object_id")
            instances[oid] = inst
        cfg.remove(pl)

    items = {i.get("objectid"): i for i in proj.model.iter(f"{{{st.NS_CORE}}}item")}
    from lxml import etree
    anchor = cfg.find("assemble")
    skip = {"plater_id", "plater_name", "thumbnail_file", "thumbnail_no_light_file",
            "top_file", "pick_file", "pattern_bbox_file", "pattern_file"}
    for i, (pname, placed) in enumerate(plates):
        ox, oy = (i % cols) * pitch_x, -(i // cols) * pitch_y
        pl = etree.Element("plate")
        etree.SubElement(pl, "metadata", key="plater_id", value=str(i + 1))
        etree.SubElement(pl, "metadata", key="plater_name", value=pname)
        if template is not None:
            for md in template.findall("metadata"):
                if md.get("key") not in skip:
                    pl.append(copy.deepcopy(md))
        for o, dx, dy in placed:
            M = st._xf(items[o["id"]].get("transform"))
            M[0, 3] += dx + ox
            M[1, 3] += dy + oy
            items[o["id"]].set("transform", st._xf_str(M))
            inst = instances.get(o["id"])
            if inst is None:
                inst = etree.Element("model_instance")
                for k, v in (("object_id", o["id"]), ("instance_id", "0")):
                    etree.SubElement(inst, "metadata", key=k, value=v)
            pl.append(inst)
        if anchor is not None:
            anchor.addprevious(pl)
        else:
            cfg.append(pl)
        print(f"Plate {i + 1}: {pname} - {len(placed)} object(s)")

    proj.save(out, merged=False)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
