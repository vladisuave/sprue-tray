# sprue-tray

Adds model-kit style **sprue trays** to a class print job for the 3D Printing
Center: each student's parts get a frame with their name on it, joined to the
parts by thin breakaway sprues. A tray comes off the bed as one piece, and
students snap their parts free when they're ready.

## Setup (macOS)

```sh
cd ~/Documents/SprueTray
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Easy way: the Add Sprues app (Mac and Windows, no Python needed)

Open **Add Sprues** and click *Choose Bambu Studio project…*. You can also drop
a project onto the app icon (Mac) or onto `Add Sprues.exe` (Windows). The
window lists each student's tray, shows any problems in red, and has buttons to
open the result in Bambu Studio or show the file.

The first time it's opened, the app isn't from an identified developer, so:
- **Mac:** right-click the app, choose **Open**, then **Open** again.
- **Windows:** if SmartScreen appears, click **More info**, then **Run anyway**.
- On Windows, keep the whole unzipped `Add Sprues` folder together and run
  `Add Sprues.exe` inside it.

**Building the apps**
- Windows + Mac (Apple Silicon and Intel): the GitHub Actions workflow
  `.github/workflows/build-apps.yml` builds all three zips. Run it from the
  Actions tab.
- Mac, locally:
  ```sh
  /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 -m venv .venv-build
  .venv-build/bin/pip install -r requirements.txt pyinstaller
  .venv-build/bin/pyinstaller --noconfirm AddSprues.spec   # -> dist/Add Sprues.app
  ```
  Use python.org's Python: Homebrew's has no Tk, which the window needs.

## Use

1. **Lay out in Bambu Studio.** Import the students' STLs and put each student's
   parts together in their own area of a plate, using as many plates as you need.
   Leave about **10 mm** between students' groups, and about **20 mm** in front
   of each group for the name plate. Keep clear of the printer's front-left
   no-print corner. Object names must start with the student's name
   (`Maya rocket.stl`, `ava ready body.stl_1`, `Leo_star.stl` all work; Bambu's
   `_1`, `_2` copy suffixes are fine).
2. **Save the project.**
3. **Run:**
   ```sh
   .venv/bin/python sprue_tray.py "Period 1.3mf"
   ```
   For each student on each plate, this:
   - draws a frame around their parts (2 layers tall), with their name on a
     plate along the front,
   - joins every part to the **closest side** of the frame with a sprue that
     narrows to a breakaway neck (parts boxed in by other parts connect to a
     neighbour's sprue instead),
   - **assembles** the student's parts and tray into one object named after
     the student, so they can't be pulled apart by accident.

   No part is moved or deleted. It writes `Period 1 sprues.3mf` next to the
   original (which isn't changed), with your printer and filament settings
   kept, plus top-down previews in `Period 1 sprues previews/`. Then it opens
   the new file in Bambu Studio.
4. **Check and slice.** Look over the trays in Bambu Studio, then slice and send.
   Don't press *Arrange* on a plate that already has trays.

The script prints a `!` warning, and you should fix the layout and run it again
(on the original project), if:
- two students' trays overlap, or a tray runs over someone else's part,
- a tray goes off the plate or into the no-print corner,
- a part is boxed in by other parts and couldn't get a sprue.

Options: `--by-plate` gives one tray per plate, named after the plate.
`--no-open`, `--no-previews`, `-o other.3mf`, `--layer-h 0.2`, and
`--frame-layers 2` set the frame/sprue height in layers. Other sizes (gaps,
frame width, tab neck) are in the `P` dict at the top of `sprue_tray.py`.

### Helper: one plate per student

If a project's plates have got shuffled, this puts each student's objects on
their own plate, named after them. The group is centred on the plate, with
parts spaced 7 mm apart so sprues fit between them. It writes
`Period 1 by student.3mf` and doesn't change the original. Unlike the sprue
tool, it **does** move objects (it never rotates them). If one student's parts
don't fit on a plate, they continue on "Name (2)".

```sh
.venv/bin/python tools/split_by_student.py "Period 1.3mf"
```

Then check it in Bambu Studio, save, and add sprues as usual.

### Older mode: pack parts into new trays

This re-arranges the parts into a packed tray per student. The result is
geometry only, so import it into an open project:

```sh
.venv/bin/python sprue_tray.py students/ -o trays/               # students/<Name>/*.stl
.venv/bin/python sprue_tray.py --name Maya a.stl b.stl -o trays/
```

## Test

```sh
.venv/bin/python sprue_tray.py tests/fixtures/class_project.3mf --no-open
```

`tools/make_demo.py` and `tools/make_bambu_project.py` regenerate the fixtures
(run them from the repo root). The synthetic project is fine for the script,
but the Bambu Studio CLI can't slice it because it has no real printer
settings. Test against a real saved project for that:

```sh
/Applications/BambuStudio.app/Contents/MacOS/BambuStudio --slice 0 \
    --outputdir /tmp/out --export-3mf resaved.3mf "Period 1 sprues.3mf"
```
