"""Symbolic SymPy computation and result packing for the CAS tool."""

from __future__ import annotations

from typing import Any

import arelis.tools.cas_parse as cas_parse
from arelis.tools.cas_parse import (
    _csv_exprs,
    _ensure_sympy,
    _ode_function,
    _wrt_symbols,
    parse_cas_expr,
)


class _CasResult:
    __slots__ = ("ascii", "latex", "text", "unevaluated")

    def __init__(
        self,
        text: str,
        *,
        ascii: str = "",
        latex: str = "",
        unevaluated: bool = False,
    ) -> None:
        self.text = text
        self.ascii = ascii or text
        self.latex = latex
        self.unevaluated = unevaluated


def _pack_result(obj: Any, *, unevaluated: bool = False) -> _CasResult:
    """Ascii + unicode pretty + latex so the chat bubble is not a rewrite."""
    sp = cas_parse.sp
    ascii_text = str(obj)
    pretty = ascii_text
    latex = ascii_text
    try:
        pretty = str(sp.pretty(obj, use_unicode=True))
    except Exception:
        pass
    try:
        latex = str(sp.latex(obj))
    except Exception:
        pass
    lines = [ascii_text]
    if pretty.strip() and pretty.strip() != ascii_text.strip():
        lines.extend(["", "pretty:", pretty])
    if latex.strip() and latex.strip() != ascii_text.strip():
        lines.extend(["", f"latex: {latex}"])
    return _CasResult(
        "\n".join(lines),
        ascii=ascii_text,
        latex=latex,
        unevaluated=unevaluated,
    )


def _compute_to_queue(
    queue: Any,
    action: str,
    expr: str,
    wrt: str | None,
    symbol: str | None,
    lo: str | None,
    hi: str | None,
    n: int | None,
    at: str | None = None,
) -> None:
    try:
        result = _compute(
            action, expr, wrt=wrt, symbol=symbol, lo=lo, hi=hi, n=n, at=at
        )
        queue.put(("ok", result.ascii, result.latex, result.text, result.unevaluated))
    except Exception as exc:
        queue.put(("err", type(exc).__name__, str(exc)))


def _identify_definite(
    expr: str,
    *,
    wrt: str | None,
    lo: str | None,
    hi: str | None,
) -> _CasResult | None:
    """High-precision quadrature + nsimplify. None if it does not lock."""
    try:
        parsed = parse_cas_expr(expr)
        var = parse_cas_expr(wrt or "x")
        lower = parse_cas_expr(lo or "0")
        upper = parse_cas_expr(hi or "1")
    except Exception:
        return None
    hit = _identify_parsed_definite(parsed, var, lower, upper)
    if hit is None:
        return None
    return _pack_result(hit)


def _n_definite(func: Any, var: Any, lower: Any, upper: Any) -> Any:
    """40-digit Integral; split 0→∞ when an endpoint blows up (ln x at 0)."""
    sp = cas_parse.sp
    try:
        numeric = _collapse_erf(sp.N(sp.Integral(func, (var, lower, upper)), 40))
    except Exception:
        numeric = None
    if numeric is not None and getattr(numeric, "is_finite", False):
        return numeric
    try:
        if lower == 0 and upper == sp.oo:
            left = _collapse_erf(
                sp.N(sp.Integral(func, (var, sp.exp(-20), 1)), 40)
            )
            right = _collapse_erf(
                sp.N(sp.Integral(func, (var, 1, sp.exp(20))), 40)
            )
            if (
                left is not None
                and right is not None
                and getattr(left, "is_finite", False)
                and getattr(right, "is_finite", False)
            ):
                return left + right
    except Exception:
        return None
    return None


def _identify_parsed_definite(func: Any, var: Any, lower: Any, upper: Any) -> Any:
    """Return a closed form if a 40-digit numeric matches known constants."""
    _ensure_sympy()
    sp = cas_parse.sp
    numeric = _n_definite(func, var, lower, upper)
    if numeric is None or not getattr(numeric, "is_finite", False):
        return None
    try:
        if abs(float(sp.N(sp.im(numeric)))) > 1e-18:
            return None
    except Exception:
        return None
    # Keep the 40-digit Float. complex() would drop to 53-bit and
    # nsimplify then invents a huge rational.
    target = sp.re(numeric) if numeric.is_real is False else numeric
    constants = [
        sp.pi,
        sp.E,
        sp.log(2),
        sp.log(3),
        sp.log(5),
        sp.Catalan,
        sp.sqrt(2),
        sp.sqrt(3),
        sp.GoldenRatio,
    ]
    try:
        guess = sp.nsimplify(target, constants=constants, tolerance=1e-28)
    except Exception:
        return None
    if guess is None or guess.has(sp.Float):
        return None
    if guess.is_rational:
        try:
            if abs(int(sp.numer(sp.together(guess)))) > 10**8:
                return None
        except Exception:
            return None
    try:
        err = abs(complex(sp.N(guess - target, 25)))
    except Exception:
        return None
    if err > 1e-25:
        return None
    return sp.simplify(guess)


def _as_factorial(expr: Any) -> Any | None:
    """-50! instead of a 65-digit blob (or that blob factored as odd*2^k)."""
    sp = cas_parse.sp
    try:
        if not expr.is_number or not expr.is_integer:
            return None
        n = int(sp.Integer(expr))
        sign = -1 if n < 0 else 1
        absn = abs(n)
        fact = 1
        for k in range(1, 201):
            fact *= k
            if fact == absn:
                term = sp.factorial(k, evaluate=False)
                return term if sign > 0 else sp.Mul(-1, term, evaluate=False)
            if fact > absn:
                return None
    except Exception:
        return None
    return None


def _factor_pow2(expr: Any) -> Any:
    """9900*2**98 instead of a 34-digit blob."""
    sp = cas_parse.sp
    try:
        if not expr.is_number or not expr.is_integer:
            return expr
        n = sp.Integer(expr)
        exp = 0
        while n.is_even:
            n = n // 2
            exp += 1
        if exp < 8:
            return expr
        return sp.Mul(n, sp.Pow(2, exp, evaluate=False), evaluate=False)
    except Exception:
        return expr


def _as_exp(expr: Any) -> Any:
    """E**u → exp(u) so diff does not emit log(E)."""
    sp = cas_parse.sp
    return expr.replace(
        lambda e: bool(getattr(e, "is_Pow", False) and e.base == sp.E),
        lambda e: sp.exp(e.exp),
    )


def _collapse_erf(expr: Any) -> Any:
    """erf(∞)=1 so ∫ e^{-x²} dx over the line is √π, not √π·erf(∞)."""
    sp = cas_parse.sp
    try:
        return expr.subs({sp.erf(sp.oo): 1, sp.erf(-sp.oo): -1})
    except Exception:
        return expr


def _compute(
    action: str,
    expr: str,
    *,
    wrt: str | None,
    symbol: str | None,
    lo: str | None,
    hi: str | None,
    n: int | None = None,
    at: str | None = None,
    direction: str | None = None,
) -> _CasResult:
    parsed = _as_exp(parse_cas_expr(expr))
    sp = cas_parse.sp
    if action == "simplify":
        # The 9B writes factor(...) inside simplify. simplify() would
        # expand that product back to the polynomial.
        if expr.strip().lower().startswith("factor("):
            return _pack_result(parsed)
        return _pack_result(sp.simplify(parsed))
    if action == "factor":
        return _pack_result(sp.factor(parsed))
    if action == "expand":
        return _pack_result(sp.expand(parsed))
    if action == "diff":
        var = parse_cas_expr(wrt or "x")
        times = 1 if n is None else int(n)
        if times < 1 or times > 200:
            raise ValueError("n must be 1–200")
        out = sp.simplify(sp.diff(parsed, var, times))
        if at is not None:
            out = sp.simplify(out.subs(var, parse_cas_expr(at)))
            fact = _as_factorial(out)
            out = fact if fact is not None else _factor_pow2(out)
        return _pack_result(out)
    if action == "solve":
        unknown = parse_cas_expr(symbol or "x")
        solutions = sp.solve(parsed, unknown)
        return _pack_result(solutions)
    if action == "dsolve":
        func = _ode_function(symbol)
        solved = sp.dsolve(parsed, func)
        text = str(solved)
        if "dsolve" in text.lower() and "Eq" not in text:
            return _pack_result(solved, unevaluated=True)
        return _pack_result(solved)
    if action == "limit":
        var = parse_cas_expr(wrt or "x")
        point = parse_cas_expr(at if at is not None else (hi or lo or "0"))
        return _pack_result(sp.limit(parsed, var, point))
    if action == "series":
        var = parse_cas_expr(wrt or "x")
        point = parse_cas_expr(at or "0")
        times = 6 if n is None else int(n)
        if times < 1 or times > 20:
            raise ValueError("n must be 1–20")
        out = parsed.series(var, point, times)
        try:
            out = out.removeO()
        except Exception:
            pass
        return _pack_result(sp.simplify(out))
    if action == "sum":
        var = parse_cas_expr(wrt or symbol or "n")
        lower = parse_cas_expr(lo or "1")
        upper = parse_cas_expr(hi or "oo")
        out = sp.summation(parsed, (var, lower, upper))
        if out.has(sp.Sum):
            return _pack_result(out, unevaluated=True)
        return _pack_result(sp.simplify(out))
    if action in {"gradient", "directional"}:
        vars_ = _wrt_symbols(wrt, parsed)
        grad = [sp.simplify(sp.diff(parsed, v)) for v in vars_]
        if at is not None:
            pts = _csv_exprs(at)
            if len(pts) != len(vars_):
                raise ValueError("at= needs one value per variable")
            subs = dict(zip(vars_, pts, strict=True))
            grad = [sp.simplify(g.subs(subs)) for g in grad]
        if action == "gradient":
            return _pack_result(sp.Matrix(grad))
        vec = _csv_exprs(direction or "")
        if len(vec) != len(vars_):
            raise ValueError("dir= needs one component per variable")
        mat = sp.Matrix(vec)
        norm = sp.sqrt(sum(c**2 for c in mat))
        if norm == 0:
            raise ValueError("direction vector is zero")
        unit = mat / norm
        out = sp.simplify(sp.Matrix(grad).dot(unit))
        return _pack_result(out)
    var = parse_cas_expr(wrt or "x")
    times = 1 if n is None else int(n)
    if times < 1 or times > 4:
        raise ValueError("n must be 1–4")
    if lo is not None or hi is not None:
        if times != 1:
            raise ValueError("definite integrals do not take n>1")
        lower = parse_cas_expr(lo or "0")
        upper = parse_cas_expr(hi or "1")
        identified = _identify_parsed_definite(parsed, var, lower, upper)
        if identified is not None:
            return _pack_result(identified)
        out = _collapse_erf(sp.integrate(parsed, (var, lower, upper)))
        out = sp.simplify(out)
    else:
        out = parsed
        for _ in range(times):
            out = sp.integrate(out, var)
        out = sp.simplify(out)
    if isinstance(out, sp.Integral) or out.has(sp.Integral):
        return _pack_result(out, unevaluated=True)
    return _pack_result(out)
