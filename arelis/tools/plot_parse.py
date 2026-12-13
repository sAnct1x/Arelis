"""Plot argument normalization, inline series/panel parsing, and CAS expression sampling."""

from __future__ import annotations

import ast
import json
import math
import re
from typing import TYPE_CHECKING, Any

from arelis.tools.plot_style import (
    _MAX_INLINE,
    _MAX_SUBPLOTS,
    _SUBPLOT_KINDS,
    _looks_like_chart_out,
    _numpy,
)

if TYPE_CHECKING:
    import numpy as np

_INLINE_SPLIT = re.compile(r"[,;\s]+")

_PLOT_ACTION_ALIASES: dict[str, str] = {
    "hist": "histogram",
    "bars": "bar",
    "curve": "line",
    "function": "line",
    "plot": "line",
    "xy": "scatter",
    "points": "scatter",
    "residual": "residuals",
    "grid": "subplots",
    "multi": "subplots",
}
_PLOT_LOOK_ALIASES: dict[str, str] = {
    "publication": "paper",
    "presentation": "slide",
    "print": "poster",
}
_PLOT_PARAM_ALIASES: tuple[tuple[str, str], ...] = (
    ("file", "path"),
    ("x_label", "xlabel"),
    ("y_label", "ylabel"),
    ("output", "out"),
    ("filename", "out"),
    ("formula", "expr"),
    ("function", "expr"),
)

_MAX_SAMPLES = 5000
_DEFAULT_SAMPLES = 400

# "2pi" is not valid Python, and `parse_cas_expr` runs `ast.parse` before
# SymPy's transformations — which do not include implicit multiplication — so it
# fails on a decimal literal before SymPy ever sees it. Inserting the `*` is
# safe because it cannot create a token that was not already there.
#
# Range endpoints only, deliberately. The expression body stays under exactly
# the rules `cas` enforces, so `2*sin(x)` is written the same way in both tools;
# this is only here because "0 to 2pi" is how the range gets spoken.
#
# The two lookaheads protect scientific notation: without them "1e3" becomes
# "1*e3", which is Euler's number times an unbound symbol, not 1000.
_IMPLICIT_TIMES = re.compile(r"(?<=\d)(?![eE]\d)(?![eE][+-]\d)(?=[a-zA-Z])")

_RANGE_FUNCS = frozenset({"linspace", "arange"})
_RANGE_MODULES = frozenset({"np", "numpy"})
_RANGE_KEYWORDS = frozenset({"start", "stop", "num", "step"})

_KIND_ALIASES = {
    "line": "line",
    "line chart": "line",
    "line plot": "line",
    "plot": "line",
    "scatter": "scatter",
    "scatter plot": "scatter",
    "histogram": "histogram",
    "hist": "histogram",
    "bar": "bar",
    "bar chart": "bar",
}


def _missing_inline(raw: Any) -> bool:
    """True when xs/ys/values/categories was omitted or empty."""
    if raw is None:
        return True
    if isinstance(raw, (list, tuple)):
        return len(raw) == 0
    return not str(raw).strip()


def normalize_plot_args(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize common plot action, look, subplots, and parameter aliases."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    if "subplots" in out:
        stray = out.pop("subplots")
        if _missing_inline(out.get("panels")) and not _missing_inline(stray):
            out["panels"] = stray
    raw_action = out.get("action")
    if isinstance(raw_action, str):
        act_l = raw_action.strip().lower()
        if act_l in _PLOT_ACTION_ALIASES:
            out["action"] = _PLOT_ACTION_ALIASES[act_l]
    raw_look = out.get("look")
    if isinstance(raw_look, str):
        look_l = raw_look.strip().lower()
        if look_l in _PLOT_LOOK_ALIASES:
            out["look"] = _PLOT_LOOK_ALIASES[look_l]
    for alias, target in _PLOT_PARAM_ALIASES:
        if alias in out:
            val = out.pop(alias)
            if _missing_inline(out.get(target)) and not _missing_inline(val):
                out[target] = val
    return out


def _inline_pair(
    kwargs: dict[str, Any],
    *,
    primary: str,
    alias: str,
) -> Any:
    """Inline series: primary (xs/ys) wins over alias (x/y) when both are set."""
    value = kwargs.get(primary)
    if not _missing_inline(value):
        return value
    return kwargs.get(alias)


def _inline_parts(raw: Any, *, name: str, kind: str = "number") -> list[str]:
    """Split an inline series the way the 9B actually writes it.

    Accepts a real list/tuple from native tool calling, a JSON array string,
    Python-ish ``[1, 4, 9]`` / ``(1, 4, 9)``, or the documented comma list.
    Truncation with ``…`` / ``...`` stays refused, inventing the missing
    values is exactly what this tool exists to prevent.
    """
    if isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw if str(p).strip() != ""]
    else:
        text = str(raw if raw is not None else "").strip()
        if not text:
            parts = []
        else:
            if "…" in text or "..." in text:
                raise ValueError(
                    f"{name} is truncated. Pass every {kind}, or a CSV via "
                    "path=. Do not use … or ..."
                )
            parsed: Any = None
            if len(text) >= 2 and text[0] in "[(" and text[-1] in "])":
                candidate = text
                if text[0] == "(" and text[-1] == ")":
                    candidate = f"[{text[1:-1]}]"
                try:
                    parsed = json.loads(candidate)
                except json.JSONDecodeError:
                    parsed = None
            if isinstance(parsed, list):
                parts = [str(p).strip() for p in parsed if str(p).strip() != ""]
            elif len(text) >= 2 and text[0] in "[(" and text[-1] in "])":
                # Trailing commas and similar — strip the wrapper, split CSV.
                parts = [p for p in _INLINE_SPLIT.split(text[1:-1]) if p]
            else:
                parts = [p for p in _INLINE_SPLIT.split(text) if p]
    if not parts:
        raise ValueError(f"Missing {name}.")
    unit = "points" if kind == "number" else "labels"
    if len(parts) > _MAX_INLINE:
        raise ValueError(f"{name} is too long (max {_MAX_INLINE} {unit}).")
    return parts


def _parse_numbers(raw: Any, *, name: str) -> np.ndarray:
    if _as_nested_lists(raw) is not None:
        raise ValueError(
            f"{name} is a list of lists. Send one list like {name}=\"1,2,3\", "
            "or use action subplots with one list per panel."
        )
    np = _numpy()
    parts = _inline_parts(raw, name=name, kind="number")
    try:
        values = np.array([float(p) for p in parts], dtype=float)
    except ValueError as exc:
        preview = ",".join(parts[:4])
        if len(preview) > 48:
            preview = preview[:45] + "..."
        raise ValueError(
            f'{name} is not numbers (got {preview!r}). '
            f'Use {name}="1,2,3", or expr="sin(x), cos(x)" with xmin=0, xmax=2*pi.'
        ) from exc
    if np.isnan(values).any():
        raise ValueError(
            f'{name} contained a non-number. Use {name}="1,2,3" (or a {name} list).'
        )
    return values


def _parse_labels(raw: Any, *, name: str) -> list[str]:
    # Same shapes as numbers: list, JSON array, [a,b], or comma-separated.
    return _inline_parts(raw, name=name, kind="label")


def _parse_bins(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        bins = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("bins must be a positive integer.") from exc
    if bins < 1:
        raise ValueError("bins must be at least 1.")
    return min(bins, 200)


def _literal_structure(text: str) -> Any:
    """A JSON or Python list/dict, or None when the text is a plain series."""
    if not text or text[0] not in "[{(":
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, TypeError):
        return None


def _as_nested_lists(raw: Any) -> list[Any] | None:
    """A list of lists, including a JSON or Python string of that shape."""
    if isinstance(raw, (list, tuple)):
        if raw and all(isinstance(part, (list, tuple)) for part in raw):
            return [list(part) for part in raw]
        return None
    if not isinstance(raw, str):
        return None
    parsed = _literal_structure(raw.strip())
    if (
        isinstance(parsed, (list, tuple))
        and parsed
        and all(isinstance(part, (list, tuple)) for part in parsed)
    ):
        return [list(part) for part in parsed]
    return None


def _semicolon_series(raw: Any) -> list[str] | None:
    """'1,2,3;4,5,6' is two series. '1;2;3' stays one series."""
    if not isinstance(raw, str) or ";" not in raw:
        return None
    parts = [part.strip() for part in raw.split(";") if part.strip()]
    if len(parts) < 2 or not all("," in part for part in parts):
        return None
    return parts


def _clean_kind(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    text = text.strip("[]()\"'` ")
    text = " ".join(text.split())
    return _KIND_ALIASES.get(text, text)


def _coerce_panel_items(raw: Any) -> list[Any]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return list(raw)
    text = str(raw).strip()
    if not text:
        return []
    parsed = _literal_structure(text)
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, (list, tuple)):
        return list(parsed)
    return [part.strip() for part in text.split(",") if part.strip()]


def _check_panel_kinds(kinds: list[str]) -> None:
    if any(not kind for kind in kinds):
        raise ValueError(
            "subplots needs a kind on every panel: line, scatter, histogram, or bar."
        )
    if len(kinds) < 2:
        raise ValueError("subplots needs at least two panels, e.g. line,histogram.")
    if len(kinds) > _MAX_SUBPLOTS:
        raise ValueError(f"At most {_MAX_SUBPLOTS} panels.")
    bad = [kind for kind in kinds if kind not in _SUBPLOT_KINDS]
    if bad:
        allowed = ", ".join(sorted(_SUBPLOT_KINDS))
        raise ValueError(f"Unknown panel kind(s): {', '.join(bad)}. Use: {allowed}.")


def _read_panels(raw: Any) -> tuple[list[str], list[dict[str, Any]] | None]:
    items = _coerce_panel_items(raw)
    if not items:
        raise ValueError(
            "subplots needs panels= with two or more kinds, e.g. line,histogram."
        )
    if any(isinstance(item, dict) for item in items):
        specs: list[dict[str, Any]] = []
        kinds: list[str] = []
        for item in items:
            if isinstance(item, dict):
                kind = _clean_kind(
                    item.get("kind")
                    or item.get("type")
                    or item.get("action")
                    or item.get("chart")
                    or ""
                )
                spec = dict(item)
                spec["kind"] = kind
            else:
                kind = _clean_kind(item)
                spec = {"kind": kind}
            specs.append(spec)
            kinds.append(kind)
        _check_panel_kinds(kinds)
        return kinds, specs
    kinds = [_clean_kind(item) for item in items]
    _check_panel_kinds(kinds)
    return kinds, None


def _parse_panels(raw: Any) -> list[str]:
    kinds, _specs = _read_panels(raw)
    return kinds


def plot_range_value(raw: str, *, name: str) -> float:
    """A range endpoint, written the way the ask writes it: 2pi, pi/2, -1, 1e3.

    Demanding 6.283185 for "0 to 2pi" would push the rounding onto the model,
    which is where wrong numbers come from. Parsed through the same hardened
    CAS front door as the expression itself, so "pi" costs nothing in safety.
    """
    text = str(raw).strip()
    if not text:
        raise ValueError(f"Missing {name}.")
    text = _IMPLICIT_TIMES.sub("*", text)
    from arelis.tools.cas import parse_cas_expr

    try:
        value = float(parse_cas_expr(text).evalf())
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"{name} is not a number: {text!r} ({exc})") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {text!r}.")
    return value


def _range_func_name(func: ast.AST) -> str | None:
    """linspace / arange, or np.linspace / numpy.arange. Nothing else."""
    if isinstance(func, ast.Name):
        ident = func.id.lower()
        return ident if ident in _RANGE_FUNCS else None
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if func.value.id.lower() not in _RANGE_MODULES:
            return None
        ident = func.attr.lower()
        return ident if ident in _RANGE_FUNCS else None
    return None


def _range_arg_value(node: ast.AST, *, name: str) -> float:
    text = ast.unparse(node).strip()
    if not text:
        raise ValueError(f"Missing {name} in the range call.")
    return plot_range_value(text, name=name)


def parse_range_call(raw: Any, *, name: str = "xs") -> Any | None:
    """linspace(a, b, n) or arange(a, b, step), with pi / 2*pi.

    None when this is not that call. ValueError when it is, but the args
    are not a cheap numeric range. AST whitelist plus plot_range_value;
    no eval.
    """
    if isinstance(raw, (list, tuple)) and len(raw) == 1:
        raw = raw[0]
    if not isinstance(raw, str):
        return None
    text = _IMPLICIT_TIMES.sub("*", raw.strip())
    if not text:
        return None
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return None
    node = tree.body
    if not isinstance(node, ast.Call):
        return None
    kind = _range_func_name(node.func)
    if kind is None:
        return None
    if any(isinstance(arg, ast.Starred) for arg in node.args):
        raise ValueError(
            f'{name} range call cannot unpack arguments. '
            f'Example: {name}="linspace(0, 2*pi, 100)".'
        )
    if any(kw.arg is None for kw in node.keywords):
        raise ValueError(
            f'{name} range call cannot take **kwargs. '
            f'Example: {name}="linspace(0, 2*pi, 100)".'
        )
    extra = [kw.arg for kw in node.keywords if kw.arg not in _RANGE_KEYWORDS]
    if extra:
        raise ValueError(
            f"{name} {kind} does not take {extra[0]}. "
            f'Example: {name}="linspace(0, 2*pi, 100)".'
        )
    pos = [_range_arg_value(arg, name=name) for arg in node.args]
    kw = {
        str(kw.arg): _range_arg_value(kw.value, name=name)
        for kw in node.keywords
        if kw.arg
    }
    np = _numpy()
    if kind == "linspace":
        if len(pos) > 3:
            raise ValueError(
                f'{name} linspace takes start, stop, n. '
                f'Example: {name}="linspace(0, 2*pi, 100)".'
            )
        lo = pos[0] if len(pos) > 0 else kw.get("start")
        hi = pos[1] if len(pos) > 1 else kw.get("stop")
        num_raw = pos[2] if len(pos) > 2 else kw.get("num", float(_DEFAULT_SAMPLES))
        if lo is None or hi is None or num_raw is None:
            raise ValueError(
                f'{name} linspace needs start and stop. '
                f'Example: {name}="linspace(0, 2*pi, 100)".'
            )
        count = round(float(num_raw))
        if count < 2:
            raise ValueError(f"{name} linspace needs at least 2 points.")
        if count > _MAX_SAMPLES:
            raise ValueError(
                f"{name} linspace asked for {count} points "
                f"(max {_MAX_SAMPLES}). Example: {name}=\"linspace(0, 2*pi, 400)\"."
            )
        return np.linspace(float(lo), float(hi), count)
    if len(pos) > 3:
        raise ValueError(
            f'{name} arange takes start, stop, step. '
            f'Example: {name}="arange(0, 2*pi, 0.1)".'
        )
    start: float | None
    stop: float | None
    step: float | None
    if len(pos) == 1:
        start, stop, step = 0.0, pos[0], kw.get("step", 1.0)
    elif len(pos) == 2:
        start, stop, step = pos[0], pos[1], kw.get("step", 1.0)
    elif len(pos) == 3:
        start, stop, step = pos[0], pos[1], pos[2]
    else:
        start = kw.get("start", 0.0)
        stop = kw.get("stop")
        step = kw.get("step", 1.0)
    if stop is None or step is None or start is None:
        raise ValueError(
            f'{name} arange needs stop. Example: {name}="arange(0, 2*pi, 0.1)".'
        )
    step_f = float(step)
    if step_f == 0.0 or not math.isfinite(step_f):
        raise ValueError(f"{name} arange step must be a non-zero finite number.")
    start_f = float(start)
    stop_f = float(stop)
    span = stop_f - start_f
    if math.isfinite(span) and ((span > 0 and step_f > 0) or (span < 0 and step_f < 0)):
        est = abs(span / step_f)
        if not math.isfinite(est) or est > _MAX_SAMPLES:
            shown = int(est) if math.isfinite(est) and est < 1e12 else _MAX_SAMPLES + 1
            raise ValueError(
                f"{name} arange would make {shown} points "
                f"(max {_MAX_SAMPLES}). Example: {name}=\"arange(0, 2*pi, 0.1)\"."
            )
    values = np.arange(start_f, stop_f, step_f, dtype=float)
    if values.size > _MAX_SAMPLES:
        raise ValueError(
            f"{name} arange would make {values.size} points "
            f"(max {_MAX_SAMPLES}). Example: {name}=\"arange(0, 2*pi, 0.1)\"."
        )
    if values.size < 2:
        raise ValueError(f"{name} arange needs at least 2 points.")
    return values


def _looks_like_formulas(raw: Any) -> bool:
    """True when every piece is a named expression, not a float list."""
    pieces = _split_plot_expressions(raw)
    if not pieces:
        return False
    for piece in pieces:
        try:
            float(piece)
        except ValueError:
            if not re.search(r"[A-Za-z]", piece):
                return False
            continue
        return False
    return True


def _promote_range_args(kwargs: dict[str, Any]) -> dict[str, Any]:
    """9B sends xs=linspace(...) and ys=sin(x), cos(x) instead of expr."""
    path_str = str(kwargs.get("path") or "").strip()
    if path_str and not _looks_like_chart_out(path_str):
        return kwargs
    action = str(kwargs.get("action") or "line").strip().lower()
    if action not in {"line", "scatter", "residuals", "subplots"}:
        return kwargs
    if _split_plot_expressions(kwargs.get("expr")):
        return kwargs
    xs = _inline_pair(kwargs, primary="xs", alias="x")
    ys = _inline_pair(kwargs, primary="ys", alias="y")
    if not _looks_like_formulas(ys):
        return kwargs
    ranged = parse_range_call(xs, name="xs")
    out = dict(kwargs)
    if ranged is not None:
        if _missing_bound(out.get("xmin")):
            out["xmin"] = float(ranged[0])
        if _missing_bound(out.get("xmax")):
            out["xmax"] = float(ranged[-1])
        if not out.get("samples"):
            out["samples"] = int(ranged.size)
    elif _missing_bound(out.get("xmin")) or _missing_bound(out.get("xmax")):
        return kwargs
    out["expr"] = ys
    out.pop("xs", None)
    out.pop("ys", None)
    if parse_range_call(out.get("x"), name="x") is not None:
        out.pop("x", None)
    if _looks_like_formulas(out.get("y")):
        out.pop("y", None)
    return out


def _split_top_level_commas(text: str) -> list[str]:
    """Commas outside (), [], {}, and quotes. atan2(y, x) stays one piece."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\":
                if i + 1 < len(text):
                    buf.append(text[i + 1])
                    i += 2
                    continue
            elif ch == quote:
                quote = ""
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            if depth:
                depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            piece = "".join(buf).strip()
            if piece:
                parts.append(piece)
            buf = []
        else:
            buf.append(ch)
        i += 1
    piece = "".join(buf).strip()
    if piece:
        parts.append(piece)
    return parts


def _unwrap_parens(text: str) -> str | None:
    """The inside of a wrapping (...) pair, or None when the parens are not a wrapper."""
    if len(text) < 2 or text[0] != "(" or text[-1] != ")":
        return None
    depth = 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                if i != len(text) - 1:
                    return None
                return text[1:-1].strip()
    return None


def _expression_pieces(text: str) -> list[str]:
    parsed = _literal_structure(text)
    if isinstance(parsed, (list, tuple)) and parsed and all(
        isinstance(part, (str, int, float)) and not isinstance(part, bool) for part in parsed
    ):
        return [str(part).strip() for part in parsed if str(part).strip()]
    inner = _unwrap_parens(text)
    if inner is not None:
        inner_parts = _split_top_level_commas(inner)
        if len(inner_parts) > 1:
            return inner_parts
    return _split_top_level_commas(text)


def _split_plot_expressions(raw: Any) -> list[str]:
    """One expression, or several the model joined with a comma or a tuple.

    Each piece is still parsed by parse_cas_expr. This only separates them.
    """
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, (list, tuple)):
                parts.extend(_split_plot_expressions(item))
            else:
                one = str(item).strip()
                if one:
                    parts.append(one)
        return parts
    text = str(raw).strip()
    if not text:
        return []
    return _expression_pieces(text) or [text]


def _missing_bound(raw: Any) -> bool:
    if raw is None:
        return True
    if isinstance(raw, str):
        return not raw.strip()
    if isinstance(raw, (list, tuple)):
        return len(raw) == 0
    return False


def _bound_pair(raw: Any) -> tuple[Any, Any] | None:
    """xmin='(0, 10)' or xmin='0, 10' names both ends. A single endpoint stays None."""
    if isinstance(raw, (list, tuple)):
        if len(raw) == 2:
            return raw[0], raw[1]
        return None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    parsed = _literal_structure(text)
    if isinstance(parsed, (list, tuple)) and len(parsed) == 2:
        return parsed[0], parsed[1]
    pieces = _split_top_level_commas(_unwrap_parens(text) or text)
    if len(pieces) == 2:
        return pieces[0], pieces[1]
    return None


def _plot_bounds(xmin: Any, xmax: Any) -> tuple[float, float]:
    """lo, hi. One key may hold both ends; two single endpoints stay as they were."""
    left = _bound_pair(xmin)
    right = _bound_pair(xmax)
    if left is not None and (_missing_bound(xmax) or right is not None):
        lo_raw, hi_raw = left
    elif right is not None and _missing_bound(xmin):
        lo_raw, hi_raw = right
    else:
        lo_raw = "" if xmin is None else xmin
        hi_raw = "" if xmax is None else xmax
    return (
        plot_range_value(lo_raw, name="xmin"),
        plot_range_value(hi_raw, name="xmax"),
    )


def sample_expression(
    expr: str,
    *,
    var: str = "x",
    lo: float,
    hi: float,
    samples: int = _DEFAULT_SAMPLES,
) -> tuple[np.ndarray, np.ndarray]:
    """Evaluate a one-variable expression across [lo, hi] into plottable arrays.

    `parse_cas_expr` does the parsing on purpose, it whitelists an AST and then
    parses into a locked namespace with empty builtins. Nothing here may reach
    `eval` or bare `sympify`: this field is reachable from any turn, so a hole
    in it is remote code execution behind a chart request.
    """
    from arelis.tools.cas import parse_cas_expr

    np = _numpy()
    text = str(expr or "").strip()
    if not text:
        raise ValueError("Missing expr.")
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        raise ValueError(f"Need xmin < xmax, got xmin={lo} and xmax={hi}.")
    parsed = parse_cas_expr(text)

    import sympy as sp

    symbol = sp.Symbol(str(var or "x").strip() or "x")
    free = {s for s in parsed.free_symbols if s.name != symbol.name}
    if free:
        names = ", ".join(sorted(s.name for s in free))
        raise ValueError(
            f"plot draws one variable against {symbol.name}; {names} "
            f"{'is' if len(free) == 1 else 'are'} unbound. "
            "Give a single-variable expression, or pass xs/ys."
        )
    count = max(2, min(int(samples or _DEFAULT_SAMPLES), _MAX_SAMPLES))
    xs = np.linspace(lo, hi, count)
    fn = sp.lambdify(symbol, parsed, modules=["numpy"])
    with np.errstate(all="ignore"):
        try:
            raw = fn(xs)
        except Exception as exc:
            raise ValueError(f"Could not evaluate {text!r}: {exc}") from exc
        # A constant expression lambdifies to a scalar, not an array.
        ys = np.broadcast_to(np.asarray(raw, dtype=float), xs.shape).astype(float)
        # Complex results (sqrt of a negative) are not plottable on a real axis;
        # asarray(dtype=float) would raise, so they arrive here as nan instead.
        ys = np.where(np.isfinite(ys), ys, np.nan)
    mask = np.isfinite(ys)
    if not mask.any():
        raise ValueError(f"{text!r} has no finite values between {lo} and {hi}, check the range.")
    return xs[mask], ys[mask]
