"""Command line options shared by the viewers (saberdaq-viewer.py, saberdaq-web.py).

add_module_args(parser) adds the options that choose and set up the analysis modules;
make_registry(args, settings) loads the modules and applies the saved settings, then those
options; list_modules(registry) prints them for --list-modules.
"""

import sys

from .plugin import Registry


def add_module_args(ap):
    """Adds --nsigma, --finder, --overlay, --no-overlay, --set, --modules, --list-modules."""
    ap.add_argument("--nsigma", type=float,
                    help="threshold finder: pulse threshold in units of baseline RMS")
    ap.add_argument("--finder", metavar="NAME", help="pulse finder to use (see --list-modules)")
    ap.add_argument("--overlay", action="append", metavar="NAME",
                    help="switch an overlay module on (repeatable)")
    ap.add_argument("--no-overlay", action="append", metavar="NAME",
                    help="switch an overlay module off")
    ap.add_argument("--set", action="append", metavar="MODULE.PARAM=VALUE",
                    help="set a module parameter")
    ap.add_argument("--modules", action="append", metavar="PATH",
                    help="load analysis modules from a .py file or a folder (repeatable)")
    ap.add_argument("--list-modules", action="store_true",
                    help="list the analysis modules and exit")


def make_registry(args, settings):
    """Loads the analysis modules and applies the saved settings, then the command line.

    Exits with a message if a module, overlay or parameter named on the command line does not
    exist.
    """
    # built-in modules, plus the module paths of the last session and --modules
    reg = Registry()
    reg.load_default(extra=list(settings.get("registry", {}).get("paths", []))
                     + (args.modules or []))
    if settings.get("registry"):
        reg.restore(settings["registry"])

    # command line options override the saved settings
    if args.nsigma is not None and "threshold" in reg.classes:
        reg.get("threshold").set_value("nsigma", args.nsigma)
    try:
        if args.finder:
            reg.set_finder(args.finder)
        for name in args.overlay or []:
            reg.enable(name)
        for name in args.no_overlay or []:
            reg.enable(name, False)
    except KeyError as e:
        raise SystemExit(f"{e.args[0]} (see --list-modules)")

    # --set MODULE.PARAM=VALUE (the module name may contain dots: split at the last one)
    for item in args.set or []:
        target, _, value = item.partition("=")
        module, _, param = target.rpartition(".")
        if not module or not value:
            raise SystemExit(f"--set {item}: expected MODULE.PARAM=VALUE")
        if module not in reg.classes:
            raise SystemExit(f"--set {item}: no module {module!r}")
        try:
            reg.get(module).set_value(param, value)
        except (KeyError, ValueError) as e:
            raise SystemExit(f"--set {item}: {e}")
    return reg


def list_modules(reg):
    """Prints the modules with their parameters (* marks the active finder / enabled overlays)."""
    for kind, title in (("finder", "pulse finders"), ("overlay", "overlays")):
        print(f"{title}:")
        for n in reg.names(kind):
            m = reg.get(n)
            mark = "*" if (n == reg.finder_name or n in reg.enabled) else " "
            src = "" if m.source == "built-in" else f"   [{m.source}]"
            print(f" {mark} {n}{src}")
            for p in m.params:
                print(f"       {p.name} = {m.p[p.name]!r}   {p.help}")
    for e in reg.errors:
        print("error:", e, file=sys.stderr)

