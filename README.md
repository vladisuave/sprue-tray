# sprue-tray

Arranges a class print job and adds model-kit style **sprues** for the 3D
Printing Center. Each student's parts are laid out in two rows with a **name
bar** between them. Every part is joined to the bar by a thin breakaway sprue.
A student's tray comes off the bed as one piece, and they snap their parts free
when they're ready. The students' trays are packed onto as few plates as
possible.

```
  [part]  [part]   [part]
    |       |        |
  ======= MAYA ===========
    |      |       |
  [part] [part]  [part]
```

## Workflow

1. **Bambu Studio:** import the students' parts and set up supports, either for
   the whole project or per object. Object names must start with the student's
   name: `Maya rocket.stl`, `ava ready body.stl_1` and `Leo_star.stl` all work,
   and Bambu's `_1`, `_2` copy suffixes are fine. Save the project.
   - If one STL contains several separate pieces, right-click it and choose
     **Split → To objects**, so each piece can be placed on its own.
2. **Run the sprue tool** on the saved project, using the app or the command
   line (below). It:
   - arranges every student's parts into a tray (parts and trays only ever
     turn by 90°, and always stay flat side down),
   - packs the trays onto as few plates as it can, keeping students in one
     tray unless splitting them saves a whole plate,
   - leaves extra room around parts that will get supports,
   - turns off brims for the trays, since a brim would merge into the sprues,
   - makes each tray one object named after the student, containing their
     parts, a **name tag** part (bar + name) and a **sprues** part,
   - writes `Period 1 sprues.3mf` next to your project. The original isn't
     changed, and your printer and filament settings are kept.
3. **Inspect** in Bambu Studio. You can move whole trays, or move single parts
   within a tray. Then **save and run the tool again on the "sprues" file**.
   This is **tweak mode**: everything stays exactly where you put it, and only
   the sprues are rebuilt, from each name tag to wherever the parts now are. A
   backup is kept as `… sprues (before tweak).3mf`.
4. Slice and print. Don't press *Arrange* in Bambu afterwards.

The tool prints a `!` warning, and you should fix it and run again, if a part
couldn't get a sprue, if a tray goes off a plate or into the no-print corner,
or if two students' trays run into each other.

## The Add Sprues app (Mac and Windows, no Python needed)

Open **Add Sprues** and click *Choose Bambu Studio project…*. You can also drop
a project onto the app (Mac) or onto `Add Sprues.exe` (Windows). Choosing a
"sprues" file runs tweak mode. The window shows each student's tray and any
problems in red, with buttons to open the result in Bambu Studio or show the
file.

The apps aren't signed, so the first time:
- **Mac:** right-click the app, choose **Open**, then **Open** again.
- **Windows:** if SmartScreen appears, click **More info**, then **Run anyway**.
- On Windows, keep the unzipped `Add Sprues` folder together and run
  `Add Sprues.exe` inside it.

## Command line (macOS)

```sh
cd ~/Documents/SprueTray
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # once

.venv/bin/python sprue_tray.py "Period 1.3mf"            # arrange + sprues
.venv/bin/python sprue_tray.py "Period 1 sprues.3mf"     # tweak mode
.venv/bin/python sprue_tray.py "Period 1.3mf" --keep-layout   # don't arrange
```

- `--keep-layout` frames each student's parts where you placed them, with a
  name plate along the front. Nothing moves.
- `--previews` also saves a top-down picture of each plate.
- `--no-open` doesn't open the result in Bambu Studio.
- `-o other.3mf` writes to a different file.
- `--layer-h 0.2` and `--frame-layers 2` set the height of the name bars and
  sprues.

Spacing and sizes are in the `P` dict at the top of `sprue_tray.py`:
`part_gap` (between parts, 3 mm), `group_gap` (between students, 4 mm),
`support_gap` (extra room around parts with supports, 1.5 mm), `plate_d`
(name bar depth), `tab_neck` (sprue break point, 0.8 mm).

Bambu Studio doesn't save its Arrange spacing in the project. The tool uses its
own gaps, plus each object's support setting (or the project's).

### Helper: one plate per student

`tools/split_by_student.py "Period 1.3mf"` puts each student's objects on their
own plate (`… by student.3mf`). It's useful with `--keep-layout`.

## Building the apps

- **Windows + Mac (Apple Silicon and Intel):** the GitHub Actions workflow
  `.github/workflows/build-apps.yml` builds all three zips. Run it from the
  Actions tab, or push a tag like `v1.1`.
- **Mac, locally:**
  ```sh
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 -m venv .venv-build
  .venv-build/bin/pip install -r requirements.txt pyinstaller
  .venv-build/bin/pyinstaller --noconfirm AddSprues.spec   # -> dist/Add Sprues.app
  ```
  Use python.org's Python: Homebrew's has no Tk, which the window needs.

## Testing

```sh
.venv/bin/python sprue_tray.py tests/fixtures/class_project.3mf --no-open --previews
```

The synthetic fixture checks the script. To check the result in Bambu Studio's
own slicer, use a copy of a real saved project:

```sh
/Applications/BambuStudio.app/Contents/MacOS/BambuStudio --slice 0 --outputdir /tmp/out "Period 1 sprues.3mf"
```
