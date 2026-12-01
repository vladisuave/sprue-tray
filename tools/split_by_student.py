#!/usr/bin/env python3
"""Put each student's objects on their own plate (helper for messy projects).

    python3 tools/split_by_student.py "Period 1.3mf"
      -> "Period 1 by student.3mf"   (the original isn't changed)

Students are found from the start of each object name, as in sprue_tray.py.
Each student gets a plate named after them, with their parts packed in rows
(7 mm apart, so sprues fit between them) and centred on the plate, clear of
the no-print corner. Parts are only moved, never rotated. If a student's parts
don't fit on one plate, they continue on "Name (2)".

Note: sprue_tray.py arranges plates itself; this helper is for when you want
one student per plate and the --keep-layout mode.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sprue_tray as st                   # noqa: E402
from bambu3mf import BambuProject         # noqa: E402

SPACING = 7.0     # between parts: leaves room for a sprue to pass between them
EDGE = 3.0        # extra clearance from the plate edge / no-print corner


def pack(objs, area, bed, margin):
    """Shelf-pack objects (by XY bounding box) into area, then centre the group
    on the bed. Returns (placed [(obj, dx, dy)], leftover objs)."""
    x0, y0, x1, y1 = area
    placed, left = [], []
    x = y = row_h = 0.0
    for o in sorted(objs, key=lambda o: (-o["size"][1], -o["size"][0])):
        w, h = o["size"]
        if w > x1 - x0 or h > y1 - y0:
            print(f"  ! {o['name']} is {w:.0f} x {h:.0f} mm - too big for the space on a plate")
            left.append(o)
            continue
        if x > 0 and x + w > x1 - x0:
            x, y, row_h = 0.0, y + row_h + SPACING, 0.0
        if y + h > y1 - y0:
            left.append(o)
            continue
        placed.append((o, x - o["lo"][0], y - o["lo"][1]))
        x += w + SPACING
        row_h = max(row_h, h)
    if placed:
        bw = max(dx + o["hi"][0] for o, dx, _ in placed)
        bh = max(dy + o["hi"][1] for o, _, dy in placed)
        front, side = margin
        sx = min(max((bed[0] + bed[2]) / 2 - bw / 2, x0), x1 - bw)
        sy = min(max((bed[1] + bed[3]) / 2 - (bh + side - front) / 2, y0), y1 - bh)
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

    proj = BambuProject(src)
    objs = [o for o in st._load(proj) if o["meshes"]]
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

    # room for the frame on the sides and back, the name plate in front,
    # and the no-print corner on the left
    bed = proj.bed_size()
    side = st.P["gap"] + st.P["frame_w"] + EDGE
    front = st.P["gap"] + max(st.P["plate_d"], st.P["text_h"] + 5) + EDGE
    excl = proj.exclusion()
    left = side if excl.is_empty else max(side, excl.bounds[2] - bed[0] + EDGE + st.P["gap"] + st.P["frame_w"])
    area = (bed[0] + left, bed[1] + front, bed[2] - side, bed[3] - side)

    plates = []
    for key in sorted(students):
        name, os_ = students[key]
        k = 1
        while os_:
            placed, os_ = pack(os_, area, bed, (front, side))
            if not placed:
                for o in os_:
                    print(f"  ! couldn't place {o['name']} - left where it was")
                break
            plates.append((name if k == 1 else f"{name} ({k})", placed))
            k += 1

    n = len(plates)
    for i, (pname, placed) in enumerate(plates):
        ox, oy = proj.plate_origin(i + 1, n)
        for o, dx, dy in placed:
            A = np.eye(4)
            A[:2, 3] = [dx + ox, dy + oy]
            proj.move_object(o["id"], A)
        print(f"Plate {i + 1}: {pname} - {len(placed)} object(s)")
    proj.set_plates([(pname, [o["id"] for o, _, _ in placed]) for pname, placed in plates])
    proj.save(out)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
