"""saberview: Python tools to look at saberdaq data.

Modules:

    event   - Event / Waveform data model shared by all sources
    pulse   - pulse analysis (baseline, extremes, integral, rise time, ...)
    stream  - client for the live event stream of the SaberGraphics module
    h5file  - reader for HDF5 files written by SaberHDF5Recorder
    rate    - trigger rate from the board's event counter and trigger time tag
    plugin  - analysis modules of the viewer (pulse finders, overlays) and their registry
    plugins - the built-in modules
    sources - event sources of the viewer (file, live stream)
    render  - draws a waveform with its analysis (toolkit independent)
    gui     - the Tk window of the viewer
    settings - viewer settings kept between sessions

Programs: saberdaq-monitor.py (real-time monitor), saberdaq-viewer.py (event viewer) and
saberdaq-fft.py (noise spectrum).
"""

from .event import Event, Waveform
from .pulse import PulseInfo, analyze

__all__ = ["Event", "Waveform", "PulseInfo", "analyze"]
