"""Expression evaluation with units and design variables.

Values are written like in the reference workflow: ``10mm``, ``w/2 + 0.5mm``,
``2.4GHz``, ``45deg``. A plain number in a length field means model units.
"""
from __future__ import annotations

import ast
import functools
import math
import re

LENGTH_UNITS = {
    "fm": 1e-15, "pm": 1e-12, "nm": 1e-9, "um": 1e-6, "mm": 1e-3, "cm": 1e-2,
    "dm": 1e-1, "meter": 1.0, "m": 1.0, "km": 1e3, "mil": 25.4e-6, "in": 25.4e-3,
    "ft": 0.3048,
}
FREQ_UNITS = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9, "THz": 1e12}
ANGLE_UNITS = {"deg": math.pi / 180.0, "rad": 1.0, "degree": math.pi / 180.0}
OTHER_UNITS = {
    "ohm": 1.0, "Ohm": 1.0, "mOhm": 1e-3, "mohm": 1e-3, "kOhm": 1e3, "MOhm": 1e6, "kohm": 1e3, "Mohm": 1e6,
    "V": 1.0, "mV": 1e-3, "uV": 1e-6, "kV": 1e3, "A": 1.0, "mA": 1e-3, "uA": 1e-6, "nA": 1e-9,
    "nH": 1e-9, "pH": 1e-12, "uH": 1e-6, "mH": 1e-3, "H": 1.0,
    "fF": 1e-15, "pF": 1e-12, "nF": 1e-9, "uF": 1e-6, "F": 1.0,
    "fC": 1e-15, "pC": 1e-12, "nC": 1e-9, "uC": 1e-6, "mC": 1e-3, "C": 1.0,
    "S_per_m": 1.0, "siemens/m": 1.0, "W": 1.0, "mW": 1e-3, "s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12,
}
ALL_UNITS: dict[str, float] = {**LENGTH_UNITS, **FREQ_UNITS, **ANGLE_UNITS, **OTHER_UNITS}

# Longest unit names first so that "mm" wins over "m".
_UNIT_PATTERN = "|".join(sorted((re.escape(u) for u in ALL_UNITS), key=len, reverse=True))
_NUM_UNIT = re.compile(
    r"(?<![A-Za-z_\d.])((?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?j?)\s*(" + _UNIT_PATTERN + r")(?![A-Za-z_\d])"
)

_FUNCS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos,
    "atan": math.atan, "atan2": math.atan2, "sqrt": math.sqrt, "exp": math.exp, "ln": math.log,
    "log": math.log10, "log10": math.log10, "abs": abs, "min": min, "max": max, "pow": pow,
    "floor": math.floor, "ceil": math.ceil, "round": round, "if": lambda c, a, b: a if c else b,
    "even": lambda x: int(x) % 2 == 0, "odd": lambda x: int(x) % 2 == 1, "sinh": math.sinh,
    "cosh": math.cosh, "tanh": math.tanh, "sign": lambda x: (x > 0) - (x < 0),
}
_CONSTS = {"pi": math.pi, "PI": math.pi, "e0": 8.8541878128e-12, "u0": 4e-7 * math.pi, "c0": 299792458.0}

# What the Design Properties dialog lists under "Constants & Functions...": (name, insert text, description).
# Every entry of _CONSTS and _FUNCS is listed here; tests/test_expr_reference.py keeps the two in step.
CONSTANT_INFO: list[tuple[str, str, str]] = [
    ("pi", "pi", "3.14159265...  (also PI)"),
    ("PI", "PI", "3.14159265...  (same as pi)"),
    ("c0", "c0", "Speed of light in vacuum, 299792458 m/s"),
    ("e0", "e0", "Vacuum permittivity, 8.8541878128e-12 F/m"),
    ("u0", "u0", "Vacuum permeability, 4*pi*1e-7 H/m"),
]
FUNCTION_INFO: list[tuple[str, str, str]] = [
    ("sin(x)", "sin()", "Sine, x in radians (45deg is converted)"),
    ("cos(x)", "cos()", "Cosine, x in radians"),
    ("tan(x)", "tan()", "Tangent, x in radians"),
    ("asin(x)", "asin()", "Arc sine, result in radians"),
    ("acos(x)", "acos()", "Arc cosine, result in radians"),
    ("atan(x)", "atan()", "Arc tangent, result in radians"),
    ("atan2(y, x)", "atan2(, )", "Arc tangent of y/x in the right quadrant, radians"),
    ("sinh(x)", "sinh()", "Hyperbolic sine"),
    ("cosh(x)", "cosh()", "Hyperbolic cosine"),
    ("tanh(x)", "tanh()", "Hyperbolic tangent"),
    ("sqrt(x)", "sqrt()", "Square root"),
    ("exp(x)", "exp()", "e to the power x"),
    ("ln(x)", "ln()", "Natural logarithm"),
    ("log(x)", "log()", "Base-10 logarithm (same as log10)"),
    ("log10(x)", "log10()", "Base-10 logarithm"),
    ("pow(x, y)", "pow(, )", "x to the power y (also x^y or x**y)"),
    ("abs(x)", "abs()", "Absolute value"),
    ("sign(x)", "sign()", "-1, 0 or 1"),
    ("min(a, b, ...)", "min(, )", "Smallest argument"),
    ("max(a, b, ...)", "max(, )", "Largest argument"),
    ("floor(x)", "floor()", "Round down to an integer"),
    ("ceil(x)", "ceil()", "Round up to an integer"),
    ("round(x)", "round()", "Round to the nearest integer"),
    ("if(cond, a, b)", "if(, , )", "a when cond is true, otherwise b, e.g. if(w > 2mm, 1mm, 0.5mm)"),
    ("even(n)", "even()", "1 when n is even, otherwise 0"),
    ("odd(n)", "odd()", "1 when n is odd, otherwise 0"),
]
UNIT_GROUPS: list[tuple[str, dict[str, float]]] = [
    ("Length", LENGTH_UNITS), ("Frequency", FREQ_UNITS), ("Angle", ANGLE_UNITS), ("Other", OTHER_UNITS),
]

_ALLOWED_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Call,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd, ast.FloorDiv,
    ast.Compare, ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.Eq, ast.NotEq, ast.BoolOp, ast.And, ast.Or,
    ast.IfExp, ast.Not,
)


class ExprError(ValueError):
    pass


def _strip_units(text: str, scale: dict[str, float] | None = None) -> tuple[str, bool]:
    found = False

    def repl(m: re.Match) -> str:
        nonlocal found
        found = True
        f = ALL_UNITS[m.group(2)] * (scale or {}).get(m.group(2), 1.0)
        return f"({m.group(1)}*{f!r})"

    return _NUM_UNIT.sub(repl, text), found


@functools.lru_cache(maxsize=16384)
def _compiled(text: str, scale: tuple) -> tuple:
    """(code object, referenced variable names in order, carries a unit) of an expression, checked once: the
    same expressions are evaluated again and again (circuit and optimization evaluations)."""
    code, has_unit = _strip_units(text, dict(scale) or None)
    try:
        tree = ast.parse(code.replace("^", "**"), mode="eval")
    except SyntaxError as e:
        raise ExprError(f"Invalid expression '{text}'") from e
    refs: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ExprError(f"Unsupported syntax in '{text}'" + (
                ". Write decimals with a point" if re.fullmatch(r"\s*[-+]?\d+,\d+\s*[^\W\d]*\s*", text) else ""))
        if isinstance(node, ast.Name) and node.id not in _FUNCS and node.id not in _CONSTS and node.id not in refs:
            refs.append(node.id)
    return compile(tree, "<expr>", "eval"), tuple(refs), has_unit


class Evaluator:
    """Evaluates expressions against variables. Variables are evaluated lazily
    and may reference each other. Results are SI values."""

    # the units whose dimension is followed (see dimension()); a factor per kind, irrational so that
    # different exponents never give the same result
    _DIM_KINDS = (("length", LENGTH_UNITS, math.sqrt(2.0)), ("freq", FREQ_UNITS, math.sqrt(3.0)))

    def __init__(self, variables: dict[str, str] | None = None, model_unit: str = "mm",
                 _scale: dict[str, float] | None = None):
        self.variables = dict(variables or {})
        self.model_unit = model_unit
        self._scale = _scale            # unit -> extra factor: finding the dimension, enlarged models (scaling.py)
        self._cache: dict[str, tuple[float, bool]] = {}
        self._stack: list[str] = []

    @property
    def unit_scale(self) -> float:
        return LENGTH_UNITS[self.model_unit] * (self._scale or {}).get("m", 1.0)

    @property
    def enlarged(self) -> float:
        """How many times larger than in reality its lengths are (1 but for the enlarged models of scaling.py)."""
        return (self._scale or {}).get("m", 1.0)

    @property
    def speed(self) -> float:
        """Factor of the speed of light in the scaled units (1 without a scale)."""
        return (self._scale or {}).get("m", 1.0) * (self._scale or {}).get("Hz", 1.0)

    def _var(self, name: str, allow_complex: bool = False) -> tuple[float, bool]:
        if name in self._cache:
            return self._cache[name]
        ckey = (name, "complex")          # a complex variable (zchip = 12-150j ohm), only for complex fields
        if allow_complex and ckey in self._cache:
            return self._cache[ckey]
        if name in self._stack:
            raise ExprError(f"Circular variable reference: {' -> '.join(self._stack + [name])}")
        if name not in self.variables:
            raise ExprError(f"Unknown variable '{name}'")
        self._stack.append(name)
        try:
            try:
                res = self._eval(self.variables[name])
            except ExprError:
                if not allow_complex:
                    raise
                res = self._eval(self.variables[name], allow_complex=True)
                self._cache[ckey] = res
                return res
        finally:
            self._stack.pop()
        self._cache[name] = res
        return res

    def _eval(self, text: str, allow_complex: bool = False) -> tuple[float, bool]:
        """Returns (value, carries_unit). allow_complex: the result may be complex (``12-150j ohm``)."""
        if isinstance(text, (int, float)):
            return float(text), False
        text = str(text).strip()
        if not text:
            raise ExprError("Empty expression")
        code, refs, has_unit = _compiled(text, tuple(sorted(self._scale.items())) if self._scale else ())
        names: dict[str, float] = {}
        for name in refs:
            v, u = self._var(name, allow_complex)
            names[name] = v
            has_unit = has_unit or u
        try:
            consts = _CONSTS
            if self._scale:             # the speed of light is a length times a frequency
                c0 = _CONSTS["c0"] * self._scale.get("m", 1.0) * self._scale.get("Hz", 1.0)
                consts = {**_CONSTS, "c0": c0}
            val = eval(code, {"__builtins__": {}}, {**_FUNCS, **consts, **names})
        except ZeroDivisionError as e:
            raise ExprError(f"Division by zero in '{text}'") from e
        except Exception as e:  # noqa: BLE001
            raise ExprError(f"Cannot evaluate '{text}': {e}") from e
        if isinstance(val, bool):
            val = float(val)
        if allow_complex and isinstance(val, complex):
            return (val if val.imag else val.real), has_unit
        if not isinstance(val, (int, float)):
            raise ExprError(f"Expression '{text}' is not a number")
        return float(val), has_unit

    def value(self, text: str) -> float:
        """Raw SI value (no model-unit scaling)."""
        return self._eval(text)[0]

    def complex_value(self, text: str) -> complex | float:
        """Raw SI value that may be complex, such as a reference impedance ``12-150j ohm`` or ``(12-150j)*1ohm``
        (j is the imaginary unit after a number). A real result is returned as the float of ``value``."""
        return self._eval(text, allow_complex=True)[0]

    def dimension(self, text: str) -> dict[str, int] | None:
        """The powers of length and frequency the value of an expression carries, e.g. {"length": 1,
        "freq": 0} for ``w/2 + 1mm`` and all 0 for the ratio ``a/b`` of two lengths. Found by evaluating
        again with the units of one kind scaled: the value then scales with the power of that kind.
        None when that is not a whole power (mixed units, such as ``1mm + 1GHz``) or cannot be told
        (a zero value)."""
        v0 = self._eval(text)[0]
        if v0 == 0 or not math.isfinite(v0):
            return None
        out = {}
        for kind, units, f in self._DIM_KINDS:
            own = self._scale or {}
            other = Evaluator(self.variables, self.model_unit, {**own, **{u: f * own.get(u, 1.0) for u in units}})
            try:
                v1 = other._eval(text)[0]
            except ExprError:
                return None
            if v1 == 0 or not math.isfinite(v1) or (v1 > 0) != (v0 > 0):
                return None
            p = math.log(v1 / v0) / math.log(f)
            if abs(p - round(p)) > 1e-6:
                return None
            out[kind] = int(round(p))
        return out

    def is_ratio(self, text: str) -> bool:
        """True for an expression with units that cancel, such as ``a/b`` with two lengths."""
        if not self._eval(text)[1]:
            return False
        d = self.dimension(text)
        return d is not None and not any(d.values())

    def display(self, text: str) -> str:
        """The value of an expression as the Design Properties show it: lengths in mm, frequencies with
        their unit and ratios of units (``a/b`` of two lengths) without a unit."""
        v, u = self._eval(text)
        if not u:
            return f"{v:.6g}"
        d = self.dimension(text)
        if d is None:
            return f"{v * 1e3:.6g}mm" if abs(v) < 1 else f"{v:.6g}"    # mixed units: as before
        n, fq = d["length"], d["freq"]
        if n and not fq:
            return f"{v / 1e-3 ** n:.6g}mm" + (f"^{n}" if n != 1 else "")
        if fq == 1 and not n:
            return fmt_freq(v)
        return f"{v:.6g}"

    def length(self, text: str) -> float:
        """Length in metres. Unitless values, and ratios whose units cancel, are in model units."""
        v, u = self._eval(text)
        if u and self.is_ratio(text):
            u = False
        return v if u else v * self.unit_scale

    def freq(self, text: str) -> float:
        """Frequency in Hz. Unitless values are in GHz; a length is a wavelength in vacuum (``1550nm``)."""
        w = self.wavelength(text)
        if w is not None:
            return C0 * self.speed / w
        v, u = self._eval(text)
        return v if u else v * 1e9 * (self._scale or {}).get("Hz", 1.0)

    def wavelength(self, text: str) -> float | None:
        """The wavelength in metres when a frequency is given as one (``1550nm``, ``1.55um``), else None."""
        v, u = self._eval(text)
        # no frequency of a model is below 1 Hz, and no wavelength above 1 m is given as a length
        if not u or not 0 < v < 1 or self.dimension(text) != {"length": 1, "freq": 0}:
            return None
        return v

    def angle(self, text: str) -> float:
        """Angle in radians. Unitless values are degrees."""
        v, u = self._eval(text)
        return v if u else math.radians(v)

    def point(self, text: str) -> tuple[float, float, float]:
        parts = split_list(text)
        if len(parts) != 3:
            raise ExprError(f"A point needs three coordinates, got '{text}'")
        return tuple(self.length(p) for p in parts)  # type: ignore[return-value]

    def vector(self, text: str) -> tuple[float, float, float]:
        return self.point(text)

    def points(self, text: str) -> list[tuple[float, float, float]]:
        return [self.point(p) for p in str(text).split(";") if p.strip()]

    def integer(self, text: str) -> int:
        return int(round(self.value(text)))

    def check(self, text: str, allow_complex: bool = False) -> str | None:
        try:
            self._eval(text, allow_complex)
        except ExprError as e:
            return str(e)
        return None


_NAME = re.compile(r"\$?[A-Za-z_][A-Za-z_0-9]*")


def used_variables(variables: dict, text: str) -> dict:
    """The variables (name -> expression) that ``text`` refers to, directly or through the expressions of other
    variables. ``text`` is any text of the model (the JSON of an object's history ...): every word in it that is the
    name of a variable counts, so a unit or a word that happens to be a variable name only adds a dependency, never
    loses one."""
    out: dict = {}
    todo = [text]
    while todo:
        for name in _NAME.findall(str(todo.pop())):
            if name in variables and name not in out:
                out[name] = variables[name]
                todo.append(variables[name])
    return out


def split_list(text: str) -> list[str]:
    """Split a comma separated list while respecting parentheses."""
    out, depth, cur = [], 0, ""
    for ch in str(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


# below the resolution of the geometry: OpenCASCADE's Precision::Confusion with the model built in metres. Picked
# points carry float noise of about 1e-16 m from the display mesh and the camera (#688); below this, OpenCASCADE
# treats two points as the same anyway
RESOLUTION_M = 1e-7
# models of integrated optics are built 1000 times enlarged (solver.scaling): bodies of 90 nm are real there
RESOLUTION_OPTICAL_M = 1e-10
C0 = 299792458.0
OPTICAL_HZ = 1e13           # above it frequencies are shown with their wavelength


def clean_length(value_m: float, unit: str = "mm") -> float:
    """A picked length or coordinate (metres) with float noise below the geometry's resolution set to 0; unit: the
    model unit (a model in nm or um is taken for optics)."""
    return 0.0 if abs(value_m) < (RESOLUTION_OPTICAL_M if unit in ("nm", "um") else RESOLUTION_M) else float(value_m)


def clean_point(p, unit: str = "mm"):
    """A picked point (metres) with every coordinate below the geometry's resolution set to 0 (see clean_length)."""
    import numpy as np
    return np.array([clean_length(float(x), unit) for x in p])


def fmt_length(value_m: float, unit: str = "mm") -> str:
    v = value_m / LENGTH_UNITS[unit]
    return f"{v:.6g}{unit}"


def fmt_optical(value_hz: float) -> str:
    """A frequency with its wavelength in vacuum where optics counts in wavelengths (from 10 THz, 30 um):
    ``193.414THz (1550nm)``, else like fmt_freq."""
    if value_hz < OPTICAL_HZ:
        return fmt_freq(value_hz)
    return f"{fmt_freq(value_hz)} ({C0 / value_hz * 1e9:.6g}nm)"


def freq_text(value_hz: float) -> str:
    """A frequency as the window shows it: ``2.45 GHz``, light (from 10 THz) with its wavelength in vacuum:
    ``193.414 THz (1550 nm)``."""
    if value_hz < OPTICAL_HZ:
        return f"{value_hz / 1e9:.6g} GHz"
    return f"{value_hz / 1e12:.6g} THz ({C0 / value_hz * 1e9:.6g} nm)"


def fmt_freq(value_hz: float) -> str:
    for u in ("THz", "GHz", "MHz", "kHz"):
        if abs(value_hz) >= FREQ_UNITS[u]:
            return f"{value_hz / FREQ_UNITS[u]:.6g}{u}"
    return f"{value_hz:.6g}Hz"
