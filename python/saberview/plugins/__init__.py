"""Built-in analysis modules of the event viewer (see saberview.plugin for how to write one).

MODULES lists the files loaded, in order: the first pulse finder found is the default.
"""

MODULES = ["finders", "filters", "timing", "integrals", "quality"]
