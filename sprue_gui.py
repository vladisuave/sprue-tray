#!/usr/bin/env python3
"""Add Sprues - a small window around sprue_tray.py for Mac and Windows.

Pick a saved Bambu Studio project (or drop it on the app / .exe). The tool
writes "<project> sprues.3mf" next to it and offers to open it in Bambu Studio.
"""
import io
import os
import queue
import subprocess
import sys
import threading
import traceback
from contextlib import redirect_stdout
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext

import sprue_tray

TITLE = "Add Sprues"
HELP = ("1. In Bambu Studio, put each student's parts together in their own area\n"
        "    (about 10 mm between students, 20 mm in front for the name).\n"
        "2. Save the project.\n"
        "3. Choose it here. A new copy with sprue trays is made next to it.")


class _QueueWriter(io.TextIOBase):
    def __init__(self, q):
        self.q = q

    def write(self, s):
        self.q.put(("log", s))
        return len(s)


class App:
    def __init__(self, root):
        self.root, self.q, self.out = root, queue.Queue(), None
        root.title(TITLE)
        root.geometry("760x520")
        root.minsize(560, 380)

        top = tk.Frame(root, padx=14, pady=12)
        top.pack(fill="x")
        tk.Label(top, text=HELP, justify="left", anchor="w").pack(fill="x")
        self.pick = tk.Button(top, text="Choose Bambu Studio project…", command=self.choose,
                              padx=14, pady=6)
        self.pick.pack(anchor="w", pady=(10, 0))

        self.status = tk.Label(root, text="", anchor="w", padx=14, font=("TkDefaultFont", 12, "bold"))
        self.status.pack(fill="x")
        self.log = scrolledtext.ScrolledText(root, height=14, wrap="word", padx=8, pady=6)
        self.log.pack(fill="both", expand=True, padx=14, pady=6)
        self.log.tag_config("warn", foreground="#b3261e")
        self.log.configure(state="disabled")

        bottom = tk.Frame(root, padx=14, pady=10)
        bottom.pack(fill="x")
        self.open_btn = tk.Button(bottom, text="Open in Bambu Studio", state="disabled",
                                  command=self.open_result, padx=10, pady=4)
        self.open_btn.pack(side="right")
        self.show_btn = tk.Button(bottom, text="Show file", state="disabled",
                                  command=self.show_result, padx=10, pady=4)
        self.show_btn.pack(side="right", padx=8)

        # files dropped on the Mac app icon / Dock
        try:
            root.createcommand("::tk::mac::OpenDocument", lambda *paths: paths and self.run(paths[0]))
        except tk.TclError:
            pass
        root.after(100, self.poll)

    # ---------- actions
    def choose(self):
        p = filedialog.askopenfilename(title="Choose a saved Bambu Studio project",
                                       filetypes=[("Bambu Studio project", "*.3mf")])
        if p:
            self.run(p)

    def run(self, path):
        path = Path(path)
        if path.suffix.lower() != ".3mf":
            messagebox.showerror(TITLE, "Please choose a Bambu Studio project saved as .3mf.")
            return
        if path.stem.endswith(" sprues"):
            messagebox.showerror(TITLE, "This file already has sprues.\n\nChoose the original "
                                        "project you saved from Bambu Studio, not the \"sprues\" copy.")
            return
        self.out = path.with_name(f"{path.stem} sprues.3mf")
        self.clear()
        self.set_busy(True, f"Working on {path.name}…")
        threading.Thread(target=self.work, args=(path, self.out), daemon=True).start()

    def work(self, path, out):
        try:
            with redirect_stdout(_QueueWriter(self.q)):
                problems = sprue_tray.sprue_project(path, out)
            self.q.put(("done", problems))
        except SystemExit as e:          # friendly messages from sprue_tray
            self.q.put(("error", str(e.code or e)))
        except Exception:
            self.q.put(("error", "Something went wrong:\n\n" + traceback.format_exc(limit=3)))

    def open_result(self):
        if not self.out:
            return
        if sys.platform == "darwin":
            if subprocess.run(["open", "-a", "BambuStudio", str(self.out)]).returncode != 0:
                subprocess.run(["open", str(self.out)])
        elif sys.platform == "win32":
            os.startfile(str(self.out))   # Bambu Studio is the usual .3mf handler
        else:
            subprocess.run(["xdg-open", str(self.out)])

    def show_result(self):
        if not self.out:
            return
        if sys.platform == "darwin":
            subprocess.run(["open", "-R", str(self.out)])
        elif sys.platform == "win32":
            subprocess.run(["explorer", "/select,", str(self.out)])
        else:
            subprocess.run(["xdg-open", str(self.out.parent)])

    # ---------- UI plumbing
    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    for line in val.splitlines(keepends=True):
                        line = line.split("   [")[0] + ("\n" if line.endswith("\n") and "   [" in line else "")
                        self.append(line, "warn" if line.lstrip().startswith("!") else None)
                elif kind == "done":
                    self.set_busy(False, "Done - no problems found." if not val else
                                  f"Done, but {val} problem(s) - see the red lines, fix the layout "
                                  "in Bambu Studio and run again.")
                    self.append(f"\nSaved: {self.out}\n")
                    self.open_btn.configure(state="normal")
                    self.show_btn.configure(state="normal")
                elif kind == "error":
                    self.set_busy(False, "Couldn't add sprues.")
                    self.append(val + "\n", "warn")
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def append(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", text, tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.open_btn.configure(state="disabled")
        self.show_btn.configure(state="disabled")

    def set_busy(self, busy, msg):
        self.status.configure(text=msg)
        self.pick.configure(state="disabled" if busy else "normal")
        self.root.configure(cursor="watch" if busy else "")


def main():
    root = tk.Tk()
    app = App(root)
    # a project dropped on the .exe (Windows) or passed on the command line
    args = [a for a in sys.argv[1:] if not a.startswith("-psn")]
    if args:
        root.after(300, lambda: app.run(args[0]))
    root.mainloop()


if __name__ == "__main__":
    main()
