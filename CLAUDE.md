# CLAUDE.md — sprue-tray

## Context
Tool for Vladi's elementary 3D Printing Center class (grades 3–5, Tinkercad on
Chromebooks, Bambu Lab printers). Goal: keep each student's printed parts together
and labeled after printing, but easy for kids to separate. Chosen design: a
model-kit **sprue frame** (rejected: shared raft with Z-gap — unreliable; dissimilar
material interface — needs AMS, rough part bottoms).

## Workflow (Vladi's, decided 2026-11-30)
1. Lay out students' parts grouped per student across plates in Bambu Studio.
2. Save project. 3. Run `sprue_tray.py project.3mf` → writes `<project> sprues.3mf`
(input untouched), opens it in Bambu Studio. 4. Review, slice, print.
The script must **not move or delete parts**; trays are built around the layout.

## Design decisions
- Parts print directly on the bed (smooth bottoms). Frame + sprues + name plate
  are **2 layers tall (0.4 mm @ 0.2 mm)**, user requirement. Name text is raised
  another `text_layers` (default 2).
- Per (plate, student): frame = bbox of all parts' full XY projection + `gap`,
  `frame_w` bars, name plate (`plate_d`) along the front (−Y); frame widens if
  the name doesn't fit (text shrinks to ≥5 mm first).
- "Pieces" = islands of the first-layer outline (section at z=0.1). Each piece
  gets 1–3 straight sprues to the closest frame side (axis-aligned rays; score =
  missing tabs, then mean length). Long sprues are `runner_w` bars, ending in a
  taper to `tab_neck` that bites `tab_bite` into the part. Pieces nearest the
  frame go first; later ones may join earlier runners. Fallback: one sprue at
  any angle to the nearest frame/runner point. Sprues avoid other pieces and
  their outline up to z≈1.3 mm (so they can't fuse to low overhangs).
- **Assembly is required**: student objects + tray part merged into one object
  per student. Tested: separate overlapping objects → Bambu "G-code conflicts".
- Student = first word of object name (`student_of`; strips `.stl_N` suffixes).
- Checks (warn, still write): tray overlaps another group's tray/parts, off
  plate (Bambu plate grid: ceil(sqrt(n)) cols, 1.2× bed pitch, rows go −Y),
  intersects `bed_exclude_area` (P1S front-left 18×28).

## Bambu project format notes (from real BambuStudio 02.09.01.70 project)
- `3D/3dmodel.model`: top objects with `<components p:path=/3D/Objects/object_N.model>`;
  build items carry world transforms; plates are offset in world coords.
- Sub-model files are listed in `3D/_rels/3dmodel.model.rels` (we append ours).
- `Metadata/model_settings.config`: `<object>` (name, extruder, `<part>` with
  `matrix` metadata, which is not equal to the component transform; we apply the
  same rebase to both), `<plate>` `model_instance`s (object_id, identify_id),
  `<assemble>` items. `cut_information.xml` is indexed by object order, so it's
  dropped when merging (warns if any real cuts).
- Merge math: new item T = translation to tray centre; component' = T⁻¹·item·component.
- Verified with the Bambu CLI (`--slice N --export-3mf`): output loads and slices,
  and all parts have identical world bounds after Bambu re-saves (incl. scaled
  and rotated objects). The CLI segfaults on the synthetic fixture (stub
  project_settings), so test with real projects (Vladi's are in
  `~/Documents/3D Printing/Learning/3DPrintingCenter/Year2/`; copy them, never modify).

## Status / next steps
- GUI: `sprue_gui.py` (tkinter) → standalone app via `AddSprues.spec` (PyInstaller).
  Must be shareable with non-terminal users on **Windows and Mac**. Mac arm64 build
  verified locally (85 MB; processes a project end-to-end). Windows + Intel Mac are
  built by `.github/workflows/build-apps.yml`, which hasn't run yet (no GitHub repo yet).
  Unsigned: Gatekeeper right-click→Open, SmartScreen "Run anyway".
- Not yet opened in the Bambu Studio GUI, nor printed. Do a test print, then tune
  tab strength (`tab_neck`, frame_layers).
- Ideas raised: name as separate part for 2-colour AMS printing; class roster CSV;
  macOS drag-and-drop wrapper (Shortcut/Automator); maybe an OrcaSlicer 2.5 Python
  plugin later (its documented API is read-only for the model as of late 2026, so
  it can't add the trays itself).
