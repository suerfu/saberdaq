"""Analysis modules ("plugins") of the event viewer.

There are two kinds of module:

PulseFinder  decides the baseline and the pulse region of a waveform and returns a PulseInfo
             (see saberview.pulse). Exactly one finder is active; everything the viewer draws
             by default (baseline, threshold, pulse region, integral, the info panel) comes
             from it. Most finders only decide the region and then call
             saberview.pulse.build_pulse, which computes integral, rise time, ... from it.

Overlay      runs after the finder, can compute more quantities, draw on the plot and add
             lines to the info panel. Any number of overlays can be switched on.

A module is a class with a `name`, a list of `params` the user can change in the viewer, and
methods compute() / draw() / info(). Minimal overlay:

    import numpy as np
    from saberview.plugin import Overlay, Param

    class PeakCount(Overlay):
        name = "peak count"
        description = "Counts local maxima above N rms."
        params = [Param("nsigma", 5.0, "threshold in baseline rms")]

        def compute(self, ctx):
            s = ctx.pulse.signal
            thr = self.p.nsigma * ctx.pulse.baseline_rms
            peaks = np.nonzero((s[1:-1] > thr) & (s[1:-1] >= s[:-2]) & (s[1:-1] > s[2:]))[0] + 1
            return {"peaks": peaks}

        def draw(self, ax, ctx, result):
            peaks = result["peaks"]
            ax.plot(ctx.time(peaks * ctx.dt), ctx.y_signal(ctx.pulse.signal[peaks]),
                    "x", color="k", label="peaks")

        def info(self, ctx, result):
            return [f"peaks    {len(result['peaks'])}"]

Modules are found in

  * saberview/plugins/        (the built-in ones),
  * ~/.config/saberdaq/viewer-modules/,
  * the directories in $SABERVIEW_MODULES (separated by ':'),
  * directories or .py files given with --modules, or loaded from the viewer's Modules menu.

Every subclass of PulseFinder or Overlay defined in such a file (and not starting with "_")
is registered. Files can be edited while the viewer runs: Modules > Reload picks up changes.

How the pieces fit: the Registry knows the module classes and keeps one instance of each
(holding its parameter values). For every waveform shown, the renderer builds a Context and
calls run(), which runs the active finder and then the enabled overlays; it then calls their
draw() and info() with the results.
"""

import importlib.util
import inspect
import os
import sys
import traceback
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from .pulse import PulseInfo

USER_DIR = os.path.join(os.path.expanduser("~"), ".config", "saberdaq", "viewer-modules")


# ---------------------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------------------

@dataclass
class Param:
    """A parameter the user can change.

    The type is taken from the default (float, int, bool or str); with `choices` it is a
    drop-down list. min / max limit numeric values.
    """

    name: str
    default: Any
    help: str = ""
    choices: Optional[Sequence[Any]] = None
    min: Optional[float] = None
    max: Optional[float] = None

    @property
    def kind(self):
        """The parameter's type: the type of its default value."""
        return type(self.default)

    def convert(self, value):
        """value (possibly text typed by the user) converted to the parameter's type.

        Raises ValueError, with a message starting with the parameter name, if it does not fit.
        """
        try:
            return self._convert(value)
        except ValueError as e:
            msg = str(e)
            raise ValueError(msg if msg.startswith(self.name + ":")
                             else f"{self.name}: {msg}") from None

    def _convert(self, value):
        """Does the work of convert(): type conversion, then the choices / min / max checks."""
        k = self.kind
        if k is bool:
            if isinstance(value, str):
                v = value.strip().lower()
                if v in ("1", "true", "yes", "on"):
                    value = True
                elif v in ("0", "false", "no", "off"):
                    value = False
                else:
                    raise ValueError(f"{self.name}: not a yes/no value: {value!r}")
            value = bool(value)
        elif k is int:
            value = int(float(value)) if isinstance(value, str) else int(value)
        elif k is float:
            value = float(value)
        else:
            value = str(value)

        if self.choices is not None and value not in self.choices:
            raise ValueError(f"{self.name}: must be one of {', '.join(map(str, self.choices))}")
        if k in (int, float):
            if self.min is not None and value < self.min:
                raise ValueError(f"{self.name}: must be at least {self.min}")
            if self.max is not None and value > self.max:
                raise ValueError(f"{self.name}: must be at most {self.max}")
        return value


class Values:
    """Attribute access to a module's parameter values: self.p.nsigma

    Wraps the dict of values (kept in _d); self.p["nsigma"] works as well.
    """

    def __init__(self, data):
        # the normal setattr would go through __setattr__ below and store it in _d
        object.__setattr__(self, "_d", data)

    def __getattr__(self, name):
        try:
            return self._d[name]
        except KeyError:
            raise AttributeError(f"no parameter {name!r}") from None

    def __setattr__(self, name, value):
        self._d[name] = value

    def __getitem__(self, name):
        return self._d[name]


# ---------------------------------------------------------------------------------------
# Context: what a module sees, and helpers to draw in the current display coordinates
# ---------------------------------------------------------------------------------------

@dataclass
class Context:
    """What a module sees: the waveform, its event and the results computed so far.

    Also knows how the waveform is displayed, so that modules can draw in plot coordinates
    with time(), t(), y_raw() and y_signal() without caring about units or the log scale.
    """

    waveform: Any                        # saberview.event.Waveform
    event: Any                           # saberview.event.Event
    pulse: Optional[PulseInfo] = None    # result of the active pulse finder
    results: Dict[str, Any] = field(default_factory=dict)   # results of the overlays run so far
    # display state (set by the renderer)
    scale: float = 1e-3                  # ns -> displayed time unit
    tunit: str = "µs"
    log: bool = False                    # pulse height on a log axis
    offset: float = 0.0                  # linear display: value subtracted from the ADC counts

    @property
    def samples(self) -> np.ndarray:
        """The raw ADC samples of the waveform."""
        return self.waveform.samples

    @property
    def dt(self) -> float:
        """sampling period in ns"""
        return self.waveform.sampling_ns

    @property
    def n(self) -> int:
        """Number of samples."""
        return len(self.waveform.samples)

    @property
    def pre_trigger(self) -> Optional[int]:
        """Samples before the trigger, or None if unknown."""
        return self.waveform.pre_trigger

    def time(self, ns):
        """time in ns from the first sample -> x coordinate of the plot"""
        return np.asarray(ns) * self.scale if np.ndim(ns) else ns * self.scale

    def t(self) -> np.ndarray:
        """x coordinates of all samples"""
        return self.waveform.times_ns() * self.scale

    def y_raw(self, adc):
        """ADC counts -> y coordinate of the plot (pulse height in log mode)"""
        adc = np.asarray(adc, dtype=np.float64)
        if self.log:
            return self.pulse.polarity * (adc - self.pulse.baseline)
        return adc - self.offset

    def y_signal(self, s):
        """signal (baseline-subtracted, pulse positive, as PulseInfo.signal) -> y coordinate"""
        s = np.asarray(s, dtype=np.float64)
        if self.log:
            return s
        return self.pulse.baseline + self.pulse.polarity * s - self.offset


# ---------------------------------------------------------------------------------------
# Modules
# ---------------------------------------------------------------------------------------

class Module:
    """Base class of all analysis modules (use PulseFinder or Overlay, not this one).

    Class attributes: name (shown in the menus; the class name if empty), description, params
    (list of Param). Each instance holds its parameter values in self.p.
    """

    name: str = ""
    description: str = ""
    params: List[Param] = []
    kind = "module"
    source = "built-in"                 # file it was loaded from (set by the registry)

    def __init__(self, values: Optional[dict] = None):
        data = {p.name: p.default for p in self.params}
        self.p = Values(data)
        if values:
            self.set_values(values, strict=False)

    def values(self) -> dict:
        """A copy of the current parameter values, {name: value}."""
        return dict(self.p._d)

    def set_value(self, name, value):
        """Sets one parameter (converted with Param.convert); KeyError if there is no such one."""
        for p in self.params:
            if p.name == name:
                self.p._d[name] = p.convert(value)
                return
        raise KeyError(f"{self.name}: no parameter {name!r}")

    def set_values(self, values: dict, strict=True):
        """Sets several parameters; with strict=False unknown names and bad values are skipped."""
        for k, v in values.items():
            try:
                self.set_value(k, v)
            except (KeyError, ValueError):
                if strict:
                    raise

    def reset(self):
        """Sets all parameters back to their defaults."""
        self.p._d.update({p.name: p.default for p in self.params})

    def draw(self, ax, ctx: Context, result):
        """Draws on the waveform axis; result is what compute() returned.

        Draw in display coordinates: use ctx.time, ctx.y_raw, ctx.y_signal. Give artists a
        label= to put them in the legend.
        """

    def info(self, ctx: Context, result) -> List[str]:
        """Lines for the info panel."""
        return []


class PulseFinder(Module):
    """A module that finds the baseline and pulse of a waveform; exactly one is active."""

    kind = "finder"

    def compute(self, ctx: Context) -> PulseInfo:
        """Analyzes ctx.waveform and returns its PulseInfo (must be overridden)."""
        raise NotImplementedError


class Overlay(Module):
    """A module run after the finder (ctx.pulse is set); any number can be enabled."""

    kind = "overlay"
    enabled_by_default = False

    def compute(self, ctx: Context):
        """Computes the overlay's result (anything; passed to draw() and info())."""
        return None


# ---------------------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------------------

class Registry:
    """Known module classes, the instances in use, the active finder and enabled overlays."""

    def __init__(self):
        self.classes: Dict[str, type] = {}       # name -> class, in the order found
        self.instances: Dict[str, Module] = {}
        self.finder_name: Optional[str] = None
        self.enabled: List[str] = []             # overlays, in the order they run
        self.errors: List[str] = []              # problems while loading
        self.paths: List[str] = []               # extra files/directories loaded

    # ---- discovery ----------------------------------------------------------------------

    def register(self, cls, source="built-in"):
        """Registers a module class; returns False if cls is not one (or is private).

        A class with the name of one already registered replaces it.
        """
        if not (inspect.isclass(cls) and issubclass(cls, (PulseFinder, Overlay))) \
                or cls in (PulseFinder, Overlay) or cls.__name__.startswith("_"):
            return False

        name = cls.name or cls.__name__
        cls.name = name
        cls.source = source
        old = self.classes.get(name)
        self.classes[name] = cls
        if old is not None and name in self.instances:
            # reloaded: keep the parameter values the user set
            values = self.instances[name].values()
            self.instances[name] = cls(values)
        return True

    def register_module(self, mod, source):
        """Registers the module classes defined in the Python module mod; returns how many.

        Classes imported into mod from elsewhere (e.g. PulseFinder itself) are skipped.
        """
        n = 0
        for obj in list(vars(mod).values()):          # in the order they are defined
            if inspect.isclass(obj) and obj.__module__ == mod.__name__ \
                    and self.register(obj, source):
                n += 1
        return n

    def load_file(self, path):
        """Imports a .py file and registers its modules. Returns the number registered.

        Errors are appended to self.errors (and 0 is returned).
        """
        path = os.path.abspath(path)

        # a unique module name derived from the path, so files of the same name do not clash
        modname = "saberview_user_" + "".join(c if c.isalnum() else "_" for c in path)
        try:
            spec = importlib.util.spec_from_file_location(modname, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[modname] = mod
            spec.loader.exec_module(mod)
        except Exception:
            sys.modules.pop(modname, None)
            self.errors.append(f"{path}:\n{traceback.format_exc(limit=-3)}")
            return 0
        return self.register_module(mod, path)

    def load_path(self, path, remember=True):
        """Loads a .py file or every .py file of a directory; returns the number registered.

        With remember=True the path is kept in self.paths (saved with the settings, reloaded by
        reload()) and a missing path is reported in self.errors.
        """
        path = os.path.abspath(os.path.expanduser(path))
        if remember and path not in self.paths:
            self.paths.append(path)
        if os.path.isdir(path):
            return sum(self.load_file(os.path.join(path, f))
                       for f in sorted(os.listdir(path))
                       if f.endswith(".py") and not f.startswith("_"))
        if os.path.isfile(path):
            return self.load_file(path)
        if remember:
            self.errors.append(f"{path}: not found")
        return 0

    def load_builtin(self):
        """Registers the modules of saberview/plugins listed in plugins.MODULES."""
        from . import plugins

        for name in plugins.MODULES:
            mod = importlib.import_module(f"{plugins.__name__}.{name}")
            self.register_module(mod, "built-in")

    def load_default(self, extra=()):
        """Built-in modules, then the user directory, $SABERVIEW_MODULES and `extra`."""
        self.load_builtin()
        if os.path.isdir(USER_DIR):
            self.load_path(USER_DIR, remember=False)
        for d in os.environ.get("SABERVIEW_MODULES", "").split(os.pathsep):
            if d:
                self.load_path(d)
        for p in extra:
            self.load_path(p)

        # default choices: the first finder found, and the overlays that ask to be enabled
        if self.finder_name is None:
            self.finder_name = next(
                (n for n, c in self.classes.items() if c.kind == "finder"), None)
        for n, c in self.classes.items():
            if c.kind == "overlay" and c.enabled_by_default and n not in self.enabled:
                self.enabled.append(n)

    def reload(self):
        """Re-imports the built-in and user modules (to pick up edits)."""
        from . import plugins

        self.errors = []
        importlib.reload(plugins)       # MODULES may have changed
        for name in plugins.MODULES:
            full = f"{plugins.__name__}.{name}"
            mod = (importlib.reload(sys.modules[full]) if full in sys.modules
                   else importlib.import_module(full))
            self.register_module(mod, "built-in")

        if os.path.isdir(USER_DIR):
            self.load_path(USER_DIR, remember=False)
        for p in list(self.paths):
            self.load_path(p, remember=False)

    # ---- use ----------------------------------------------------------------------------

    def names(self, kind):
        """Names of the registered modules of a kind ("finder" or "overlay"), in order found."""
        return [n for n, c in self.classes.items() if c.kind == kind]

    def get(self, name) -> Module:
        """The instance of module `name`, created with default values on first use."""
        if name not in self.instances:
            self.instances[name] = self.classes[name]()
        return self.instances[name]

    @property
    def finder(self) -> PulseFinder:
        """The instance of the active pulse finder."""
        return self.get(self.finder_name)

    def set_finder(self, name):
        """Makes `name` the active pulse finder; KeyError if it is not a registered finder."""
        if name not in self.classes or self.classes[name].kind != "finder":
            raise KeyError(f"no pulse finder {name!r}")
        self.finder_name = name

    def enable(self, name, on=True):
        """Switches an overlay on (appended to the run order) or off."""
        if name not in self.classes or self.classes[name].kind != "overlay":
            raise KeyError(f"no overlay {name!r}")
        if on and name not in self.enabled:
            self.enabled.append(name)
        elif not on and name in self.enabled:
            self.enabled.remove(name)

    def overlays(self) -> List[Overlay]:
        """Instances of the enabled overlays, in the order they run."""
        return [self.get(n) for n in self.enabled if n in self.classes]

    # ---- settings (saved between sessions) ----------------------------------------------

    def state(self) -> dict:
        """Active finder, enabled overlays, extra paths and parameter values, as a JSON-able dict.

        The paths are not loaded again by restore(): pass them to load_default(extra=...).
        """
        return {"finder": self.finder_name, "enabled": list(self.enabled),
                "paths": list(self.paths),
                "values": {n: m.values() for n, m in self.instances.items()}}

    def restore(self, state: dict):
        """Applies a dict from state(); names of modules not registered are ignored."""
        for n, v in (state.get("values") or {}).items():
            if n in self.classes:
                self.get(n).set_values(v, strict=False)
        if state.get("finder") in self.classes:
            self.finder_name = state["finder"]
        if "enabled" in state:
            self.enabled = [n for n in state["enabled"]
                            if n in self.classes and self.classes[n].kind == "overlay"]


def run(registry: Registry, ctx: Context):
    """Runs the finder and the enabled overlays on ctx, filling ctx.pulse and ctx.results.

    Returns {overlay name: error text} for the overlays that failed (their result is left
    out). An error of the finder is raised.
    """
    ctx.pulse = registry.finder.compute(ctx)
    ctx.results = {}
    errors = {}
    for m in registry.overlays():
        try:
            ctx.results[m.name] = m.compute(ctx)
        except Exception as e:     # a broken user module must not stop the viewer
            errors[m.name] = f"{type(e).__name__}: {e}"
    return errors
