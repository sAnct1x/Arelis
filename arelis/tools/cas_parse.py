"""AST-gated expression parsing and SymPy setup for the CAS tool."""

from __future__ import annotations

import ast
import re
from typing import Any

_MAX_CHARS = 500
_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)
_UNARYOPS = (ast.UAdd, ast.USub)

# Loaded on first parse. Importing this module must not pull SymPy into a
# cold glass launch — build_tool_registry imports CasTool at startup.
sp: Any = None
parse_expr: Any = None
standard_transformations: Any = None
convert_xor: Any = None
_SAFE_SYMPY: dict[str, Any] | None = None

_ALLOWED_NODES = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.BinOp,
    ast.UnaryOp,
    ast.Call,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
)

_SUPER_POWER = {
    "⁰": "**0",
    "¹": "**1",
    "²": "**2",
    "³": "**3",
    "⁴": "**4",
    "⁵": "**5",
    "⁶": "**6",
    "⁷": "**7",
    "⁸": "**8",
    "⁹": "**9",
}
# OCR often drops the superscript: (a-b)2 from (a-b)².
_PAREN_DIGIT_POWER = re.compile(r"\)([2-9])(?!\d)")

_ODE_PRIME3 = re.compile(r"\b([A-Za-z]\w*)'''(?:\(\s*([A-Za-z]\w*)\s*\))?")
_ODE_PRIME2 = re.compile(r"\b([A-Za-z]\w*)''(?:\(\s*([A-Za-z]\w*)\s*\))?")
_ODE_PRIME1 = re.compile(r"\b([A-Za-z]\w*)'(?![A-Za-z'])(?:\(\s*([A-Za-z]\w*)\s*\))?")


def _normalize_cas_expr(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) >= 4 and text.startswith("$$") and text.endswith("$$"):
        text = text[2:-2].strip()
    elif len(text) >= 2 and text.startswith("$") and text.endswith("$"):
        text = text[1:-1].strip()
    for src, dst in (
        ("\u2212", "-"),
        ("\u2013", "-"),
        ("\u00d7", "*"),
        ("\u00b7", "*"),
        ("\u00f7", "/"),
        ("\u03c0", "pi"),
        ("\u221e", "oo"),
    ):
        text = text.replace(src, dst)
    return text


def _first_arg(kwargs: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        val = kwargs.get(key)
        if val is None:
            continue
        text = str(val).strip()
        if text:
            return text
    return None


def _ensure_sympy() -> None:
    """Import SymPy and fill the locked parse namespace. Idempotent."""
    global sp, parse_expr, standard_transformations, convert_xor, _SAFE_SYMPY
    if _SAFE_SYMPY is not None:
        return
    import sympy as sympy_mod
    from sympy.parsing.sympy_parser import (
        convert_xor as _convert_xor,
    )
    from sympy.parsing.sympy_parser import (
        parse_expr as _parse_expr,
    )
    from sympy.parsing.sympy_parser import (
        standard_transformations as _standard_transformations,
    )

    sp = sympy_mod
    parse_expr = _parse_expr
    standard_transformations = _standard_transformations
    convert_xor = _convert_xor
    # Constructors parse_expr emits after transformations (Symbol('x'), …).
    # Users cannot pass string arguments: the AST gate rejects string constants.
    _SAFE_SYMPY = {
        "Symbol": sp.Symbol,
        "Integer": sp.Integer,
        "Float": sp.Float,
        "Rational": sp.Rational,
        "Pow": sp.Pow,
        "Mul": sp.Mul,
        "Add": sp.Add,
        "Mod": sp.Mod,
        "Tuple": sp.Tuple,
        "sin": sp.sin,
        "cos": sp.cos,
        "tan": sp.tan,
        "asin": sp.asin,
        "acos": sp.acos,
        "atan": sp.atan,
        "sinh": sp.sinh,
        "cosh": sp.cosh,
        "tanh": sp.tanh,
        "exp": sp.exp,
        "log": sp.log,
        "ln": sp.log,
        "sqrt": sp.sqrt,
        "Abs": sp.Abs,
        "abs": sp.Abs,
        "pi": sp.pi,
        "E": sp.E,
        "e": sp.E,
        "I": sp.I,
        "oo": sp.oo,
        "inf": sp.oo,
        "Eq": sp.Eq,
        "diff": sp.diff,
        "Derivative": sp.Derivative,
        "Function": sp.Function,
        "exp_polar": sp.exp,
        "factorial": sp.factorial,
        "gamma": sp.gamma,
        "erf": sp.erf,
        "Heaviside": sp.Heaviside,
        "Min": sp.Min,
        "Max": sp.Max,
        "floor": sp.floor,
        "ceiling": sp.ceiling,
        "factor": sp.factor,
        "expand": sp.expand,
    }


def parse_cas_expr(expression: str) -> Any:
    """Parse a CAS expression after an AST whitelist. Raises ValueError."""
    _ensure_sympy()
    raw = _preprocess(expression)
    try:
        tree = ast.parse(raw, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"invalid expression ({exc.msg})") from exc
    _assert_safe_ast(raw)
    local_dict = dict(_SAFE_SYMPY or {})
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id not in local_dict and not node.func.id.startswith("_"):
                local_dict[node.func.id] = sp.Function(node.func.id)
    return parse_expr(
        raw,
        local_dict=local_dict,
        global_dict={"__builtins__": {}},
        transformations=(*standard_transformations, convert_xor),
        evaluate=True,
    )


def _preprocess(expression: str) -> str:
    text = (expression or "").strip()
    if not text:
        raise ValueError("empty expression")
    if len(text) > _MAX_CHARS:
        raise ValueError("expression too long")
    if any(ord(ch) < 32 and ch not in "\t" for ch in text):
        raise ValueError("control characters are not allowed")
    for glyph, power in _SUPER_POWER.items():
        text = text.replace(glyph, power)
    text = text.replace("^", "**").replace("·", "*")
    text = _PAREN_DIGIT_POWER.sub(r")**\1", text)
    text = _as_ode_primes(text)
    return _as_equation_expr(text)


def _as_ode_primes(text: str) -> str:
    """y'' + y = 0 → Derivative(y(x), x, 2) + y(x) = 0 for dsolve."""
    if "'" not in text:
        return text
    names: set[str] = set()

    def _sub(pattern: re.Pattern[str], n: int, src: str) -> str:
        def repl(match: re.Match[str]) -> str:
            fn = match.group(1)
            var = match.group(2) or "x"
            names.add((fn, var))
            if n == 1:
                return f"Derivative({fn}({var}), {var})"
            return f"Derivative({fn}({var}), {var}, {n})"

        return pattern.sub(repl, src)

    out = _sub(_ODE_PRIME3, 3, text)
    out = _sub(_ODE_PRIME2, 2, out)
    out = _sub(_ODE_PRIME1, 1, out)
    for fn, var in names:
        out = re.sub(rf"\b{re.escape(fn)}\b(?!\s*\()", f"{fn}({var})", out)
    return out


def _as_equation_expr(text: str) -> str:
    """Turn 'lhs = rhs' into Eq((lhs), (rhs)). AST eval cannot parse '='."""
    raw = text.strip()
    if "<=" in raw or ">=" in raw or "!=" in raw:
        return raw
    if "==" in raw:
        if raw.count("==") != 1:
            return raw
        left, right = raw.split("==", 1)
    elif raw.count("=") == 1:
        left, right = raw.split("=", 1)
    else:
        return raw
    left, right = left.strip(), right.strip()
    if not left or not right:
        return raw
    return f"Eq(({left}), ({right}))"


def _assert_safe_ast(expression: str) -> None:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"invalid expression ({exc.msg})") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, complex)) and not isinstance(
                node.value, bool
            ):
                continue
            raise ValueError("only numbers and names are allowed")
        if isinstance(node, ast.Name):
            if node.id.startswith("_") or node.id in {
                "open",
                "eval",
                "exec",
                "compile",
                "getattr",
                "globals",
                "locals",
                "vars",
                "input",
                "help",
                "breakpoint",
                "memoryview",
                "classmethod",
                "staticmethod",
                "property",
                "super",
                "type",
                "object",
                "print",
            }:
                raise ValueError(f"name {node.id!r} is not allowed")
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise ValueError("only simple function calls are allowed")
            if node.keywords:
                raise ValueError("keyword arguments are not allowed")
            continue
        if isinstance(node, ast.BinOp) and isinstance(node.op, _BINOPS):
            continue
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, _UNARYOPS):
            continue
        if type(node) in _ALLOWED_NODES:
            continue
        raise ValueError(f"unsupported syntax: {type(node).__name__}")


def _csv_exprs(raw: str) -> list[Any]:
    parts = [p.strip() for p in (raw or "").split(",") if p.strip()]
    if not parts:
        raise ValueError("expected a comma-separated list")
    return [parse_cas_expr(p) for p in parts]


def _wrt_symbols(wrt: str | None, expr: Any) -> list[Any]:
    if wrt and wrt.strip():
        return _csv_exprs(wrt)
    free = sorted(expr.free_symbols, key=str)
    if not free:
        raise ValueError("no symbols to differentiate")
    return free


def _ode_function(symbol: str | None) -> Any:
    _ensure_sympy()
    name = (symbol or "y").strip() or "y"
    if not name.isidentifier() or name.startswith("_"):
        raise ValueError("dsolve symbol must be a plain name like y")
    return sp.Function(name)(sp.Symbol("x"))
