"""Tk user interface of the event viewer (saberdaq-viewer.py).

    +-- data ------+-- plot -------------------------------+-- Info | Analysis | File --+
    | folders,     | matplotlib toolbar (zoom, pan, ...)   |                            |
    | files and    | waveform + overlays                   |  event / pulse info,       |
    | live streams |                                       |  module settings,          |
    |              | |< < [event] of N > >|  channel [..]  |  file attributes           |
    +--------------+---------------------------------------+----------------------------+
    status bar

The open folders, recent files, display options and module settings are kept in
~/.config/saberdaq/viewer.json.

Classes:

    DataBrowser  the tree on the left (folders, files, live connections)
    ModulePanel  the "Analysis" tab: pulse finder, overlays and their parameters
    App          the main window; owns the event source, the renderer and the menus

The drawing itself is done by render.Renderer and the analysis by the plugin registry, so
this module only deals with widgets, navigation and settings.
"""

import os
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure

from . import plugin, settings as settings_file
from .render import Display, Renderer, save_report
from .sources import FileSource, LiveSource, parse_address
from .spectra import CLASSES, DEFAULT_COLORS, QUALITY, SpectrumData, SpectrumOptions, SpectrumPlot

DATA_EXT = (".hdf5", ".h5", ".hdf")     # files shown in the data browser
RECENT_MAX = 12                         # length of the Recent Files / Folders menus
FOLDER_REFRESH_MS = 5000                # how often the data browser re-reads open folders
LIVE_POLL_MS = 500                      # how often new live events are taken in
SPECTRA_REDRAW_MS = 1000                # the spectra window redraws at most this often
FILL_CHUNK = 20                         # events analysed between checks of the step time
SPECTRA_STEP_S = 0.2                    # a fill / recompute step runs this long, then lets
                                        # the GUI work
SPECTRA_JOB_REDRAW_MS = 2000            # the spectra redraw this often during a fill

KEYS_HELP = """\
→ / n        next event              ← / p       previous event
↓ / ↑        next / previous channel
Home / End   first / last event      g, Ctrl+G   go to event
f            follow new events (live)
b            subtract baseline       i           running integral
t            µs / ns                 l           log pulse height
s            save PNG in the current directory (event + info panel)

Ctrl+O  open file        Ctrl+D  open folder       Ctrl+L  connect to live DAQ
Ctrl+W  close file       Ctrl+S  save plot as...   Ctrl+R  reload modules
Ctrl+P  spectra window   Ctrl+Q  quit

Data browser: double-click or Enter opens a file; right-click for more.
The plot toolbar zooms and pans; its home button restores the full view."""


def human_size(n):
    """A size in bytes as short text: "512 B", "3.4 MB", ... (decimal units)."""
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000.0


# ---------------------------------------------------------------------------------------
# Data browser: folders, files and live streams
# ---------------------------------------------------------------------------------------

class DataBrowser(ttk.Frame):
    """Tree of opened folders (with their sub-folders and HDF5 files), single files and live
    connections.

    Folder contents are read when a folder is expanded and re-read every few seconds, so new
    runs appear while the DAQ is writing.

    Tree item ids encode what an item is:
        "R|path"               an opened folder (top level)
        "S|path"               a single file opened on its own (top level)
        "L|host:port"          a live connection (top level)
        "d|<root>|path"        a sub-folder, "f|<root>|path" a data file inside a folder
                               (<root>: id "R|path" of the opened folder it is in)
        "<folder id>|…"        placeholder child that makes an unread folder expandable
    """

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.nodes = {}             # iid -> (kind, path) ; kind: root, dir, file, single, live
        self.roots = []             # root iids in order

        # button bar
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=2, pady=(2, 0))
        ttk.Button(bar, text="+ Folder", width=8, command=app.ask_folder).pack(side="left")
        ttk.Button(bar, text="+ File", width=6, command=app.ask_file).pack(side="left")
        ttk.Button(bar, text="Close", width=6, command=self.close_selected).pack(side="left")
        ttk.Button(bar, text="⟳", width=3, command=self.refresh_all).pack(side="left")

        # the tree, with size and modification time columns
        self.tree = ttk.Treeview(self, columns=("size", "modified"), selectmode="browse")
        self.tree.heading("#0", text="data", anchor="w")
        self.tree.heading("size", text="size", anchor="e")
        self.tree.heading("modified", text="modified", anchor="w")
        self.tree.column("#0", width=200, stretch=True)
        self.tree.column("size", width=64, anchor="e", stretch=False)
        self.tree.column("modified", width=112, stretch=False)
        self.tree.tag_configure("active", foreground="#0b57d0",
                                font=("TkDefaultFont", 9, "bold"))
        self.tree.tag_configure("rootnode", font=("TkDefaultFont", 9, "bold"))
        self.tree.tag_configure("missing", foreground="#a33")

        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)

        self.tree.bind("<<TreeviewOpen>>", self.on_open_node)
        self.tree.bind("<Double-1>", self.on_activate)
        self.tree.bind("<Return>", self.on_activate)
        self.tree.bind("<Delete>", lambda e: self.close_selected())
        self.tree.bind("<Button-3>", self.on_menu)

        self.menu = tk.Menu(self, tearoff=False)        # context menu, filled by on_menu
        self.after(FOLDER_REFRESH_MS, self.periodic)

    # ---- roots --------------------------------------------------------------------------

    def add_folder(self, path, select=True):
        """Adds a folder as a top-level item (if not there yet); returns its item id."""
        path = os.path.abspath(os.path.expanduser(path))
        iid = "R|" + path
        if iid not in self.nodes:
            self.tree.insert("", "end", iid=iid, text=(os.path.basename(path) or path) + "/",
                             values=("", ""), tags=("rootnode",), open=True)
            self.nodes[iid] = ("root", path)
            self.roots.append(iid)
            self.sync(iid)
        if select:
            self.tree.selection_set(iid)
            self.tree.see(iid)
        return iid

    def add_single(self, path):
        """Adds a file as a top-level item unless an open folder shows it; returns its item id."""
        path = os.path.abspath(path)

        # already visible inside an opened folder?
        for iid, (kind, p) in self.nodes.items():
            if kind == "file" and p == path:
                return iid

        iid = "S|" + path
        if iid not in self.nodes:
            self.tree.insert("", "end", iid=iid, text=os.path.basename(path),
                             values=self.file_values(path), tags=("rootnode",))
            self.nodes[iid] = ("single", path)
            self.roots.append(iid)
        return iid

    def add_live(self, address):
        """Adds a live connection "host:port" as a top-level item; returns its item id."""
        iid = "L|" + address
        if iid not in self.nodes:
            self.tree.insert("", "end", iid=iid, text="live " + address, values=("", ""),
                             tags=("rootnode",))
            self.nodes[iid] = ("live", address)
            self.roots.append(iid)
        return iid

    def remove(self, iid):
        """Removes an item and everything below it."""
        if iid in self.roots:
            self.roots.remove(iid)
        for child in self.descendants(iid):
            self.nodes.pop(child, None)
        self.nodes.pop(iid, None)
        self.tree.delete(iid)

    def folders(self):
        """Paths of the opened (top-level) folders, in order."""
        return [self.nodes[i][1] for i in self.roots if self.nodes[i][0] == "root"]

    def descendants(self, iid):
        """Item ids of all items below iid (depth first)."""
        out = []
        for c in self.tree.get_children(iid):
            out.append(c)
            out += self.descendants(c)
        return out

    # ---- folder contents ----------------------------------------------------------------

    @staticmethod
    def file_values(path):
        """(size, modification time) columns of a file; ("", "missing") if it is gone."""
        try:
            st = os.stat(path)
        except OSError:
            return ("", "missing")
        return (human_size(st.st_size),
                time.strftime("%y-%m-%d %H:%M", time.localtime(st.st_mtime)))

    def sync(self, iid):
        """Makes the children of folder node iid match the directory (sub-folders, then data
        files)."""
        kind, path = self.nodes[iid]
        # id of the opened folder this one belongs to, part of the child ids: the item itself
        # for an opened folder, else <root> in "d|<root>|path" (both <root> and path may
        # contain '|', so cut the known path off the end)
        root = iid if kind == "root" else iid[2:len(iid) - len(path) - 1]

        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
        except OSError:
            self.tree.item(iid, tags=("missing",) + (("rootnode",) if kind == "root" else ()))
            return

        # want: (kind, path, text, column values) of the children the folder should have
        want = []
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir():
                    want.append(("dir", e.path, e.name + "/", ("", "")))
                elif e.name.lower().endswith(DATA_EXT):
                    want.append(("file", e.path, e.name, self.file_values(e.path)))
            except OSError:
                continue
        want.sort(key=lambda w: w[0] != "dir")      # folders first, both sorted by name

        # update or insert the wanted children, at their position
        children = list(self.tree.get_children(iid))
        wanted_ids = []
        for i, (k, p, text, values) in enumerate(want):
            cid = f"{k[0]}|{root}|{p}"
            wanted_ids.append(cid)
            if cid in self.nodes:
                self.tree.item(cid, values=values)
                if self.tree.index(cid) != i:
                    self.tree.move(cid, iid, i)
            else:
                self.tree.insert(iid, i, iid=cid, text=text, values=values)
                self.nodes[cid] = (k, p)
                if k == "dir":      # placeholder so that it can be expanded; filled when opened
                    self.tree.insert(cid, "end", iid=cid + "|…", text="…")

        # remove the children that are gone from the directory (but keep the placeholder)
        for c in children:
            if c not in wanted_ids:
                if c.endswith("|…"):
                    continue
                for d in self.descendants(c):
                    self.nodes.pop(d, None)
                self.nodes.pop(c, None)
                self.tree.delete(c)

        self.mark_active()

    def on_open_node(self, _e=None):
        """A folder was expanded: replace its placeholder by its contents."""
        iid = self.tree.focus()
        if iid in self.nodes and self.nodes[iid][0] in ("root", "dir"):
            placeholder = iid + "|…"
            if self.tree.exists(placeholder):
                self.tree.delete(placeholder)
            self.sync(iid)

    def refresh_all(self):
        """Re-reads every expanded folder and updates the columns of single files."""
        def walk(iid):
            # only expanded folders: the contents of closed ones are read when opened
            if self.nodes.get(iid, ("",))[0] in ("root", "dir") and self.tree.item(iid, "open"):
                self.sync(iid)
                for c in self.tree.get_children(iid):
                    walk(c)

        for r in list(self.roots):
            kind, path = self.nodes[r]
            if kind == "single":
                self.tree.item(r, values=self.file_values(path))
            walk(r)

    def periodic(self):
        """refresh_all() every FOLDER_REFRESH_MS, even after an error."""
        try:
            self.refresh_all()
        finally:
            self.after(FOLDER_REFRESH_MS, self.periodic)

    # ---- active item --------------------------------------------------------------------

    def mark_active(self):
        """Highlights the item(s) of the file or live connection currently shown."""
        src = self.app.source
        target = None
        if src is not None:
            target = ("live", src.address) if src.live else (None, src.path)

        for iid, (kind, p) in self.nodes.items():
            tags = [t for t in self.tree.item(iid, "tags") if t != "active"]
            if target and p == target[1] and (kind == "live") == (target[0] == "live"):
                tags.append("active")
            self.tree.item(iid, tags=tags)

    # ---- user actions -------------------------------------------------------------------

    def on_activate(self, e=None):
        """Double-click / Enter: opens the file or connects to the live stream of the item."""
        # a double-click acts on the row under the mouse, Enter on the focused row
        iid = self.tree.identify_row(e.y) \
            if e is not None and hasattr(e, "y") and e.type == tk.EventType.ButtonPress \
            else self.tree.focus()
        if not iid:
            iid = self.tree.focus()
        if iid not in self.nodes:
            return

        kind, path = self.nodes[iid]
        if kind in ("file", "single"):
            self.app.open_file(path)
            return "break"
        if kind == "live":
            # connect only if not already showing this stream
            if not (self.app.source is not None and self.app.source.live
                    and self.app.source.address == path):
                self.app.open_live(path)
            return "break"

    def close_selected(self):
        """Closes the top-level item of the selection (folder, file or live connection)."""
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        # close the top-level item the selection belongs to
        while self.tree.parent(iid):
            iid = self.tree.parent(iid)
        self.app.close_item(iid)

    def on_menu(self, e):
        """Right-click: context menu for the item under the mouse."""
        iid = self.tree.identify_row(e.y)
        self.menu.delete(0, "end")

        if iid and iid in self.nodes:
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            kind, path = self.nodes[iid]

            # actions on the item itself
            if kind in ("file", "single"):
                self.menu.add_command(label="Open", command=lambda: self.app.open_file(path))
            if kind == "live":
                self.menu.add_command(label="Connect", command=lambda: self.app.open_live(path))
            if kind in ("root", "dir"):
                self.menu.add_command(label="Refresh", command=lambda: self.sync(iid))
            if kind == "dir":
                self.menu.add_command(label="Open as separate folder",
                                      command=lambda: self.add_folder(path))
            if kind != "live":
                self.menu.add_command(label="Copy path", command=lambda: self.app.copy_text(path))
            self.menu.add_separator()

            # closing the top-level item it belongs to
            top = iid
            while self.tree.parent(top):
                top = self.tree.parent(top)
            label = {"root": "Close folder", "single": "Close file",
                     "live": "Disconnect"}[self.nodes[top][0]]
            self.menu.add_command(label=label + f"  ({self.tree.item(top, 'text')})",
                                  command=lambda: self.app.close_item(top))
            self.menu.add_separator()

        self.menu.add_command(label="Open folder...", command=self.app.ask_folder)
        self.menu.add_command(label="Open file...", command=self.app.ask_file)
        self.menu.tk_popup(e.x_root, e.y_root)


# ---------------------------------------------------------------------------------------
# Module settings
# ---------------------------------------------------------------------------------------

class ModulePanel(ttk.Frame):
    """Choice of the pulse finder, switches for the overlays and the parameters of a module."""

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.reg = app.registry
        self.current = None          # module whose parameters are shown

        # pulse finder: drop-down list
        f = ttk.LabelFrame(self, text="pulse finder")
        f.pack(fill="x", padx=4, pady=4)
        self.finder_var = tk.StringVar(value=self.reg.finder_name)
        self.finder_box = ttk.Combobox(f, textvariable=self.finder_var, state="readonly")
        self.finder_box.pack(fill="x", padx=4, pady=4)
        self.finder_box.bind("<<ComboboxSelected>>", self.on_finder)

        # overlays: one check box per overlay, filled by rebuild()
        self.ov_frame = ttk.LabelFrame(self, text="overlays (click a name for its settings)")
        self.ov_frame.pack(fill="x", padx=4, pady=4)
        self.ov_vars = {}

        # parameters of the selected module, filled by show()
        self.settings = ttk.LabelFrame(self, text="settings")
        self.settings.pack(fill="both", expand=True, padx=4, pady=4)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=4, pady=(0, 4))
        ttk.Button(bar, text="Load module...", command=app.ask_module).pack(side="left")
        ttk.Button(bar, text="Reload", command=app.reload_modules).pack(side="left")
        ttk.Button(bar, text="Help", command=app.show_module_help).pack(side="left")

        self.rebuild()

    def rebuild(self):
        """Re-creates the finder list and overlay switches (after modules were (re)loaded)."""
        self.finder_box["values"] = self.reg.names("finder")
        self.finder_var.set(self.reg.finder_name or "")

        for w in self.ov_frame.winfo_children():
            w.destroy()
        self.ov_vars = {}
        for n in self.reg.names("overlay"):
            row = ttk.Frame(self.ov_frame)
            row.pack(fill="x")
            v = tk.BooleanVar(value=n in self.reg.enabled)
            self.ov_vars[n] = v
            ttk.Checkbutton(row, variable=v,
                            command=lambda n=n: self.on_overlay(n)).pack(side="left")

            # clicking the name shows the overlay's settings
            lab = ttk.Label(row, text=n, cursor="hand2")
            lab.pack(side="left")
            lab.bind("<Button-1>", lambda e, n=n: self.show(n))

            src = self.reg.classes[n].source
            if src != "built-in":
                ttk.Label(row, text=f"({os.path.basename(src)})",
                          foreground="gray").pack(side="left", padx=4)

        name = self.current if self.current in self.reg.classes else self.reg.finder_name
        if name:
            self.show(name)

    def sync_vars(self):
        """Updates the finder list and check boxes from the registry (changed via the menus)."""
        self.finder_var.set(self.reg.finder_name or "")
        for n, v in self.ov_vars.items():
            v.set(n in self.reg.enabled)

    def on_finder(self, _e=None):
        """A pulse finder was chosen in the drop-down list."""
        self.reg.set_finder(self.finder_var.get())
        self.show(self.reg.finder_name)
        self.app.module_changed()

    def on_overlay(self, n):
        """The check box of overlay n was toggled."""
        self.reg.enable(n, self.ov_vars[n].get())
        self.show(n)
        self.app.module_changed()

    def show(self, name):
        """Shows the description and the parameters of module `name`."""
        self.current = name
        for w in self.settings.winfo_children():
            w.destroy()

        m = self.reg.get(name)
        self.settings.configure(text=f"settings: {name}  ({m.kind})")
        ttk.Label(self.settings, text=m.description or "(no description)", wraplength=300,
                  foreground="#444", justify="left").pack(fill="x", padx=4, pady=(2, 6))

        # one grid row per parameter (name and widget), followed by a row with its help text
        grid = ttk.Frame(self.settings)
        grid.pack(fill="x", padx=4)
        grid.columnconfigure(1, weight=1)
        for row, prm in enumerate(m.params):
            ttk.Label(grid, text=prm.name).grid(row=2 * row, column=0, sticky="w", padx=(0, 6))
            value = m.p[prm.name]

            # widget by type: check box, drop-down list or entry (applied on Enter / focus out)
            if prm.kind is bool:
                var = tk.BooleanVar(value=value)
                wdg = ttk.Checkbutton(
                    grid, variable=var,
                    command=lambda prm=prm, var=var: self.set_param(m, prm, var.get(), None))
            elif prm.choices is not None:
                var = tk.StringVar(value=str(value))
                wdg = ttk.Combobox(grid, textvariable=var, values=[str(c) for c in prm.choices],
                                   state="readonly")
                wdg.bind("<<ComboboxSelected>>",
                         lambda e, prm=prm, var=var: self.set_param(m, prm, var.get(), None))
            else:
                var = tk.StringVar(value=f"{value:g}" if isinstance(value, float) else str(value))
                wdg = tk.Entry(grid, textvariable=var, width=12)
                apply = lambda e, prm=prm, var=var, wdg=wdg: \
                    self.set_param(m, prm, var.get(), wdg)  # noqa: E731
                wdg.bind("<Return>", apply)
                wdg.bind("<FocusOut>", apply)
            wdg.grid(row=2 * row, column=1, sticky="ew", pady=1)

            if prm.help:
                ttk.Label(grid, text=prm.help, foreground="gray", font=("TkDefaultFont", 8),
                          wraplength=280, justify="left").grid(
                    row=2 * row + 1, column=0, columnspan=2, sticky="w", pady=(0, 3))

        bar = ttk.Frame(self.settings)
        bar.pack(fill="x", padx=4, pady=6)
        ttk.Button(bar, text="Reset to defaults", command=lambda: self.reset(m)).pack(side="left")
        ttk.Label(bar, text=os.path.basename(m.source), foreground="gray").pack(side="right")

    def set_param(self, m, prm, value, widget):
        """Applies a value entered by the user; an invalid one turns the entry widget red."""
        try:
            new = prm.convert(value)
        except ValueError as e:
            if widget is not None:
                widget.configure(background="#f6c6c6")
            self.app.status(str(e))
            return

        if widget is not None:
            widget.configure(background="white")
        if new != m.p[prm.name]:
            m.set_value(prm.name, new)
            self.app.module_changed()

    def reset(self, m):
        """Sets the parameters of module m back to their defaults."""
        m.reset()
        self.show(m.name)
        self.app.module_changed()


# ---------------------------------------------------------------------------------------
# Spectra window
# ---------------------------------------------------------------------------------------

class SpectraWindow:
    """Pulse-height spectrum, charge spectrum and height vs charge of the channel shown in the
    main window, coloured by population (the classes of the "pulse quality" overlay).

    The data (App.spectra, a spectra.SpectrumData) is filled by the App: from every live event,
    or from a whole file on request. This window only draws it and holds the controls; the
    options are App.spectra_opts and are saved with the settings.
    """

    def __init__(self, app):
        self.app = app
        self.top = tk.Toplevel(app.root)
        self.top.title("saberdaq spectra")
        self.top.geometry(app.settings.get("spectra_geometry", "1250x820"))
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.after_redraw = None        # id of the pending redraw
        opt = app.spectra_opts

        # controls on the right, plot on the left
        side = ttk.Frame(self.top, padding=6)
        side.pack(side="right", fill="y")
        plot = ttk.Frame(self.top)
        plot.pack(side="left", fill="both", expand=True)

        self.fig = Figure(figsize=(9, 7), layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=plot)
        self.plot = SpectrumPlot(self.fig)
        toolbar = NavigationToolbar2Tk(self.canvas, plot, pack_toolbar=False)
        toolbar.update()
        toolbar.pack(side="top", fill="x")
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True)

        # what is shown
        self.channel_label = ttk.Label(side, text="", font=("TkDefaultFont", 10, "bold"))
        self.channel_label.pack(anchor="w")
        self.count_label = ttk.Label(side, text="", wraplength=280, justify="left")
        self.count_label.pack(anchor="w", pady=(0, 6))

        # pulse finding: the viewer's modules, so the parameters are those of the Analysis tab
        f = ttk.LabelFrame(side, text="pulse finding", padding=4)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="finder").grid(row=0, column=0, sticky="w")
        self.finder_var = tk.StringVar(value=app.registry.finder_name or "")
        self.finder_box = ttk.Combobox(f, textvariable=self.finder_var, state="readonly",
                                       width=16, values=app.registry.names("finder"))
        self.finder_box.grid(row=0, column=1, sticky="ew", padx=4)
        self.finder_box.bind("<<ComboboxSelected>>",
                             lambda e: app.set_finder(self.finder_var.get()))
        ttk.Button(f, text="finder parameters...",
                   command=lambda: self.edit_module(app.registry.finder_name)
                   ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Button(f, text="population (quality) limits...",
                   command=lambda: self.edit_module(QUALITY)
                   ).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        ttk.Label(f, text="Changing them recomputes the spectra from the kept waveforms.",
                  wraplength=260, foreground="gray").grid(row=3, column=0, columnspan=2,
                                                          sticky="w", pady=(2, 0))
        f.columnconfigure(1, weight=1)

        # axes
        f = ttk.LabelFrame(side, text="axes", padding=4)
        f.pack(fill="x", pady=3)
        self.bins_var = tk.StringVar(value=str(opt.bins))
        self.marker_var = tk.StringVar(value=f"{opt.marker_size:g}")
        self.range_vars = {}
        row = 0
        ttk.Label(f, text="bins").grid(row=row, column=0, sticky="w")
        e = ttk.Spinbox(f, from_=10, to=5000, increment=10, textvariable=self.bins_var, width=8,
                        command=self.apply)
        e.grid(row=row, column=1, sticky="w")
        e.bind("<Return>", self.apply)
        e.bind("<FocusOut>", self.apply)
        for name, label in (("height_range", "height [ADC]"), ("charge_range", "charge [ADC·ns]")):
            row += 1
            ttk.Label(f, text=label).grid(row=row, column=0, sticky="w")
            r = getattr(opt, name) or (None, None)
            pair = []
            for col, v in enumerate(r):
                var = tk.StringVar(value="" if v is None else f"{v:g}")
                e = ttk.Entry(f, textvariable=var, width=9)
                e.grid(row=row, column=1 + col, sticky="w", padx=(0, 2))
                e.bind("<Return>", self.apply)
                e.bind("<FocusOut>", self.apply)
                pair.append(var)
            self.range_vars[name] = pair
        row += 1
        ttk.Label(f, text="(min, max; empty: automatic)", foreground="gray").grid(
            row=row, column=0, columnspan=3, sticky="w")
        row += 1
        self.log_counts = tk.BooleanVar(value=opt.log_counts)
        self.log_2d = tk.BooleanVar(value=opt.log_2d)
        ttk.Checkbutton(f, text="log counts", variable=self.log_counts,
                        command=self.apply).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1
        ttk.Checkbutton(f, text="log axes (height vs charge)", variable=self.log_2d,
                        command=self.apply).grid(row=row, column=0, columnspan=3, sticky="w")
        row += 1
        ttk.Label(f, text="point size").grid(row=row, column=0, sticky="w")
        e = ttk.Spinbox(f, from_=0.5, to=10, increment=0.5, textvariable=self.marker_var,
                        width=8, command=self.apply)
        e.grid(row=row, column=1, sticky="w")
        e.bind("<Return>", self.apply)

        # populations: shown or not, colour, number of entries
        f = ttk.LabelFrame(side, text="populations", padding=4)
        f.pack(fill="x", pady=3)
        self.show_vars, self.color_buttons, self.count_labels = {}, {}, {}
        for i, name in enumerate(CLASSES):
            var = tk.BooleanVar(value=opt.show.get(name, True))
            ttk.Checkbutton(f, text=name, variable=var, command=self.apply).grid(
                row=i, column=0, sticky="w")
            b = tk.Button(f, width=3, relief="raised", bg=opt.colors[name],
                          activebackground=opt.colors[name],
                          command=lambda n=name: self.choose_color(n))
            b.grid(row=i, column=1, padx=4, pady=1)
            lab = ttk.Label(f, text="", width=8, anchor="e")
            lab.grid(row=i, column=2, sticky="e")
            self.show_vars[name] = var
            self.color_buttons[name] = b
            self.count_labels[name] = lab
        ttk.Button(f, text="default colours", command=self.reset_colors).grid(
            row=len(CLASSES), column=0, columnspan=3, sticky="ew", pady=(4, 0))

        # filling
        f = ttk.LabelFrame(side, text="data", padding=4)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="keep waveforms").grid(row=0, column=0, sticky="w")
        self.keep_var = tk.StringVar(value=str(app.spectra.keep))
        e = ttk.Entry(f, textvariable=self.keep_var, width=9)
        e.grid(row=0, column=1, sticky="w")
        e.bind("<Return>", self.apply_keep)
        e.bind("<FocusOut>", self.apply_keep)
        ttk.Button(f, text="fill from file", command=app.fill_spectra).grid(
            row=1, column=0, sticky="ew", pady=(4, 0))
        ttk.Button(f, text="stop", command=app.stop_spectra_job).grid(
            row=1, column=1, sticky="ew", pady=(4, 0))
        ttk.Button(f, text="recompute", command=app.recompute_spectra).grid(
            row=2, column=0, sticky="ew", pady=(2, 0))
        ttk.Button(f, text="clear", command=app.clear_spectra).grid(
            row=2, column=1, sticky="ew", pady=(2, 0))
        ttk.Button(f, text="save image...", command=self.ask_save).grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        self.job_label = ttk.Label(f, text="", foreground="gray", wraplength=260)
        self.job_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(side, text="Live events are added as they arrive.", foreground="gray",
                  wraplength=280).pack(anchor="w", pady=(6, 0))

        self.redraw()

    # ---- options ------------------------------------------------------------------------

    def apply(self, _e=None):
        """Reads the controls into App.spectra_opts and redraws."""
        opt = self.app.spectra_opts
        try:
            opt.bins = max(1, int(float(self.bins_var.get())))
        except ValueError:
            self.bins_var.set(str(opt.bins))
        try:
            opt.marker_size = max(0.1, float(self.marker_var.get()))
        except ValueError:
            self.marker_var.set(f"{opt.marker_size:g}")
        for name, pair in self.range_vars.items():
            values = []
            for var in pair:
                text = var.get().strip()
                try:
                    values.append(float(text) if text else None)
                except ValueError:
                    values.append(None)
                    var.set("")
            setattr(opt, name, None if values == [None, None] else tuple(values))
        opt.log_counts = self.log_counts.get()
        opt.log_2d = self.log_2d.get()
        for name, var in self.show_vars.items():
            opt.show[name] = var.get()
        self.redraw()

    def apply_keep(self, _e=None):
        """Changes the number of waveforms kept for recomputing."""
        try:
            self.app.spectra.set_keep(int(float(self.keep_var.get())))
        except ValueError:
            pass
        self.keep_var.set(str(self.app.spectra.keep))

    def choose_color(self, name):
        """Opens a colour chooser for population `name`."""
        opt = self.app.spectra_opts
        rgb, hexcolor = colorchooser.askcolor(color=opt.colors[name], parent=self.top,
                                              title=f"colour of {name}")
        if hexcolor:
            self.set_color(name, hexcolor)
            self.redraw()

    def set_color(self, name, color):
        """Sets the colour of a population and its button."""
        self.app.spectra_opts.colors[name] = color
        self.color_buttons[name].configure(bg=color, activebackground=color)

    def reset_colors(self):
        """Back to the default colours."""
        for name, color in DEFAULT_COLORS.items():
            self.set_color(name, color)
        self.redraw()

    def edit_module(self, name):
        """Shows the parameters of module `name` in the Analysis tab of the main window."""
        app = self.app
        if name in app.registry.classes:
            app.notebook.select(app.modules)
            app.modules.show(name)
            app.root.lift()

    def sync_finder(self):
        """Updates the finder list and choice (the registry changed)."""
        self.finder_box["values"] = self.app.registry.names("finder")
        self.finder_var.set(self.app.registry.finder_name or "")

    # ---- drawing ------------------------------------------------------------------------

    def key(self):
        """Channel to show: the one shown in the main window, else the first with entries."""
        app = self.app
        if app.keys and app.sel < len(app.keys) and app.keys[app.sel] in app.spectra.keys():
            return app.keys[app.sel]
        keys = app.spectra.keys()
        if app.keys and app.sel < len(app.keys):
            return app.keys[app.sel] if not keys else keys[0]
        return keys[0] if keys else None

    def schedule(self, ms=SPECTRA_REDRAW_MS):
        """Redraws in `ms` ms, unless a redraw is already pending (called for every new
        event, so that the window redraws at most every `ms` ms)."""
        if self.after_redraw is None:
            self.after_redraw = self.top.after(ms, self.redraw)

    def redraw(self):
        """Draws the spectra of the current channel now."""
        if self.after_redraw is not None:
            self.top.after_cancel(self.after_redraw)
            self.after_redraw = None
        app, data = self.app, self.app.spectra
        key = self.key()
        if key is None:
            title = ""
            self.channel_label.configure(text="no channel yet")
        else:
            w = app.event.get(*key) if app.event is not None else None
            label = f"  ({w.label})" if w is not None and w.label else ""
            title = f"board {key[0]} ch {key[1]}{label}:  "
            self.channel_label.configure(text=f"board {key[0]} ch {key[1]}{label}")
        self.plot.draw(data, key, app.spectra_opts, title)
        self.canvas.draw_idle()

        counts = data.counts(key) if key is not None else {c: 0 for c in CLASSES}
        for name, lab in self.count_labels.items():
            lab.configure(text=str(counts[name]))
        text = (f"{data.events} events, {len(data)} waveforms, {len(data.waveforms)} kept"
                f"  —  finder: {app.registry.finder_name}")
        if data.errors:
            text += f"\n{data.errors} waveforms failed: {data.last_error}"
        self.count_label.configure(text=text)

    def set_job_text(self, text):
        self.job_label.configure(text=text)

    def ask_save(self):
        """Saves the spectra figure as an image."""
        path = filedialog.asksaveasfilename(
            parent=self.top, title="Save spectra", defaultextension=".png",
            filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg"), ("all", "*")])
        if path:
            self.fig.savefig(path, dpi=120)
            self.app.status(f"saved {path}")

    def close(self):
        """Closes the window (the data is kept and still filled)."""
        try:
            self.app.settings["spectra_geometry"] = self.top.geometry()
        except tk.TclError:
            pass
        if self.after_redraw is not None:
            self.top.after_cancel(self.after_redraw)
        self.top.destroy()
        self.app.spectra_window = None


# ---------------------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------------------

class App:
    """The viewer's main window.

    State: self.source (FileSource / LiveSource or None), self.k (index of the event shown
    in the source), self.event (that Event), self.keys ((board, channel) of its waveforms)
    and self.sel (index in self.keys of the channel shown).
    """

    def __init__(self, root, registry, display=None, settings=None, rate_window=5.0):
        self.root = root
        self.registry = registry
        self.settings = settings if settings is not None else settings_file.load()
        self.rate_window = rate_window
        self.source = None
        self.k = 0
        self.event = None
        self.keys = []
        self.sel = 0
        self.after_live = None      # id of the pending poll_live() call

        # spectra: filled from live events, or from a file on request (see SpectraWindow)
        self.spectra = SpectrumData(keep=self.settings.get("spectra_keep", 20000))
        self.spectra_opts = SpectrumOptions.from_dict(self.settings.get("spectra"))
        self.spectra_window = None
        self.spectra_job = None         # (generator, description) of a running fill/recompute
        self.after_spectra_job = None   # id of its next step
        self.after_recompute = None     # id of a pending recompute after a module change

        # display options as Tk variables, shared by the View menu and the check boxes
        d = display or Display()
        self.vars = {
            name: tk.BooleanVar(value=getattr(d, name))
            for name in ("subtract", "integral", "us", "log", "legend")
        }
        self.follow = tk.BooleanVar(value=False)

        root.title("saberdaq event viewer")
        root.geometry(self.settings.get("geometry", "1500x860"))
        root.minsize(900, 500)
        root.protocol("WM_DELETE_WINDOW", self.quit)

        self.build_menu()
        self.statusbar = ttk.Label(root, text="", anchor="w", relief="sunken", padding=(6, 1))
        self.statusbar.pack(side="bottom", fill="x")

        # three panes: data browser | plot | notebook
        self.panes = ttk.PanedWindow(root, orient="horizontal")
        self.panes.pack(fill="both", expand=True)

        self.browser = DataBrowser(self.panes, self)
        self.panes.add(self.browser, weight=0)

        center = ttk.Frame(self.panes)
        self.panes.add(center, weight=1)
        self.build_plot(center)

        right = ttk.Notebook(self.panes, width=380)
        self.panes.add(right, weight=0)
        self.notebook = right

        # "Info" tab: text of the renderer's info panel
        info = ttk.Frame(right)
        right.add(info, text="Info")
        self.info = tk.Text(info, font=("TkFixedFont", 9), wrap="none", relief="flat",
                            padx=6, pady=4)
        isb = ttk.Scrollbar(info, orient="vertical", command=self.info.yview)
        self.info.configure(yscrollcommand=isb.set, state="disabled")
        isb.pack(side="right", fill="y")
        self.info.pack(fill="both", expand=True)

        # "Analysis" tab
        self.modules = ModulePanel(right, self)
        right.add(self.modules, text="Analysis")

        # "File" tab: attributes of the file (or the live connection)
        meta = ttk.Frame(right)
        right.add(meta, text="File")
        self.meta = ttk.Treeview(meta, columns=("value",), show="tree headings")
        self.meta.heading("#0", text="attribute", anchor="w")
        self.meta.heading("value", text="value", anchor="w")
        self.meta.column("#0", width=170)
        self.meta.column("value", width=200)
        msb = ttk.Scrollbar(meta, orient="vertical", command=self.meta.yview)
        self.meta.configure(yscrollcommand=msb.set)
        msb.pack(side="right", fill="y")
        self.meta.pack(fill="both", expand=True)

        # restore the folders of the last session
        for folder in self.settings.get("folders", []):
            if os.path.isdir(folder):
                self.browser.add_folder(folder, select=False)

        self.bind_keys()
        self.renderer.clear("open a file or folder (File menu, or + Folder / + File on the left)")
        self.canvas.draw_idle()
        if registry.errors:
            self.root.after(300, self.show_module_errors)

    # ---- construction -------------------------------------------------------------------

    def build_menu(self):
        """Creates the menu bar: File, View, Analysis and Help."""
        root = self.root
        mb = tk.Menu(root)
        root.configure(menu=mb)

        # File
        m = tk.Menu(mb, tearoff=False)
        mb.add_cascade(label="File", menu=m, underline=0)
        m.add_command(label="Open File...", accelerator="Ctrl+O", command=self.ask_file)
        m.add_command(label="Open Folder...", accelerator="Ctrl+D", command=self.ask_folder)
        m.add_command(label="Connect to Live DAQ...", accelerator="Ctrl+L",
                      command=self.ask_live)
        m.add_separator()
        self.recent_files_menu = tk.Menu(m, tearoff=False)
        self.recent_dirs_menu = tk.Menu(m, tearoff=False)
        m.add_cascade(label="Recent Files", menu=self.recent_files_menu)
        m.add_cascade(label="Recent Folders", menu=self.recent_dirs_menu)
        m.add_separator()
        m.add_command(label="Close File", accelerator="Ctrl+W", command=self.close_source)
        m.add_command(label="Close Selected Folder", command=self.browser_close_selected)
        m.add_command(label="Close All Folders", command=self.close_all_folders)
        m.add_separator()
        m.add_command(label="Save Plot As...", accelerator="Ctrl+S", command=self.ask_save)
        m.add_command(label="Export Waveform (CSV)...", command=self.export_csv)
        m.add_separator()
        m.add_command(label="Quit", accelerator="Ctrl+Q", command=self.quit)
        self.update_recent_menus()

        # View: display options, navigation, data browser
        v = tk.Menu(mb, tearoff=False)
        mb.add_cascade(label="View", menu=v, underline=0)
        for name, label, key in (("subtract", "Subtract Baseline", "b"),
                                 ("integral", "Running Integral", "i"),
                                 ("us", "Time in µs", "t"),
                                 ("log", "Log Pulse Height", "l"),
                                 ("legend", "Legend", "")):
            v.add_checkbutton(label=label, accelerator=key, variable=self.vars[name],
                              command=self.redraw)
        v.add_checkbutton(label="Follow Live Events", accelerator="f", variable=self.follow,
                          command=self.on_follow)
        v.add_separator()
        v.add_command(label="Next Event", accelerator="→", command=lambda: self.step(+1))
        v.add_command(label="Previous Event", accelerator="←", command=lambda: self.step(-1))
        v.add_command(label="Next Channel", accelerator="↓",
                      command=lambda: self.select(self.sel + 1))
        v.add_command(label="Previous Channel", accelerator="↑",
                      command=lambda: self.select(self.sel - 1))
        v.add_command(label="Go to Event...", accelerator="Ctrl+G", command=self.ask_goto)
        v.add_separator()
        v.add_command(label="Spectra Window", accelerator="Ctrl+P", command=self.open_spectra)
        v.add_separator()
        self.show_browser = tk.BooleanVar(value=True)
        v.add_checkbutton(label="Data Browser", variable=self.show_browser,
                          command=self.toggle_browser)

        # Analysis: modules
        a = tk.Menu(mb, tearoff=False)
        mb.add_cascade(label="Analysis", menu=a, underline=0)
        self.finder_menu = tk.Menu(a, tearoff=False)
        self.overlay_menu = tk.Menu(a, tearoff=False)
        a.add_cascade(label="Pulse Finder", menu=self.finder_menu)
        a.add_cascade(label="Overlays", menu=self.overlay_menu)
        a.add_command(label="Module Settings", command=lambda: self.notebook.select(self.modules))
        a.add_separator()
        a.add_command(label="Load Module File...", command=self.ask_module)
        a.add_command(label="Add Module Folder...", command=self.ask_module_dir)
        a.add_command(label="Reload Modules", accelerator="Ctrl+R", command=self.reload_modules)
        a.add_command(label="Show Loading Errors", command=self.show_module_errors)
        self.finder_var = tk.StringVar()
        self.overlay_vars = {}
        self.update_module_menus()

        # Help
        h = tk.Menu(mb, tearoff=False)
        mb.add_cascade(label="Help", menu=h, underline=0)
        h.add_command(label="Keyboard Shortcuts",
                      command=lambda: self.text_window("Keyboard shortcuts", KEYS_HELP))
        h.add_command(label="Writing Analysis Modules", command=self.show_module_help)

    def build_plot(self, parent):
        """Creates the plot pane: toolbar, figure, display check boxes and navigation bar."""
        self.fig = Figure(figsize=(9, 6), layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=parent)
        self.renderer = Renderer(self.fig, self.registry, self.display())

        # navigation bar (bottom): first / prev / event number / next / last, channel
        nav = ttk.Frame(parent)
        nav.pack(side="bottom", fill="x", padx=4, pady=4)
        ttk.Button(nav, text="|◀", width=3, command=lambda: self.load(0)).pack(side="left")
        ttk.Button(nav, text="◀ prev", command=lambda: self.step(-1)).pack(side="left")
        self.event_label = ttk.Label(nav, text=" event ")
        self.event_label.pack(side="left")
        self.event_var = tk.StringVar(value="0")
        entry = ttk.Entry(nav, textvariable=self.event_var, width=8, justify="right")
        entry.pack(side="left")
        entry.bind("<Return>", lambda e: self.goto(self.event_var.get()))
        self.count_label = ttk.Label(nav, text="", width=10)
        self.count_label.pack(side="left")
        ttk.Button(nav, text="next ▶", command=lambda: self.step(+1)).pack(side="left")
        ttk.Button(nav, text="▶|", width=3, command=self.last).pack(side="left")

        ttk.Label(nav, text="   channel ").pack(side="left")
        self.channel_var = tk.StringVar()
        self.channel_box = ttk.Combobox(nav, textvariable=self.channel_var, state="readonly",
                                        width=24)
        self.channel_box.pack(side="left")
        self.channel_box.bind("<<ComboboxSelected>>",
                              lambda e: self.select(self.channel_box.current()))

        # packed by set_source() for live sources only
        self.follow_check = ttk.Checkbutton(nav, text="follow live", variable=self.follow,
                                            command=self.on_follow)

        # display options (above the navigation bar)
        opts = ttk.Frame(parent)
        opts.pack(side="bottom", fill="x", padx=4)
        for name, label in (("subtract", "subtract baseline (b)"),
                            ("integral", "running integral (i)"),
                            ("us", "time in µs (t)"),
                            ("log", "log pulse height (l)")):
            ttk.Checkbutton(opts, text=label, variable=self.vars[name],
                            command=self.redraw).pack(side="left", padx=(0, 10))

        # matplotlib toolbar and the figure itself
        toolbar = NavigationToolbar2Tk(self.canvas, parent, pack_toolbar=False)
        toolbar.update()
        toolbar.pack(side="top", fill="x")
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True)

    def bind_keys(self):
        """Ctrl shortcuts for the whole application; other keys go to on_key()."""
        r = self.root
        for seq, fn in (("<Control-o>", self.ask_file), ("<Control-d>", self.ask_folder),
                        ("<Control-l>", self.ask_live), ("<Control-w>", self.close_source),
                        ("<Control-s>", self.ask_save), ("<Control-q>", self.quit),
                        ("<Control-r>", self.reload_modules), ("<Control-g>", self.ask_goto),
                        ("<Control-p>", self.open_spectra)):
            # call fn, then return "break" so that Tk does not handle the key further
            r.bind_all(seq, lambda e, fn=fn: (fn(), "break")[1])
        r.bind("<Key>", self.on_key)

    # ---- helpers ------------------------------------------------------------------------

    def display(self):
        """The current display options as a render.Display."""
        return Display(**{k: v.get() for k, v in self.vars.items()})

    def status(self, text):
        """Shows text in the status bar."""
        self.statusbar.configure(text=text)

    def copy_text(self, text):
        """Puts text on the clipboard."""
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status(f"copied {text}")

    def text_window(self, title, text):
        """Opens a window showing a read-only text."""
        w = tk.Toplevel(self.root)
        w.title(title)
        t = tk.Text(w, font=("TkFixedFont", 9), wrap="word", width=100,
                    height=min(40, text.count("\n") + 2), padx=8, pady=6)
        t.insert("1.0", text)
        t.configure(state="disabled")
        t.pack(fill="both", expand=True)
        ttk.Button(w, text="Close", command=w.destroy).pack(pady=4)
        w.bind("<Escape>", lambda e: w.destroy())

    def remember(self, key, path):
        """Puts path first in the recent list settings[key] (at most RECENT_MAX entries)."""
        lst = [p for p in self.settings.get(key, []) if p != path]
        self.settings[key] = [path] + lst[:RECENT_MAX - 1]
        self.update_recent_menus()

    def update_recent_menus(self):
        """Fills the Recent Files and Recent Folders menus from the settings."""
        for menu, key, fn in ((self.recent_files_menu, "recent_files", self.open_file),
                              (self.recent_dirs_menu, "recent_folders", self.open_folder)):
            menu.delete(0, "end")
            items = self.settings.get(key, [])
            for p in items:
                menu.add_command(label=p, command=lambda p=p, fn=fn: fn(p))
            if items:
                menu.add_separator()
                menu.add_command(label="Clear",
                                 command=lambda key=key: (self.settings.pop(key, None),
                                                          self.update_recent_menus()))
            else:
                menu.add_command(label="(none)", state="disabled")

    def update_module_menus(self):
        """Fills the Pulse Finder and Overlays menus from the registry."""
        reg = self.registry
        self.finder_menu.delete(0, "end")
        self.overlay_menu.delete(0, "end")

        self.finder_var.set(reg.finder_name or "")
        for n in reg.names("finder"):
            self.finder_menu.add_radiobutton(label=n, value=n, variable=self.finder_var,
                                             command=lambda n=n: self.set_finder(n))

        self.overlay_vars = {}
        for n in reg.names("overlay"):
            v = tk.BooleanVar(value=n in reg.enabled)
            self.overlay_vars[n] = v
            self.overlay_menu.add_checkbutton(
                label=n, variable=v, command=lambda n=n, v=v: self.set_overlay(n, v.get()))

    # ---- opening and closing ------------------------------------------------------------

    def ask_file(self):
        """File dialog to open an HDF5 file."""
        # start in the folder of the file shown, else in the most recent folder
        start = os.path.dirname(self.source.path) \
            if self.source is not None and self.source.path else \
            (self.settings.get("recent_folders") or [os.getcwd()])[0]
        path = filedialog.askopenfilename(
            parent=self.root, title="Open saberdaq HDF5 file", initialdir=start,
            filetypes=[("HDF5 files", "*.hdf5 *.h5 *.hdf"), ("all files", "*")])
        if path:
            self.open_file(path)

    def ask_folder(self):
        """Folder dialog to add a folder to the data browser."""
        start = (self.settings.get("recent_folders") or [os.getcwd()])[0]
        path = filedialog.askdirectory(parent=self.root, title="Open data folder",
                                       initialdir=start, mustexist=True)
        if path:
            self.open_folder(path)

    def ask_live(self):
        """Asks for the address of a SaberGraphics stream and connects to it."""
        text = simpledialog.askstring("Connect to live DAQ",
                                      "SaberGraphics address (host:port):",
                                      initialvalue=self.settings.get("live", "localhost:6510"),
                                      parent=self.root)
        if text:
            self.open_live(text)

    def open_folder(self, path):
        """Adds a folder to the data browser and to the recent folders."""
        if not os.path.isdir(path):
            messagebox.showerror("Open folder", f"{path}\nis not a folder", parent=self.root)
            return
        self.browser.add_folder(path)
        self.remember("recent_folders", os.path.abspath(path))
        self.save()
        self.status(f"opened folder {path}")

    def open_file(self, path):
        """Opens an HDF5 file and shows its first event (nothing if it is already shown)."""
        path = os.path.abspath(path)
        if self.source is not None and self.source.path == path:
            return

        try:
            src = FileSource(path)
        except Exception as e:
            messagebox.showerror("Open file", f"Cannot open {path}:\n\n{type(e).__name__}: {e}",
                                 parent=self.root)
            self.status(f"cannot open {path}")
            return

        self.set_source(src)
        iid = self.browser.add_single(path)
        self.browser.tree.see(iid)
        self.remember("recent_files", path)
        self.save()
        self.load(0)
        self.status(f"opened {path}: {len(src)} events")

    def open_live(self, address):
        """Connects to a live stream ("host:port") and starts following its events."""
        try:
            host, port = parse_address(address)
        except ValueError:
            messagebox.showerror("Connect", f"not an address: {address}", parent=self.root)
            return

        src = LiveSource(host, port, rate_window=self.rate_window)
        self.settings["live"] = src.address
        self.set_source(src)
        self.browser.add_live(src.address)
        self.follow.set(True)
        self.status(f"connecting to {src.address} ...")
        self.load(0)
        self.poll_live()

    def set_source(self, src):
        """Closes the current source and makes src the one shown (does not load an event)."""
        self.close_source(clear=False)
        self.source = src
        self.event = None
        self.keys = []
        self.k = 0

        # live: the event number is a position in the recent events; "follow" is offered
        self.event_label.configure(text=" recent " if src.live else " event ")
        if src.live:
            self.follow_check.pack(side="left", padx=8)
        else:
            self.follow_check.pack_forget()
            self.follow.set(False)

        self.root.title(f"saberdaq event viewer — {src.name}")
        self.browser.mark_active()
        self.show_metadata()

        # the spectra belong to one source
        self.stop_spectra_job()
        self.spectra.clear()
        if self.spectra_window is not None:
            self.spectra_window.redraw()

    def close_source(self, clear=True):
        """Closes the file or live connection shown; with clear=True also empties the window."""
        if self.after_live is not None:
            self.root.after_cancel(self.after_live)
            self.after_live = None

        if self.source is not None:
            try:
                self.source.close()
            except Exception:
                pass
            self.source = None

        if clear:
            self.event = None
            self.keys = []
            self.renderer.clear("no file open")
            self.canvas.draw_idle()
            self.set_info("")
            self.channel_box["values"] = []
            self.channel_var.set("")
            self.count_label.configure(text="")
            self.root.title("saberdaq event viewer")
            self.browser.mark_active()
            self.show_metadata()
            self.status("closed")

    def close_item(self, iid):
        """Closes a top-level item of the data browser (folder, single file or live connection)
        and the file shown if it belongs to it."""
        kind, path = self.browser.nodes[iid]
        src = self.source
        if src is not None:
            if kind == "live" and src.live and src.address == path:
                self.close_source()
            elif kind == "single" and src.path == path:
                self.close_source()
            elif kind == "root" and src.path and os.path.commonpath([src.path, path]) == path:
                # the file shown is inside the folder
                self.close_source()

        self.browser.remove(iid)
        self.save()
        self.status(f"closed {path}")

    def browser_close_selected(self):
        """File > Close Selected Folder."""
        sel = self.browser.tree.selection()
        if not sel:
            self.status("select a folder in the data browser first")
            return
        self.browser.close_selected()

    def close_all_folders(self):
        """File > Close All Folders (single files and live connections stay)."""
        for iid in list(self.browser.roots):
            if self.browser.nodes[iid][0] == "root":
                self.close_item(iid)

    def show_metadata(self):
        """Fills the File tab with the source's metadata (first section expanded)."""
        self.meta.delete(*self.meta.get_children())
        if self.source is None:
            return

        try:
            sections = self.source.metadata()
        except Exception as e:
            sections = [("error", [("", str(e))])]

        for i, (title, items) in enumerate(sections):
            sid = self.meta.insert("", "end", text=title, open=i == 0)
            for k, v in items:
                self.meta.insert(sid, "end", text=str(k), values=(str(v),))

    # ---- navigation ---------------------------------------------------------------------

    def load(self, k):
        """Reads event k of the source (clipped to the valid range) and draws it."""
        src = self.source
        if src is None:
            return
        if src.live:
            dropped = src.dropped
            self.refresh_live()
            k -= src.dropped - dropped      # k counted in the history before the refresh

        n = len(src)
        if n == 0:
            self.renderer.clear("waiting for events ..." if src.live else "no events in this file")
            self.set_info(src.describe())
            self.update_count()
            self.canvas.draw_idle()
            return

        self.k = max(0, min(k, n - 1))
        try:
            self.event = src.get(self.k)
        except Exception as e:
            self.status(f"cannot read event {self.k}: {type(e).__name__}: {e}")
            return

        # new set of channels: rebuild the channel list, keeping the channel shown if possible
        keys = self.event.keys()
        if keys != self.keys:
            current = self.keys[self.sel] if self.keys and self.sel < len(self.keys) else None
            self.keys = keys
            self.sel = keys.index(current) if current in keys else 0
            labels = []
            for b, c in keys:
                w = self.event.get(b, c)
                labels.append(f"board {b} ch {c}" + (f"  {w.label}" if w.label else ""))
            self.channel_box["values"] = labels

        self.redraw()

    def step(self, d):
        """Moves d events forward (d > 0) or back.

        Live, at the newest event: waits up to 1 s for a new one first (this blocks the
        window meanwhile).
        """
        src = self.source
        if src is None:
            return
        if src.live and d > 0 and self.k >= len(src) - 1:
            src.client.wait_for_event(src.client.received, timeout=1.0)
        self.load(self.k + d)

    def last(self):
        """Shows the last (newest) event."""
        if self.source is not None:
            if self.source.live:
                self.refresh_live()
            self.load(len(self.source) - 1)

    def goto(self, text):
        """Shows the event whose number was typed in the navigation bar."""
        try:
            self.load(int(text))
        except ValueError:
            self.status(f"not an event number: {text}")

    def ask_goto(self):
        """Asks for an event number and shows that event."""
        if self.source is None:
            return
        k = simpledialog.askinteger("Go to event", f"event (0-{max(0, len(self.source) - 1)}):",
                                    parent=self.root, initialvalue=self.k)
        if k is not None:
            self.load(k)

    def select(self, i):
        """Shows channel number i of the event (wrapping around at both ends)."""
        if not self.keys:
            return
        self.sel = i % len(self.keys)
        self.redraw()
        if self.spectra_window is not None:
            self.spectra_window.redraw()

    def select_channel(self, board, channel):
        """Shows the given channel, if the event has it."""
        if (board, channel) in self.keys:
            self.select(self.keys.index((board, channel)))

    def refresh_live(self):
        """Takes in the new events of the live source. The history keeps only the last events,
        so the ones that fell off its front shift the event shown (self.k) back. Returns the
        number of new events."""
        src = self.source
        dropped = src.dropped
        n = src.refresh()
        if src.dropped != dropped:
            self.k = max(0, self.k - (src.dropped - dropped))
            self.event_var.set(str(self.k))

        # every new event goes into the spectra (unless they are being recomputed)
        if n and self.spectra_job is None:
            for ev in src.last_batch:
                self.spectra.add_event(self.registry, ev)
            if self.spectra_window is not None:
                self.spectra_window.schedule()
        return n

    def on_follow(self):
        """The "follow live" switch was toggled: switching it on jumps to the newest event."""
        if self.follow.get():
            self.last()

    def poll_live(self):
        """Every LIVE_POLL_MS while live: takes in new events, shows the newest if following,
        and updates the counters and the trigger rate."""
        self.after_live = None
        src = self.source
        if src is None or not src.live:
            return

        if self.follow.get():
            if self.refresh_live() or self.event is None:
                self.load(len(src) - 1)
        else:
            self.refresh_live()

        self.update_count()
        if self.event is not None and self.keys:
            # redo the info text only, to keep the trigger rate up to date
            self.set_info(self.renderer.info_text(src, self.k))
        else:
            self.set_info(src.describe())

        self.after_live = self.root.after(LIVE_POLL_MS, self.poll_live)

    def on_key(self, e):
        """Single-key shortcuts (see KEYS_HELP); returns "break" when the key was used."""
        # keys typed into entry fields, and arrows in the data browser, are theirs
        w = e.widget
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return
        if isinstance(w, ttk.Treeview) and e.keysym in ("Up", "Down", "Left", "Right",
                                                        "Home", "End", "Return"):
            return
        if e.state & 0x4:      # Control: handled by the bindings above
            return

        k = e.keysym
        if k in ("Right", "n"):
            self.step(+1)
        elif k in ("Left", "p"):
            self.step(-1)
        elif k == "Down":
            self.select(self.sel + 1)
        elif k == "Up":
            self.select(self.sel - 1)
        elif k == "Home":
            self.load(0)
        elif k == "End":
            self.last()
        elif k == "g":
            self.ask_goto()
        elif k in ("b", "i", "t", "l"):
            # toggle a display option
            name = {"b": "subtract", "i": "integral", "t": "us", "l": "log"}[k]
            self.vars[name].set(not self.vars[name].get())
            self.redraw()
        elif k == "f" and self.source is not None and self.source.live:
            self.follow.set(not self.follow.get())
            self.on_follow()
        elif k == "s":
            self.quick_save()
        else:
            return
        return "break"

    def toggle_browser(self):
        """View > Data Browser: shows or hides the left pane."""
        if self.show_browser.get():
            self.panes.insert(0, self.browser, weight=0)
        else:
            self.panes.forget(self.browser)

    # ---- drawing ------------------------------------------------------------------------

    def redraw(self):
        """Draws the selected channel of the current event with the current display options."""
        self.renderer.display = self.display()
        if self.source is None or self.event is None or not self.keys:
            return

        self.sel = min(self.sel, len(self.keys) - 1)
        info = self.renderer.render(self.source, self.k, self.event, self.keys[self.sel])
        self.canvas.draw_idle()
        self.set_info(info)

        # navigation bar
        self.event_var.set(str(self.k))
        if self.channel_box.current() != self.sel:
            self.channel_box.current(self.sel)
        self.update_count()

        if self.renderer.errors:
            self.status("module error: "
                        + "; ".join(f"{n}: {e}" for n, e in self.renderer.errors.items()))

    def set_info(self, text):
        """Replaces the text of the Info tab, keeping its scroll position."""
        top = self.info.yview()[0]
        self.info.configure(state="normal")
        self.info.delete("1.0", "end")
        self.info.insert("1.0", text)
        self.info.configure(state="disabled")
        self.info.yview_moveto(top)

    def update_count(self):
        """Updates the " of N" label next to the event number (N = last valid index)."""
        n = len(self.source) if self.source is not None else 0
        self.count_label.configure(text=f" of {n - 1}" if n else "")

    # ---- modules ------------------------------------------------------------------------

    def module_changed(self):
        """A module setting changed: update the menus and the panel, and redraw. The spectra
        are recomputed shortly after (once, if several settings change in a row)."""
        self.update_module_menus()
        self.modules.sync_vars()
        self.redraw()
        if self.spectra_window is not None:
            self.spectra_window.sync_finder()
        if len(self.spectra.waveforms):
            if self.after_recompute is not None:
                self.root.after_cancel(self.after_recompute)
            self.after_recompute = self.root.after(400, self.recompute_spectra)

    # ---- spectra ------------------------------------------------------------------------

    def open_spectra(self):
        """View > Spectra Window: opens it, or brings it to the front."""
        if self.spectra_window is None:
            self.spectra_window = SpectraWindow(self)
        else:
            self.spectra_window.top.lift()
            self.spectra_window.redraw()

    def fill_spectra(self):
        """Fills the spectra from all events of the file shown (replacing what they held)."""
        src = self.source
        if src is None:
            self.status("open a file first")
            return
        if src.live:
            self.status("live events are added to the spectra as they arrive")
            return
        self.stop_spectra_job()
        self.spectra.clear()
        n = len(src)

        def fill():
            for k in range(n):
                try:
                    self.spectra.add_event(self.registry, src.get(k))
                except Exception as e:      # an unreadable event: skip it
                    self.spectra.errors += 1
                    self.spectra.last_error = f"event {k}: {type(e).__name__}: {e}"
                if (k + 1) % FILL_CHUNK == 0:
                    yield k + 1, n
            yield n, n

        self.run_spectra_job(fill(), "filling")

    def recompute_spectra(self):
        """Recomputes the spectra from the kept waveforms with the current module settings."""
        self.after_recompute = None
        if self.spectra_job is not None and self.spectra_job[1] == "filling":
            # a file is being filled: start it again with the new settings
            self.fill_spectra()
            return
        self.stop_spectra_job()
        self.run_spectra_job(self.spectra.recompute(self.registry, chunk=FILL_CHUNK),
                             "recomputing")

    def clear_spectra(self):
        """Empties the spectra."""
        self.stop_spectra_job()
        self.spectra.clear()
        if self.spectra_window is not None:
            self.spectra_window.redraw()

    def run_spectra_job(self, gen, what):
        """Runs generator `gen` (yielding (done, total)) in steps between GUI events."""
        self.spectra_job = (gen, what)
        self.step_spectra_job()

    def step_spectra_job(self):
        """One step of the running spectra job, then schedules the next."""
        self.after_spectra_job = None
        if self.spectra_job is None:
            return
        gen, what = self.spectra_job
        win = self.spectra_window
        done = total = None
        end = time.monotonic() + SPECTRA_STEP_S
        try:
            while True:
                done, total = next(gen)
                if done >= total or time.monotonic() > end:
                    break
        except StopIteration:
            done = total = None
        if done is None or done >= total:
            self.spectra_job = None
            self.status(f"spectra: {what} done")
            if win is not None:
                win.set_job_text("")
                win.redraw()
            return
        text = f"{what} {done} / {total}"
        self.status("spectra: " + text)
        if win is not None:
            win.set_job_text(text)
            win.schedule(SPECTRA_JOB_REDRAW_MS)
        self.after_spectra_job = self.root.after(1, self.step_spectra_job)

    def stop_spectra_job(self):
        """Stops filling or recomputing (what is done so far stays)."""
        if self.after_spectra_job is not None:
            self.root.after_cancel(self.after_spectra_job)
            self.after_spectra_job = None
        if self.spectra_job is not None:
            self.status(f"spectra: {self.spectra_job[1]} stopped")
            self.spectra_job = None
            if self.spectra_window is not None:
                self.spectra_window.set_job_text("stopped")
                self.spectra_window.redraw()

    def set_finder(self, name):
        """Analysis > Pulse Finder: makes `name` the active finder."""
        self.registry.set_finder(name)
        self.modules.show(name)
        self.module_changed()

    def set_overlay(self, name, on):
        """Analysis > Overlays: switches an overlay on or off."""
        self.registry.enable(name, on)
        self.module_changed()

    def ask_module(self):
        """File dialog to load a module file."""
        path = filedialog.askopenfilename(
            parent=self.root, title="Load analysis module",
            initialdir=plugin.USER_DIR if os.path.isdir(plugin.USER_DIR) else os.getcwd(),
            filetypes=[("Python", "*.py")])
        if path:
            self.load_modules(path)

    def ask_module_dir(self):
        """Folder dialog to load all module files of a folder."""
        path = filedialog.askdirectory(parent=self.root, title="Folder of analysis modules",
                                       mustexist=True)
        if path:
            self.load_modules(path)

    def load_modules(self, path):
        """Loads a module file or folder (remembered in the settings); shows new errors."""
        before = len(self.registry.errors)
        n = self.registry.load_path(path)
        self.refresh_modules()
        if len(self.registry.errors) > before:
            self.show_module_errors()
        self.status(f"loaded {n} module(s) from {path}")
        self.save()

    def reload_modules(self):
        """Re-imports all modules, to pick up edits of their files."""
        self.registry.reload()
        self.refresh_modules()
        self.status(f"modules reloaded ({len(self.registry.classes)} known)")
        if self.registry.errors:
            self.show_module_errors()

    def refresh_modules(self):
        """Rebuilds the module menus and panel after the set of modules changed, and redraws."""
        self.update_module_menus()
        self.modules.rebuild()
        self.redraw()

    def show_module_errors(self):
        """Shows the errors that occurred while loading modules."""
        text = "\n\n".join(self.registry.errors) or "No errors."
        self.text_window("Module loading errors", text)

    def show_module_help(self):
        """Shows how to write a module (the docstring of saberview.plugin)."""
        self.text_window("Writing analysis modules", plugin.__doc__.strip() +
                         f"\n\nYour module folder: {plugin.USER_DIR}\n"
                         "A commented template is python/examples/viewer_module_template.py.")

    # ---- saving -------------------------------------------------------------------------

    def quick_save(self):
        """Key s: saves saberdaq-event-<index>.png in the current directory."""
        if self.event is None:
            return
        name = f"saberdaq-event-{self.event.index}.png"
        self.save_png(name)

    def ask_save(self):
        """File > Save Plot As... (PNG, PDF or SVG)."""
        if self.event is None:
            self.status("nothing to save")
            return
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Save plot",
            initialfile=f"saberdaq-event-{self.event.index}.png",
            defaultextension=".png",
            filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")])
        if path:
            self.save_png(path)

    def save_png(self, path):
        """Saves the plot with the info panel next to it (render.save_report) to path."""
        try:
            save_report(path, self.source, self.k, self.event, self.keys[self.sel],
                        self.registry, self.display(), dpi=110)
        except Exception as e:
            messagebox.showerror("Save", f"{type(e).__name__}: {e}", parent=self.root)
            return
        self.status(f"saved {os.path.abspath(path)}")

    def export_csv(self):
        """File > Export Waveform (CSV): time, ADC counts and, if analyzed, signal and
        running integral of the channel shown."""
        if self.event is None:
            self.status("nothing to export")
            return
        b, c = self.keys[self.sel]
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Export waveform",
            initialfile=f"event{self.event.index}_b{b}_ch{c}.csv",
            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return

        import numpy as np
        w = self.event.get(b, c)
        cols = [w.times_ns(), w.samples]
        header = "time_ns,adc"

        # add the analysis if the renderer's context is for this very waveform
        ctx = self.renderer.ctx
        if ctx is not None and ctx.waveform is w:
            cols += [ctx.pulse.signal, ctx.pulse.cumulative]
            header += ",signal,running_integral"

        np.savetxt(path, np.column_stack(cols), delimiter=",", header=header, comments="",
                   fmt="%.6g")
        self.status(f"exported {path}")

    def save(self):
        """Writes the session (folders, modules, display options, window size) to the
        settings file."""
        self.settings["folders"] = self.browser.folders()
        self.settings["registry"] = self.registry.state()
        self.settings["display"] = {k: v.get() for k, v in self.vars.items()}
        self.settings["spectra"] = self.spectra_opts.to_dict()
        self.settings["spectra_keep"] = self.spectra.keep
        if self.spectra_window is not None:
            try:
                self.settings["spectra_geometry"] = self.spectra_window.top.geometry()
            except tk.TclError:
                pass
        try:
            self.settings["geometry"] = self.root.geometry()
        except tk.TclError:
            pass
        settings_file.save(self.settings)

    def quit(self):
        """Saves the settings, closes the source and the window."""
        self.save()
        self.close_source(clear=False)
        self.root.destroy()
