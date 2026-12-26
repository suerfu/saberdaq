# Web viewer architecture

How the browser event viewer (`saberdaq-web.py`) works. The overlay modules
still draw with matplotlib; a converter turns their drawing into Plotly, so no
module had to change. Components outlined in orange are new; the rest is the
Tk viewer's code, reused unchanged.

## Components

Every request goes through one shared Viewer. The two sources feed it; it
renders with the Tk viewer's code on a figure that is never rasterised, and
`figjson` converts the result for the browser. The Handler is the only way in:
it checks the Host header, accepts changes only as JSON, and opens files only
from the folders given.

```mermaid
flowchart LR
  subgraph In[Where events come from]
    DAQ["SaberGraphics (C++)<br/>TCP :6510"]
    H5["HDF5 run file"]
  end
  subgraph Src[Event sources]
    LC["stream.py LiveClient<br/>(thread)"] --> LS["sources.py LiveSource<br/>last 500, dropped"]
    HF["h5file.py H5EventFile"] --> FS["sources.py FileSource"]
  end
  subgraph Srv[Shared server]
    V["webapp.py Viewer<br/>lock, source, registry,<br/>poller 0.5 s, counters"]:::new
    R["render.py Renderer"] --> P["plugin.run()<br/>finder + overlays"]
    P --> MF["matplotlib Figure<br/>(never rasterised)"] --> FJ["figjson.convert()"]:::new
  end
  subgraph Web[HTTP and browser]
    HD["webapp.py Handler<br/>Host check, JSON POST, SSE"]:::new
    BR["viewer.js + plotly.js"]:::new
  end
  DAQ -- TCP --> LC
  H5 -- h5py --> HF
  LS -- "get(k)" --> V
  FS -- "get(k)" --> V
  V -- "render()" --> R
  FJ -- "Plotly JSON" --> HD
  V <-- "calls / news" --> HD
  BR -- requests --> HD
  HD -- "JSON, SSE news" --> BR
  V -. "settings" .-> CFG[("webviewer.json")]
  classDef new stroke:#ff4a1c,stroke-width:2px
```

## Showing one event

Measured on the NaI data with all overlays on: render ≈ 28 ms, convert ≈ 9 ms.
The lock serialises requests from all browsers, so the shared figure is never
drawn by two threads at once. The browser merges requests that arrive while
one is under way, so fast key repeats do not pile up.

```mermaid
sequenceDiagram
  participant B as Browser
  participant H as Handler
  participant V as Viewer
  participant R as Renderer
  participant M as Modules
  participant F as figjson
  B->>H: GET /api/event (k, channel, display, dropped)
  Note over H: check Host header
  H->>V: event(q)
  Note over V: lock, pick(): k -= newly dropped
  V->>R: render(src, k, event, key)
  R->>M: finder.compute(ctx)
  M-->>R: PulseInfo
  R->>M: overlays: compute, draw(ax)
  Note over R: waveform on ax, integral on ax2
  R-->>V: info text
  V->>F: convert(ax, ax2)
  F-->>V: {data, layout, skipped}
  V-->>H: dict (lock released)
  H-->>B: JSON, ~100-150 kB
  Note over B: Plotly.react, zoom kept (uirevision)
```

## Live updates

The server pushes news, the browser decides what to fetch. The news carries
only counters, so it is cheap to send to every browser. Each browser sends the
number of dropped events it knew about with every request, and the server
moves the position by the events dropped since, so ← and → stay exact while
the history scrolls.

```mermaid
sequenceDiagram
  participant D as SaberGraphics
  participant L as LiveClient thread
  participant V as Viewer poller
  participant H as Handler (SSE)
  participant B as Browser
  D->>L: event frame (TCP)
  loop every 0.5 s, under the lock
    V->>L: refresh() -> drain()
    L-->>V: new events
    Note over V: history of 500: dropped += overflow
    Note over V: version += 1, notify_all()
  end
  V->>H: wakes the waiting stream
  H->>B: data: {version, n, dropped}
  alt follow on
    B->>H: GET /api/event?k=-1
  else follow off
    Note over B: k -= dropped since (same event stays)
  end
  H-->>B: ": idle" every 15 s when quiet
```

## A settings change

The source and the analysis settings are shared and saved in
`~/.config/saberdaq/webviewer.json`. The event, channel and display options
(subtract baseline, integral, µs, log, legend) belong to each browser and are
kept in its localStorage.

```mermaid
flowchart LR
  A["Browser A edits a parameter"] --> P["POST /api/module (JSON)"]
  P --> V["Viewer: Param.convert(), registry.set_value()"]
  V -->|ok| S["webviewer.json saved, settings += 1, notify()"]
  S --> All["Every browser: reload modules, redraw"]
  V -->|bad value| E["400 with the reason, field outlined red"]
```

## What figjson converts

| matplotlib | Plotly |
|---|---|
| ax.plot (Line2D) | scatter trace: lines and/or markers |
| ax.axhline · ax.axvline | line shape, one end in “domain” coordinates |
| ax.axhspan · ax.axvspan · patches | rect shape over the patch, drawn below the traces |
| ax.text (data or axes fraction) | annotation, xref “x” or “x domain” |
| ax.annotate (offset points) | annotation with xshift / yshift in pixels |
| ax.scatter | markers (WebGL above 2000 points) |
| ax.fill_between | closed trace filled “toself” |
| ax.twinx() | ax becomes y2 (left, in front); the twin y (right) |
| log y scale | axis type “log”; range and text y as log10 |
| legend location | legend inside the plot at the same corner |
| images, tables, other artists | left out, listed in “skipped” |

## Files

| File | Status | Role |
|---|---|---|
| `saberdaq-web.py` | new | command line; builds the Registry, starts the Server, opens the first source |
| `saberview/cli.py` | new | module options and make_registry(), shared with saberdaq-viewer.py |
| `saberview/webapp.py` | new | Viewer (shared state, poller, settings) and Handler (HTTP, SSE, checks) |
| `saberview/figjson.py` | new | matplotlib axes → Plotly figure |
| `saberview/web/` | new | index.html, viewer.js, viewer.css; plotly.js 2.35.2 in vendor/ |
| `render.py · plugin.py · plugins/` | reused | analysis and drawing, unchanged |
| `sources.py · stream.py · h5file.py` | reused | files and the live stream, unchanged |
| `test_saberview.py` | extended | 9 new tests: converter, server, protections, live position, SSE |
