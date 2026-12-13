"""Symbolic algebra, deterministic CAS so the model does not recite integrals.

SymPy's parse_expr uses eval. evaluate=False is not a sandbox. This tool
whitelists an AST first, then parses into a locked namespace with empty
builtins, then runs the named action under a timeout.

That last clause was aspirational until 2026-09-17. integrate, dsolve and sum
were bounded by a child process that can be killed; every other action ran
unbounded on the calling thread, and a degree-40 solve or a nested simplify
would spin a core with the glass unable to answer and Stop unable to help.
series joined the child later: its expand sits inside integer gcd, which an
in-process interrupt cannot land in, and walking away from that thread pins the
whole process. A quadratic still stays in-process. See `_run_bounded`.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import multiprocessing
import sys
import threading
from typing import Any

from arelis.tools.base import ToolResult
from arelis.tools.cas_compute import (
    _as_exp,
    _as_factorial,
    _CasResult,
    _collapse_erf,
    _compute,
    _compute_to_queue,
    _factor_pow2,
    _identify_definite,
    _identify_parsed_definite,
    _n_definite,
    _pack_result,
)
from arelis.tools.cas_parse import (
    _ALLOWED_NODES,
    _BINOPS,
    _MAX_CHARS,
    _ODE_PRIME1,
    _ODE_PRIME2,
    _ODE_PRIME3,
    _PAREN_DIGIT_POWER,
    _SUPER_POWER,
    _UNARYOPS,
    _as_equation_expr,
    _as_ode_primes,
    _assert_safe_ast,
    _csv_exprs,
    _ensure_sympy,
    _first_arg,
    _normalize_cas_expr,
    _ode_function,
    _preprocess,
    _wrt_symbols,
    parse_cas_expr,
)

_TIMEOUT_S = 8.0
# Extra wall-clock the future waits past the tracer's own deadline, for the
# case where SymPy is stuck inside one long C call and no call event fires.
_TIMEOUT_GRACE_S = 2.0
_ACTIONS = frozenset(
    {
        "integrate",
        "diff",
        "simplify",
        "solve",
        "dsolve",
        "limit",
        "series",
        "sum",
        "gradient",
        "directional",
        "factor",
        "expand",
    }
)
_CAS_ACTION_ALIASES: dict[str, str] = {
    "differentiate": "diff",
    "derivative": "diff",
    "d": "diff",
    "integral": "integrate",
    "antiderivative": "integrate",
    "roots": "solve",
    "equation": "solve",
    "ode": "dsolve",
    "taylor": "series",
    "maclaurin": "series",
    "summation": "sum",
    "grad": "gradient",
    "dir_deriv": "directional",
    "directional_derivative": "directional",
}
# These can sit inside one C call the thread tracer never gets to interrupt:
# integrate(), or math.gcd on a series coefficient. shutdown(wait=False)
# then leaves that thread holding the interpreter, and a later import looks
# hung. Solve/diff stay in-process so a quadratic is not a spawn.
_SPAWN_ACTIONS = frozenset({"integrate", "dsolve", "sum", "series"})

__all__ = [
    "_ACTIONS",
    "_ALLOWED_NODES",
    "_BINOPS",
    "_CAS_ACTION_ALIASES",
    "_MAX_CHARS",
    "_ODE_PRIME1",
    "_ODE_PRIME2",
    "_ODE_PRIME3",
    "_PAREN_DIGIT_POWER",
    "_SPAWN_ACTIONS",
    "_SUPER_POWER",
    "_TIMEOUT_GRACE_S",
    "_TIMEOUT_S",
    "_UNARYOPS",
    "CasTool",
    "_CasDeadline",
    "_CasResult",
    "_as_equation_expr",
    "_as_exp",
    "_as_factorial",
    "_as_ode_primes",
    "_assert_safe_ast",
    "_boot_untraced_worker",
    "_collapse_erf",
    "_compute",
    "_compute_to_queue",
    "_csv_exprs",
    "_ensure_sympy",
    "_factor_pow2",
    "_first_arg",
    "_identify_definite",
    "_identify_parsed_definite",
    "_interrupt_worker",
    "_n_definite",
    "_normalize_cas_expr",
    "_ode_function",
    "_pack_result",
    "_preprocess",
    "_run_bounded",
    "_run_in_process",
    "_run_timed",
    "_spawn_join_timeout",
    "_wrt_symbols",
    "parse_cas_expr",
]


class CasTool:
    name = "cas"
    description = (
        "Deterministic computer algebra (SymPy). Actions: integrate, diff, "
        "simplify, solve, dsolve, limit, series, sum, gradient, directional, "
        "factor, expand. "
        "Pass a plain expression like 'x**2 * sin(x)' (use ** for powers). "
        "For solve, an equation is fine: '-4*x + 7 = 15'. "
        "gradient/directional take wrt='x,y,z', at='1,-1,2', dir='1,2,-2'. "
        "Result includes ascii, a unicode pretty form, and a latex: line"
        "quote that latex inside $$ $$; do not rewrite it. "
        "This is the CAS, do not use calculator for integrals, derivatives, "
        "or symbolic algebra, and do not recite a closed form from memory. "
        "A timeout or an unevaluated Integral is not a proof none exists"
        "do not invent a decimal or claim there is no closed form."
    )
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "integrate",
                    "diff",
                    "simplify",
                    "solve",
                    "dsolve",
                    "limit",
                    "series",
                    "sum",
                    "gradient",
                    "directional",
                    "factor",
                    "expand",
                ],
                "description": "Algebra action (default integrate)",
            },
            "expr": {
                "type": "string",
                "description": (
                    "Expression, e.g. x**2 * sin(x). For solve, "
                    "'-4*x + 7 = 15' or Eq(-4*x + 7, 15) is fine."
                ),
            },
            "wrt": {
                "type": "string",
                "description": (
                    "Variable, or comma list for gradient/directional "
                    "(default x, or x,y,z)"
                ),
            },
            "symbol": {
                "type": "string",
                "description": "Unknown to solve for (default x), or y for dsolve",
            },
            "lo": {
                "type": "string",
                "description": "Definite-integral lower limit",
            },
            "hi": {
                "type": "string",
                "description": "Definite-integral upper limit",
            },
            "n": {
                "type": "integer",
                "description": (
                    "Order: diff n=100 is the 100th derivative; "
                    "integrate n=2 is a double integral dx dx (max 4)"
                ),
            },
            "at": {
                "type": "string",
                "description": (
                    "Evaluate at this point (0, or 1,-1,2 for several vars)"
                ),
            },
            "dir": {
                "type": "string",
                "description": (
                    "Direction vector for directional, e.g. 1,2,-2. "
                    "Normalized automatically."
                ),
            },
        },
        "required": ["expr"],
    }

    async def run(self, **kwargs: Any) -> ToolResult:
        raw_action = str(kwargs.get("action") or "integrate").strip().lower()
        action = _CAS_ACTION_ALIASES.get(raw_action, raw_action)
        if action not in _ACTIONS:
            return ToolResult(
                ok=False,
                output=(
                    f"Unknown action {action!r}. "
                    "Use integrate, diff, simplify, solve, dsolve, "
                    "limit, series, sum, gradient, directional, "
                    "factor, or expand."
                ),
                data={"fail_class": "fail:action"},
            )
        raw_expr = _first_arg(kwargs, ("expr", "expression", "equation", "function", "formula"))
        expr = _normalize_cas_expr(raw_expr or "")
        if not expr:
            return ToolResult(
                ok=False,
                output="Missing expr.",
                data={"fail_class": "fail:args"},
            )
        wrt = _first_arg(kwargs, ("wrt", "var", "variable"))
        symbol = str(kwargs.get("symbol") or "").strip() or None
        lo = _first_arg(kwargs, ("lo", "lower", "a", "from"))
        hi = _first_arg(kwargs, ("hi", "upper", "b", "to"))
        at = _first_arg(kwargs, ("at", "point", "x0"))
        n: int | None = None
        n_raw = kwargs.get("n")
        if n_raw is not None and str(n_raw).strip() != "":
            try:
                n = int(n_raw)
            except (TypeError, ValueError):
                return ToolResult(
                    ok=False,
                    output="n must be an integer.",
                    data={"fail_class": "fail:args", "action": action, "expr": expr},
                )
            if action == "diff" and not (1 <= n <= 200):
                return ToolResult(
                    ok=False,
                    output="n must be 1–200 for diff.",
                    data={"fail_class": "fail:args", "action": action, "expr": expr},
                )
            if action == "integrate" and not (1 <= n <= 4):
                return ToolResult(
                    ok=False,
                    output="n must be 1–4 for integrate.",
                    data={"fail_class": "fail:args", "action": action, "expr": expr},
                )
            if action == "series" and not (1 <= n <= 20):
                return ToolResult(
                    ok=False,
                    output="n must be 1–20 for series.",
                    data={"fail_class": "fail:args", "action": action, "expr": expr},
                )
        direction = _first_arg(kwargs, ("dir", "direction", "vector"))
        try:
            result = await asyncio.to_thread(
                _run_timed,
                action,
                expr,
                wrt=wrt,
                symbol=symbol,
                lo=lo,
                hi=hi,
                n=n,
                at=at,
                direction=direction,
            )
        except TimeoutError:
            return ToolResult(
                ok=False,
                output=(
                    "The CAS did not finish. That is not a proof there is no "
                    "closed form. Do not invent a decimal or a formula."
                ),
                data={"fail_class": "fail:timeout", "action": action, "expr": expr},
            )
        except ValueError as exc:
            return ToolResult(
                ok=False,
                output=f"Could not parse that expression: {exc}",
                data={"fail_class": "fail:parse", "action": action, "expr": expr},
            )
        except Exception as exc:
            return ToolResult(
                ok=False,
                output=f"CAS failed: {exc}",
                data={"fail_class": "fail:other", "action": action, "expr": expr},
            )
        if result.unevaluated:
            return ToolResult(
                ok=False,
                output=(
                    "The CAS left this unevaluated. That is not a proof none "
                    "exists, I will not invent a closed form or a decimal."
                ),
                data={
                    "fail_class": "fail:no_closed_form",
                    "action": action,
                    "expr": expr,
                    "result": result.text,
                },
            )
        shown = f"{action}({expr}) =\n{result.text}"
        return ToolResult(
            ok=True,
            output=shown,
            data={
                "action": action,
                "expr": expr,
                "result": result.ascii,
                "latex": result.latex,
            },
        )


def _run_timed(
    action: str,
    expr: str,
    *,
    wrt: str | None,
    symbol: str | None,
    lo: str | None,
    hi: str | None,
    n: int | None,
    at: str | None = None,
    direction: str | None = None,
) -> _CasResult:
    """Run SymPy in a child we can kill.

    A thread timeout cannot stop integrate(). The old pool then waited
    for that thread on shutdown, glass froze, Stop did nothing, CPU
    stayed at one core until SymPy finished or the process was killed.
    Cheap solve/diff stay in this process so a quadratic is not a 2s spawn.
    Definite integrals try numeric+identify first, full integrate() often
    hunts the indefinite (dilogs) and never notices the bounds collapse.
    """
    if action == "integrate" and (lo is not None or hi is not None):
        hit = _identify_definite(expr, wrt=wrt, lo=lo, hi=hi)
        if hit is not None:
            return hit
    if action in _SPAWN_ACTIONS:
        return _run_in_process(
            _compute_to_queue,
            action,
            expr,
            wrt,
            symbol,
            lo,
            hi,
            n,
            at,
            timeout=_TIMEOUT_S,
        )
    return _run_bounded(
        _compute,
        action,
        expr,
        wrt=wrt,
        symbol=symbol,
        lo=lo,
        hi=hi,
        n=n,
        at=at,
        direction=direction,
    )


class _CasDeadline(BaseException):
    """Raised inside the worker thread when an in-process action overruns."""


def _interrupt_worker(ident: int | None) -> None:
    """Deliver `_CasDeadline` at the next bytecode in the worker.

    A per-call tracer also sees the deadline, and on a 50th derivative it
    costs more than the algebra it is guarding. Injection costs nothing
    until the budget is already spent. `threading.get_ident` is the id
    `PyThreadState_SetAsyncExc` takes.
    """
    if ident is None:
        return
    set_async_exc = ctypes.pythonapi.PyThreadState_SetAsyncExc
    set_async_exc.argtypes = (ctypes.c_ulong, ctypes.py_object)
    set_async_exc.restype = ctypes.c_int
    count = set_async_exc(ctypes.c_ulong(ident), ctypes.py_object(_CasDeadline))
    if count > 1:
        set_async_exc(ctypes.c_ulong(ident), None)


def _boot_untraced_worker(
    pool: concurrent.futures.ThreadPoolExecutor,
    holder: dict[str, int],
    budget: float,
) -> None:
    """Create the pool thread while ambient trace hooks are off.

    Coverage sets `threading.settrace`, and a worker that starts under that
    hook call-traces every SymPy call. The hook is restored as soon as this
    thread has booted and SymPy is imported, which is still before the
    deadline.
    """
    trace_hook = threading.gettrace()
    profile_hook = threading.getprofile()
    booted = threading.Event()

    def _boot() -> None:
        # Import only after this thread has booted, so the deadline has
        # not started and the import is not call-traced.
        sys.settrace(None)
        holder["ident"] = threading.get_ident()
        _ensure_sympy()
        booted.set()

    if trace_hook is not None:
        threading.settrace(None)
    if profile_hook is not None:
        threading.setprofile(None)
    try:
        future = pool.submit(_boot)
        if not booted.wait(timeout=budget):
            raise TimeoutError("cas timeout")
    finally:
        if trace_hook is not None:
            threading.settrace(trace_hook)
        if profile_hook is not None:
            threading.setprofile(profile_hook)
    try:
        future.result(timeout=budget)
    except TimeoutError as exc:
        raise TimeoutError("cas timeout") from exc


def _run_bounded(
    target: Any, *args: Any, timeout: float | None = None, **kwargs: Any
) -> Any:
    """The in-process path, with the timeout the module docstring promises.

    It did not have one. integrate, dsolve, sum, and series get a killable
    child. Every other action used to run unbounded on the calling thread.
    Measured: `solve(x**40 - x**17 + 3*x**5 - 1)` and a nested `simplify`
    each ran past twenty seconds. series did too, and then stayed there
    after the deadline, inside integer gcd, where a thread interrupt cannot
    land. That leftover thread is why series is not on this path.

    The budget is the algebra. SymPy is imported and the worker thread is
    started before the clock, so a cold import is not a timeout. The clock
    is the wait on the future. When it expires, `_CasDeadline` is injected
    into the worker. There is no call tracer on this path: tracing every
    SymPy call made the 50th derivative of 1/(x**2-1) miss the 8s it was
    given to finish.
    """

    # Resolved here rather than as a default argument, which would bind the
    # module constant at import and make the budget impossible to lower in a
    # test without an 8s wait per case.
    budget = float(_TIMEOUT_S if timeout is None else timeout)
    holder: dict[str, int] = {}
    done = threading.Event()

    def _traced() -> Any:
        # An ambient tracer (coverage, a debugger) bills every SymPy call
        # to this same budget. Drop it for the algebra and put it back.
        previous = sys.gettrace()
        sys.settrace(None)
        try:
            return target(*args, **kwargs)
        except _CasDeadline as exc:
            raise TimeoutError("cas timeout") from exc
        finally:
            done.set()
            sys.settrace(previous)

    # The worst case is now ~8s import wait + 8s + 2s grace.
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        _boot_untraced_worker(pool, holder, budget)
        future = pool.submit(_traced)
        try:
            return future.result(timeout=budget)
        except TimeoutError:
            if not done.is_set():
                _interrupt_worker(holder.get("ident"))
            try:
                return future.result(timeout=_TIMEOUT_GRACE_S)
            except _CasDeadline as late:
                raise TimeoutError("cas timeout") from late
            except TimeoutError as late:
                raise TimeoutError("cas timeout") from late
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _spawn_join_timeout(timeout: float) -> float:
    """How long to wait before killing a child.

    The budget is the work. On Windows the child is a new interpreter, and
    importing SymPy can spend a whole 8s before series() starts. A busy
    runner then says a 6-term sine series did not finish. The extra wait is
    only for a full budget, so a test that sets a short deadline still
    kills the child on that short number.
    """
    wait = max(0.1, float(timeout))
    if sys.platform == "win32" and _TIMEOUT_S >= 8.0 and wait + 1e-6 >= _TIMEOUT_S:
        wait += _TIMEOUT_S
    return wait


def _run_in_process(target: Any, *args: Any, timeout: float = _TIMEOUT_S) -> _CasResult:
    ctx = multiprocessing.get_context("spawn")
    queue = ctx.Queue(maxsize=1)
    proc = ctx.Process(target=target, args=(queue, *args), daemon=True)
    try:
        proc.start()
        proc.join(timeout=_spawn_join_timeout(timeout))
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=1.0)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=0.5)
            raise TimeoutError("cas timeout")
        try:
            payload = queue.get(timeout=1.0)
        except Exception as exc:
            raise RuntimeError("CAS worker returned nothing") from exc
    finally:
        try:
            queue.close()
        except Exception:
            pass
        if proc.exitcode is not None:
            try:
                proc.close()
            except Exception:
                pass
    kind = payload[0]
    if kind == "err":
        _name, message = payload[1], payload[2]
        if _name == "ValueError":
            raise ValueError(message)
        raise RuntimeError(message)
    _ok, ascii_text, latex, text, unevaluated = payload
    return _CasResult(
        text, ascii=ascii_text, latex=latex, unevaluated=bool(unevaluated)
    )
