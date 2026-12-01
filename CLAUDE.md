# CLAUDE.md — sprue-tray

## Context
Tool for Vladi's elementary 3D Printing Center class (grades 3–5, Tinkercad on
Chromebooks, Bambu Lab printers). Goal: keep each student's printed parts together
and labeled after printing, but easy for kids to separate. Chosen design: a
model-kit **sprue frame** (rejected: shared raft with Z-gap — unreliable; dissimilar
material interface — needs AMS, rough part bottoms).

## Workflow (Vladi's, decided 2026-11-30, revised same day)
1. Teacher imports parts into Bambu Studio, configures supports (global or per object), saves.
2. `sprue_tray.py project.3mf` ARRANGES: per student a "strip" = two rows of parts
   with a name bar between them, sprues bar→parts, **no outer frame**. Strips are
   packed onto as few plates as possible. Writes `<project> sprues.3mf`.
3. Teacher inspects/moves things, saves, re-runs on the "sprues" file → TWEAK mode
   (auto-detected by parts named "<label> name tag"): keep all positions, rebuild
   only the "<label> sprues" part from the name tag to the parts.
`--keep-layout` = the earlier mode (frame around parts where they are, nothing moves).

## Design decisions
- Name bar, sprues: **2 layers (0.4 mm)**, user requirement; name text +2 layers.
- Rotation: parts and whole strips only by 90° (user choice: kids recognise parts).
- Each student = one assembled Bambu object: their parts + "name tag" part +
  "sprues" part. **Assembly is required** (separate overlapping objects →
  Bambu "G-code conflicts", tested). Two tray parts so tweak can find the bar
  without custom metadata (Bambu may drop unknown keys on save).
- Object settings written: `brim_type=no_brim` (auto-brim would merge into sprues);
  `enable_support=1` if any merged object needed supports. Verified with the CLI
  that per-object overrides persist through a Bambu re-save and take effect.
- Spacing isn't stored in the 3mf (Bambu's arrange spacing is an app setting), so
  we use P: part_gap 3, group_gap 4, support_gap +1.5 per side for parts that need
  supports (`needs_support`: object/global enable_support; "manual" types → no;
  "auto" → down-facing area >3 mm² above z 0.3).
- Strip: rows filled deepest-first (deep parts share a row); bar length = longer
  row or name width. Packing: MaxRects bottom-left with 90° rotation over plates
  (bed minus edge, `bed_exclude_area` blocked). Search: row-length factors for
  all students, then merge split students back while plate count doesn't grow
  (score = plates, then number of strips, then area). Real Period 1 project: 6
  students, 10 strips, 3 plates (needs ~2.3 plates of rectangle area; packing is
  of bounding rectangles, so there's slack around bulky heads).
- Sprues: `connect_piece` casts axis rays from each first-layer island to the
  network (bar/frame + earlier runners), picks the shortest side, 1–3 tabs by
  width, taper to `tab_neck`, bite `tab_bite`. Obstacles: other islands + outline
  at z≤1.3 (low overhangs). Islands grouped into physical parts (bbox-touching
  shells); a part only warns if none of its islands connect. Fallback: one
  angled sprue to the nearest network point.
- Objects are arranged as units: a multi-piece STL in one object can box a piece
  in (fixture Maya). Advise Bambu "Split → To objects"; auto-split is a TODO.
- Student = first word of object name (`student_of`; strips `.stl_N`).

## Bambu project format notes (from real BambuStudio 02.09.01.70 project)
- `3D/3dmodel.model`: top objects with `<components p:path=/3D/Objects/object_N.model>`;
  build items carry world transforms; plates are offset in world coords.
- Sub-model files are listed in `3D/_rels/3dmodel.model.rels` (we append ours).
- `Metadata/model_settings.config`: `<object>` (name, extruder, `<part>` with
  `matrix` metadata, which is not equal to the component transform; we apply the
  same rebase to both), `<plate>` `model_instance`s (object_id, identify_id),
  `<assemble>` items. `cut_information.xml` is indexed by object order, so it's
  dropped when merging (warns if any real cuts).
- Code: `bambu3mf.py` (BambuProject: objects/settings/plates read; move_object,
  set_plates, assemble, replace_part, save). Merge math: new item T = translation
  to tray centre; component' = T⁻¹·item·component.
- Bambu re-save consolidates our `3D/Objects/sprue_*.model` files into its own
  `object_N.model` files; replace_part only deletes files it created.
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
- Arrange + tweak verified with the Bambu CLI on a copy of Period 1 (all plates slice;
  tweak moves nothing; only pre-existing unsupported-overhang warnings from the
  students' designs). Not yet opened in the Bambu Studio GUI, nor printed. Do a test print, then tune
  tab strength (`tab_neck`, frame_layers).
- Ideas raised: name as separate part for 2-colour AMS printing; class roster CSV;
  macOS drag-and-drop wrapper (Shortcut/Automator); maybe an OrcaSlicer 2.5 Python
  plugin later (its documented API is read-only for the model as of late 2026, so
  it can't add the trays itself).
