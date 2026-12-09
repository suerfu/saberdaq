"""saberview: Python tools to look at saberdaq data.

    event   - Event / Waveform data model shared by all sources
    pulse   - pulse analysis (baseline, extremes, integral, rise time, ...)
    stream  - client for the live event stream of the SaberGraphics module
    h5file  - reader for HDF5 files written by SaberHDF5Recorder
    plugin  - analysis modules of the viewer (pulse finders, overlays) and their registry
    plugins - the built-in modules
    sources - event sources of the viewer (file, live stream)
    render  - draws a waveform with its analysis (toolkit independent)
    gui     - the Tk window of the viewer

Programs: saberdaq-monitor.py (real-time monitor) and saberdaq-viewer.py (event viewer).
"""

from .event import Event, Waveform
from .pulse import PulseInfo, analyze

__all__ = ["Event", "Waveform", "PulseInfo", "analyze"]
