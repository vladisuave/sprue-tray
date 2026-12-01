# PyInstaller recipe for the standalone "Add Sprues" app (Mac .app / Windows .exe folder).
# Build on each OS (PyInstaller can't cross-compile):   pyinstaller AddSprues.spec
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("trimesh") + collect_data_files("matplotlib", subdir="mpl-data/fonts/ttf")
binaries = collect_dynamic_libs("manifold3d")

a = Analysis(
    ["sprue_gui.py"],
    datas=datas,
    binaries=binaries,
    hiddenimports=["manifold3d", "mapbox_earcut", "lxml.etree", "shapely", "networkx", "rtree"],
    excludes=["matplotlib.backends.backend_qt5agg", "matplotlib.backends.backend_qtagg",
              "PyQt5", "PySide2", "PyQt6", "PySide6", "IPython", "pytest", "scipy.tests"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Add Sprues",
          console=False, argv_emulation=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Add Sprues", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Add Sprues.app",
        bundle_identifier="org.sprue-tray.add-sprues",
        info_plist={
            "CFBundleShortVersionString": "1.0",
            "NSHighResolutionCapable": True,
            # lets a project be dropped on the app icon
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName": "3MF project",
                "CFBundleTypeExtensions": ["3mf"],
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
            }],
        },
    )
