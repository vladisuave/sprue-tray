"""Build a test project in Bambu Studio's 3MF project layout."""
import zipfile, uuid, trimesh, numpy as np
def mesh_xml(oid, m):
    v="\n".join(f'     <vertex x="{a:.6f}" y="{b:.6f}" z="{c:.6f}"/>' for a,b,c in m.vertices)
    t="\n".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a,b,c in m.faces)
    return f'  <object id="{oid}" p:UUID="{uuid.uuid4()}" type="model">\n   <mesh>\n    <vertices>\n{v}\n    </vertices>\n    <triangles>\n{t}\n    </triangles>\n   </mesh>\n  </object>'
HDR='<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">\n'
# (object name, plate, [(part name, mesh, subtype)], item transform)
maya = trimesh.load("tests/fixtures/students/Maya/maya_design.stl"); maya.apply_translation(-maya.bounds.mean(0)*[1,1,0])
mod = trimesh.creation.box([10,10,10])
heart = trimesh.load("tests/fixtures/students/Leo/heart.stl")
rocket = trimesh.load("tests/fixtures/students/Leo/rocket.stl")
objs = [("Maya.stl",1,[("Maya.stl",maya,"normal_part"),("Modifier",mod,"modifier_part")],"1 0 0 0 1 0 0 0 1 128 128 0"),
        ("Leo - heart.stl",2,[("Leo - heart.stl",heart,"normal_part")],"1.2 0 0 0 1.2 0 0 0 1.2 435 100 0"),   # scaled 120%
        ("Leo - rocket.stl",2,[("Leo - rocket.stl",rocket,"normal_part")],"0 1 0 -1 0 0 0 0 1 470 160 0")]     # rotated 90
z=zipfile.ZipFile("tests/fixtures/class_project.3mf","w",zipfile.ZIP_DEFLATED)
root=HDR+' <metadata name="Application">BambuStudio-02.03.00.70</metadata>\n <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n'
build=' <build>\n'; cfg='<?xml version="1.0" encoding="UTF-8"?>\n<config>\n'; plates={}
next_id=1
for i,(name,plate,parts,xf) in enumerate(objs):
    sub=HDR+' <resources>\n'; comps=[]; cfgparts=''
    for pname,m,st in parts:
        sub+=mesh_xml(next_id,m)+"\n"; comps.append(next_id)
        cfgparts+=f'    <part id="{next_id}" subtype="{st}">\n      <metadata key="name" value="{pname}"/>\n    </part>\n'
        next_id+=1
    sub+=' </resources>\n <build/>\n</model>\n'
    path=f"3D/Objects/object_{i+1}.model"; z.writestr(path,sub)
    top=next_id; next_id+=1
    root+=f'  <object id="{top}" p:UUID="{uuid.uuid4()}" type="model">\n   <components>\n'+"".join(f'    <component p:path="/{path}" objectid="{c}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n' for c in comps)+'   </components>\n  </object>\n'
    build+=f'  <item objectid="{top}" transform="{xf}" printable="1"/>\n'
    cfg+=f'  <object id="{top}">\n    <metadata key="name" value="{name}"/>\n    <metadata key="extruder" value="1"/>\n{cfgparts}  </object>\n'
    plates.setdefault(plate,[]).append(top)
for pid,ids in plates.items():
    cfg+=f'  <plate>\n    <metadata key="plater_id" value="{pid}"/>\n    <metadata key="plater_name" value="{["","Maya","Leo"][pid]}"/>\n'+"".join(f'    <model_instance>\n      <metadata key="object_id" value="{o}"/>\n      <metadata key="instance_id" value="0"/>\n    </model_instance>\n' for o in ids)+'  </plate>\n'
cfg+='</config>\n'
z.writestr("3D/3dmodel.model",root+' </resources>\n'+build+' </build>\n</model>\n')
z.writestr("Metadata/model_settings.config",cfg)
z.writestr("Metadata/project_settings.config",'{"layer_height": "0.2"}')
z.writestr("_rels/.rels",'<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n</Relationships>\n')
z.writestr("[Content_Types].xml",'<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n</Types>\n')
z.writestr("3D/_rels/3dmodel.model.rels",'<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'+"".join(f' <Relationship Target="/3D/Objects/object_{i+1}.model" Id="rel-{i+1}" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n' for i in range(len(objs)))+'</Relationships>\n')
z.close(); print("ok")
