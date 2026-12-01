import math, trimesh
from shapely.geometry import Polygon, Point
from pathlib import Path
def star(r1=14, r2=6, n=5):
    pts=[((r1 if i%2==0 else r2)*math.cos(math.pi/2+i*math.pi/n),(r1 if i%2==0 else r2)*math.sin(math.pi/2+i*math.pi/n)) for i in range(2*n)]
    return trimesh.creation.extrude_polygon(Polygon(pts), 4)
def heart():
    p = Point(-5,0).buffer(7).union(Point(5,0).buffer(7)).union(Polygon([(-11.5,-3),(11.5,-3),(0,-17)]))
    return trimesh.creation.extrude_polygon(p, 5)
def ring():
    return trimesh.creation.extrude_polygon(Point(0,0).buffer(10).difference(Point(0,0).buffer(6)), 3)
# Maya: one Tinkercad-style STL with 4 separate pieces, one made of 2 overlapping shapes
star_m = star(); star_m.apply_translation([0,0,0])
cube = trimesh.creation.box([12,12,12]); cube.apply_translation([40,0,6])
knob = trimesh.creation.cylinder(radius=3, height=8); knob.apply_translation([40,0,14])  # overlaps cube -> same part
bar = trimesh.creation.box([60,6,3]); bar.apply_translation([0,40,1.5])
r = ring(); r.apply_translation([-40,0,0])
Path("tests/fixtures/students/Maya").mkdir(parents=True, exist_ok=True)
trimesh.util.concatenate([star_m,cube,knob,bar,r]).export("tests/fixtures/students/Maya/maya_design.stl")
# Leo: two files
Path("tests/fixtures/students/Leo").mkdir(parents=True, exist_ok=True)
h = heart(); h.export("tests/fixtures/students/Leo/heart.stl")
rocket = trimesh.creation.cylinder(radius=5, height=30); rocket.apply_translation([0,0,15])
cone = trimesh.creation.cone(radius=5, height=10); cone.apply_translation([0,0,30])
fin = trimesh.creation.box([22,2,8]); fin.apply_translation([0,0,4])
trimesh.util.concatenate([rocket,cone,fin]).export("tests/fixtures/students/Leo/rocket.stl")
