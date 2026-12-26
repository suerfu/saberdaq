"""Converts matplotlib axes into a Plotly figure (a JSON-able dict) for the web viewer.

The Renderer and the analysis modules draw with matplotlib (Renderer.render(), Overlay.draw()).
The web viewer runs the same code on an off-screen figure that is never rasterised, then
converts what was drawn into Plotly traces, shapes and annotations, so that the browser plots
it interactively. No module has to know about the browser.

Converted:
    ax.plot (Line2D)                    scatter trace (lines and / or markers)
    ax.axhline / ax.axvline             line shape across the plot
    ax.axhspan / ax.axvspan, patches    rectangle shape (the bounding box of the patch)
    ax.text, ax.annotate                annotation (data or axes coordinates)
    ax.scatter (PathCollection)         scatter trace of markers
    ax.fill_between (PolyCollection)    filled scatter trace
    a twin y axis (ax.twinx())          second y axis on the right
    title, axis labels, limits, log scale, grid, legend

Anything else (images, contours, other collections, ...) is not shown in the browser; its
type is listed in the figure's "skipped" entry so that the viewer can say so.

convert(ax, twin=None) -> {"data": [...], "layout": {...}, "skipped": [...]}
"""

import math

import numpy as np
from matplotlib import colors as mcolors
from matplotlib.collections import PathCollection, PolyCollection
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.text import Annotation

# matplotlib line style -> Plotly dash
DASH = {"-": "solid", "solid": "solid", "--": "dash", "dashed": "dash", ":": "dot",
        "dotted": "dot", "-.": "dashdot", "dashdot": "dashdot"}

# matplotlib marker -> Plotly marker symbol
MARKER = {"o": "circle", ".": "circle", ",": "square", "^": "triangle-up",
          "v": "triangle-down", "<": "triangle-left", ">": "triangle-right", "s": "square",
          "D": "diamond", "d": "diamond-tall", "x": "x-thin-open", "+": "cross-thin-open",
          "*": "star", "p": "pentagon", "h": "hexagon", "|": "line-ns-open",
          "_": "line-ew-open"}

PX_PER_PT = 4.0 / 3.0           # 1 point = 1/72 inch, 1 CSS pixel = 1/96 inch


# ---- small helpers ----------------------------------------------------------------------

def color(c, alpha=None):
    """A matplotlib colour (any form) as a CSS rgba() string; None for "none"."""
    if c is None or (isinstance(c, str) and c.lower() == "none"):
        return None
    r, g, b, a = mcolors.to_rgba(c, alpha)
    if a == 0:
        return None
    return f"rgba({round(r * 255)},{round(g * 255)},{round(b * 255)},{a:.3g})"


def numbers(values):
    """An array as a list of floats with NaN / inf as None (JSON null: a gap in the line)."""
    a = np.asarray(values, dtype=np.float64).reshape(-1)
    out = a.tolist()
    if not np.all(np.isfinite(a)):
        out = [x if math.isfinite(x) else None for x in out]
    return out


def number(x):
    """One float for JSON (None if not finite)."""
    x = float(x)
    return x if math.isfinite(x) else None


def visible_label(artist):
    """The artist's legend label, or None if it has none (labels starting with "_")."""
    label = artist.get_label()
    return None if not label or label.startswith("_") else str(label)


def kind_of_transform(ax, transform):
    """How the artist's coordinates are given: "data", "x" (x data, y axes fraction: axvline),
    "y" (y data, x axes fraction: axhline), "axes" (both fractions), or None (other)."""
    if transform is ax.transData:
        return "data"
    if transform is ax.get_xaxis_transform(which="grid"):
        return "x"
    if transform is ax.get_yaxis_transform(which="grid"):
        return "y"
    if transform is ax.transAxes:
        return "axes"
    # an equal transform built separately (e.g. by a module) is also accepted
    for name, t in (("data", ax.transData), ("x", ax.get_xaxis_transform(which="grid")),
                    ("y", ax.get_yaxis_transform(which="grid")), ("axes", ax.transAxes)):
        if transform == t:
            return name
    return None


def refs(kind, xaxis, yaxis):
    """Plotly (xref, yref) for coordinates of a kind (see kind_of_transform)."""
    return {"data": (xaxis, yaxis), "x": (xaxis, yaxis + " domain"),
            "y": (xaxis + " domain", yaxis), "axes": (xaxis + " domain", yaxis + " domain")}[kind]


# ---- one axes -----------------------------------------------------------------------------

class Converter:
    """Collects the traces, shapes and annotations of one or more axes."""

    def __init__(self):
        self.data = []
        self.shapes = []
        self.annotations = []
        self.skipped = []

    def skip(self, artist):
        name = type(artist).__name__
        if name not in self.skipped:
            self.skipped.append(name)

    def axes(self, ax, yaxis="y", log=False):
        """Adds everything drawn on ax, plotted against Plotly axes x / yaxis."""
        trace_axis = "y" if yaxis == "y" else "y" + yaxis[1:]
        for artist in list(ax.images) + list(ax.artists) + list(ax.tables):
            self.skip(artist)       # images, tables, other artists: not converted
        for artist in sorted(list(ax.patches) + list(ax.lines) + list(ax.collections)
                             + list(ax.texts), key=lambda a: a.get_zorder()):
            if not artist.get_visible():
                continue
            if isinstance(artist, Line2D):
                self.line(ax, artist, yaxis, trace_axis)
            elif isinstance(artist, Patch):
                self.patch(ax, artist, yaxis)
            elif isinstance(artist, PathCollection):
                self.scatter(ax, artist, trace_axis)
            elif isinstance(artist, PolyCollection):
                self.fill(ax, artist, trace_axis)
            elif isinstance(artist, Annotation):
                self.annotation(ax, artist, yaxis, log)
            elif hasattr(artist, "get_text"):
                self.text(ax, artist, yaxis, log)
            else:
                self.skip(artist)

    def line(self, ax, line, yaxis, trace_axis):
        """A Line2D: a trace, or a line shape for axhline / axvline."""
        kind = kind_of_transform(ax, line.get_transform())
        x, y = line.get_xdata(orig=False), line.get_ydata(orig=False)
        style = {"color": color(line.get_color(), line.get_alpha()),
                 "width": line.get_linewidth() * PX_PER_PT,
                 "dash": DASH.get(line.get_linestyle(), "solid")}
        label = visible_label(line)

        if kind in ("x", "y"):      # axvline / axhline
            xref, yref = refs(kind, "x", yaxis)
            if kind == "x":
                x0 = x1 = number(np.asarray(x, dtype=float)[0])
                y0, y1 = (number(v) for v in (np.min(y), np.max(y)))
            else:
                y0 = y1 = number(np.asarray(y, dtype=float)[0])
                x0, x1 = (number(v) for v in (np.min(x), np.max(x)))
            shape = {"type": "line", "xref": xref, "yref": yref, "x0": x0, "x1": x1,
                     "y0": y0, "y1": y1, "line": style, "layer": "above"}
            self.add_shape(shape, label)
            return
        if kind != "data":
            self.skip(line)
            return

        marker = line.get_marker()
        has_line = line.get_linestyle() not in ("None", "none", "", " ")
        has_marker = marker not in (None, "None", "none", "", " ")
        if not (has_line or has_marker):
            return
        trace = {"type": "scatter", "x": numbers(x), "y": numbers(y), "yaxis": trace_axis,
                 "mode": "+".join(m for m, on in (("lines", has_line), ("markers", has_marker))
                                  if on),
                 "hoverinfo": "x+y+name" if label else "x+y",
                 "name": label or "", "showlegend": bool(label)}
        if has_line:
            trace["line"] = style
        if has_marker:
            face = line.get_markerfacecolor()
            trace["marker"] = {"symbol": MARKER.get(str(marker), "circle"),
                               "size": line.get_markersize() * PX_PER_PT,
                               "color": color(face, line.get_alpha()) or style["color"],
                               "line": {"width": 0}}
        self.data.append(trace)

    def patch(self, ax, patch, yaxis):
        """A patch (axvspan, axhspan, Rectangle, Polygon): a rectangle shape over its extent."""
        kind = kind_of_transform(ax, patch.get_transform())
        if kind is None:
            self.skip(patch)
            return
        v = patch.get_patch_transform().transform(patch.get_path().vertices)
        if not len(v):
            return
        xref, yref = refs(kind, "x", yaxis)
        alpha = patch.get_alpha()
        fill = color(patch.get_facecolor(), alpha) if patch.get_fill() else None
        edge = color(patch.get_edgecolor(), alpha)
        shape = {"type": "rect", "xref": xref, "yref": yref,
                 "x0": number(v[:, 0].min()), "x1": number(v[:, 0].max()),
                 "y0": number(v[:, 1].min()), "y1": number(v[:, 1].max()),
                 "fillcolor": fill or "rgba(0,0,0,0)",
                 "line": {"width": patch.get_linewidth() * PX_PER_PT if edge else 0,
                          "color": edge or "rgba(0,0,0,0)"},
                 "layer": "below"}
        self.add_shape(shape, visible_label(patch))

    def add_shape(self, shape, label):
        """Adds a shape, with a legend entry if it has a label."""
        if label:
            shape.update(name=label, showlegend=True)
        self.shapes.append(shape)

    def scatter(self, ax, coll, trace_axis):
        """ax.scatter: markers at the offsets (one colour and size per point if given)."""
        if coll.get_offset_transform() is not ax.transData:
            self.skip(coll)
            return
        xy = np.asarray(coll.get_offsets(), dtype=np.float64).reshape(-1, 2)
        faces = coll.get_facecolors()
        sizes = coll.get_sizes()
        label = visible_label(coll)
        marker = {"size": (np.sqrt(sizes) * PX_PER_PT).tolist() if len(sizes) > 1 else
                  (float(np.sqrt(sizes[0])) * PX_PER_PT if len(sizes) else 6),
                  "color": [color(c) for c in faces] if len(faces) > 1 else
                  (color(faces[0]) if len(faces) else None),
                  "line": {"width": 0}}
        self.data.append({"type": "scattergl" if len(xy) > 2000 else "scatter",
                          "mode": "markers", "x": numbers(xy[:, 0]), "y": numbers(xy[:, 1]),
                          "yaxis": trace_axis, "marker": marker, "name": label or "",
                          "showlegend": bool(label)})

    def fill(self, ax, coll, trace_axis):
        """ax.fill_between: each polygon as a filled, closed trace."""
        if coll.get_transform() is not ax.transData:
            self.skip(coll)
            return
        faces = coll.get_facecolors()
        fillcolor = color(faces[0]) if len(faces) else "rgba(0,0,0,0.2)"
        label = visible_label(coll)
        for i, path in enumerate(coll.get_paths()):
            v = path.vertices
            self.data.append({"type": "scatter", "mode": "lines", "x": numbers(v[:, 0]),
                              "y": numbers(v[:, 1]), "yaxis": trace_axis, "fill": "toself",
                              "fillcolor": fillcolor, "line": {"width": 0},
                              "hoverinfo": "skip", "name": label or "",
                              "showlegend": bool(label) and i == 0})

    def text_style(self, text):
        """Font and alignment of a matplotlib Text as Plotly annotation fields."""
        ha = text.get_horizontalalignment()
        va = text.get_verticalalignment()
        return {"text": text.get_text().replace("\n", "<br>"),
                "font": {"size": text.get_fontsize() * PX_PER_PT,
                         "color": color(text.get_color(), text.get_alpha())},
                "xanchor": {"center": "center", "right": "right"}.get(ha, "left"),
                "yanchor": {"top": "top", "bottom": "bottom", "center": "middle",
                            "center_baseline": "middle", "baseline": "bottom"}.get(va,
                                                                                  "middle"),
                "showarrow": False}

    def position(self, kind, x, y, yaxis, log):
        """Annotation position fields; a log axis wants the logarithm of a data y value."""
        xref, yref = refs(kind, "x", yaxis)
        if log and kind in ("data", "y"):
            y = math.log10(y) if y > 0 else None
        return {"xref": xref, "yref": yref, "x": number(x), "y": None if y is None else
                number(y)}

    def text(self, ax, text, yaxis, log):
        """ax.text: an annotation at the text's position."""
        kind = kind_of_transform(ax, text.get_transform())
        if kind is None or not text.get_text():
            if kind is None:
                self.skip(text)
            return
        x, y = text.get_position()
        a = self.position(kind, x, y, yaxis, log)
        if a["y"] is None:
            return
        a.update(self.text_style(text))
        self.annotations.append(a)

    def annotation(self, ax, ann, yaxis, log):
        """ax.annotate: text at a data point, possibly shifted by an offset in points."""
        if ann.xycoords not in ("data", "axes fraction") or not ann.get_text():
            self.skip(ann)
            return
        kind = "data" if ann.xycoords == "data" else "axes"
        x, y = ann.xy
        a = self.position(kind, x, y, yaxis, log)
        if a["y"] is None:
            return
        a.update(self.text_style(ann))
        if ann.anncoords in ("offset points", "offset pixels"):
            scale = PX_PER_PT if ann.anncoords == "offset points" else 1.0
            dx, dy = ann.xyann
            a.update(xshift=dx * scale, yshift=dy * scale)
        self.annotations.append(a)


# ---- the figure ---------------------------------------------------------------------------

def axis_layout(ax, which, log_ok=True):
    """Title, range, scale and grid of one matplotlib axis as a Plotly axis dict."""
    if which == "x":
        lo, hi = ax.get_xlim()
        scale = ax.get_xscale()
        label = ax.get_xlabel()
        axis = ax.xaxis
    else:
        lo, hi = ax.get_ylim()
        scale = ax.get_yscale()
        label = ax.get_ylabel()
        axis = ax.yaxis
    log = scale == "log" and log_ok and lo > 0 and hi > 0
    out = {"title": {"text": label}, "type": "log" if log else "linear",
           "range": [math.log10(lo), math.log10(hi)] if log else [number(lo), number(hi)],
           "showgrid": any(line.get_visible() for line in axis.get_gridlines()),
           "zeroline": False, "automargin": True}
    if log:
        out["dtick"] = 1        # one tick label per decade (Plotly labels 2, 5 too otherwise)
    return out


def convert(ax, twin=None):
    """The Plotly figure of matplotlib axes ax (and a twin y axis sharing its x axis).

    With a twin, Plotly draws the axis that overlays the other on top. To keep ax in front as
    in matplotlib, ax becomes Plotly's "y2" (on the left, overlaying) and the twin "y" (on
    the right).
    """
    c = Converter()
    log = ax.get_yscale() == "log"
    has_twin = twin is not None and twin.get_visible()
    main = "y2" if has_twin else "y"
    c.axes(ax, main, log)
    layout = {"xaxis": axis_layout(ax, "x"), "yaxis": axis_layout(ax, "y")}

    if has_twin:
        front = c.data
        c.data = []
        c.axes(twin, "y", False)
        c.data = front + c.data             # legend: the main axes' entries first
        right = axis_layout(twin, "y")
        labels = twin.get_yticklabels()
        tick_color = color(labels[0].get_color()) if labels else None
        right.update(side="right", showgrid=False)
        if tick_color:
            right.update(tickfont={"color": tick_color},
                         title={"text": twin.get_ylabel(), "font": {"color": tick_color}})
        layout["yaxis2"] = dict(layout["yaxis"], overlaying="y", side="left")
        layout["yaxis"] = right

    title = ax.get_title()
    legend = ax.get_legend()
    layout.update(title={"text": title, "font": {"size": 15}} if title else None,
                  shapes=c.shapes, annotations=c.annotations,
                  showlegend=legend is not None,
                  legend=legend_layout(legend))
    return {"data": c.data, "layout": layout, "skipped": c.skipped}


# matplotlib legend location code -> (x, y, xanchor, yanchor) inside the plot
LEGEND_AT = {1: (0.99, 0.99, "right", "top"), 2: (0.01, 0.99, "left", "top"),
             3: (0.01, 0.01, "left", "bottom"), 4: (0.99, 0.01, "right", "bottom"),
             9: (0.5, 0.99, "center", "top"), 8: (0.5, 0.01, "center", "bottom")}


def legend_layout(legend):
    """Plotly legend inside the plot where matplotlib put it (upper right by default)."""
    x, y, xa, ya = LEGEND_AT.get(getattr(legend, "_loc", 1), LEGEND_AT[1])
    return {"x": x, "y": y, "xanchor": xa, "yanchor": ya,
            "bgcolor": "rgba(255,255,255,0.85)", "bordercolor": "rgba(0,0,0,0.15)",
            "borderwidth": 1, "font": {"size": 11}}
