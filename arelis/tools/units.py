"""Unit conversion and published constants, so numbers are not a vibe."""

from __future__ import annotations

import re
from typing import Any

from pint import DimensionalityError, UndefinedUnitError, UnitRegistry

from arelis.science.constants import available_constant_ids, format_constant, lookup_constant
from arelis.tools.base import ToolResult

_UREG = UnitRegistry()
# Pint treats "90 degF" as 90 * degF, which is illegal for offset units
# unless this flag is on. Spoken temperature asks need it.
_UREG.autoconvert_offset_to_baseunit = True
_MASS_DIM = _UREG.get_dimensionality("kilogram")
_FORCE_DIM = _UREG.get_dimensionality("newton")
_MASS_FORCE = "Those units do not convert (mass vs force)."
_ACTIONS = frozenset({"convert", "constant"})
_DIMENSION_NAMES = frozenset(
    {
        "temperature",
        "temp",
        "length",
        "distance",
        "mass",
        "weight",
        "speed",
        "velocity",
        "time",
        "duration",
        "area",
        "volume",
        "energy",
        "power",
        "pressure",
        "force",
        "frequency",
        "angle",
        "data",
    }
)
_LEADING_DIMENSION_LABEL = re.compile(
    r"(?i)^(?:" + "|".join(sorted(_DIMENSION_NAMES)) + r")[\s:=]+(?=[-+]?\d)"
)
_FRAME_WORDS = ("cmb frame", "rest frame", "comoving", "peculiar velocity")
# Pint reads "5 ft 8 in" / "6 foot 2" as a product (length²). A height is a sum.
_HEIGHT = re.compile(
    r"(?i)(?P<feet>\d+(?:\.\d+)?)\s*(?:ft|feet|foot|'|′)\s*"
    r"(?P<inches>\d+(?:\.\d+)?)(?:\s*(?:in|inch|inches|\"|″))?\b"
)


class UnitsTool:
    name = "units"
    description = (
        "Convert physical quantities and look up published constants "
        "(CODATA / IAU / Planck) with the source year in the result. "
        "Use convert for '5 ft 8 in in meters'. Use constant for G, c, sigma, "
        "Hubble, solar mass. This is not a unit conversion into a cosmological "
        "frame, and '2.7 K to the CMB frame' is a Doppler boost, not Pint. "
        "Do not recite CODATA from memory."
    )
    risk = "read"
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["convert", "constant"],
                "description": "convert a quantity, or look up a published constant",
            },
            "quantity": {
                "type": "string",
                "description": (
                    "Number and unit together in one string, e.g. '43 degF', "
                    "'5 ft 8 in', or '2.7 K' (never a dimension word like 'temperature')"
                ),
            },
            "to": {
                "type": "string",
                "description": "Target unit, e.g. meter, kg, eV",
            },
            "name": {
                "type": "string",
                "description": "Constant id or phrase: G, c, hubble constant, solar mass",
            },
        },
        "required": ["action"],
    }

    async def run(self, **kwargs: Any) -> ToolResult:
        action = str(kwargs.get("action") or "").strip().lower()
        if not action:
            if kwargs.get("name"):
                action = "constant"
            elif (
                kwargs.get("quantity")
                or kwargs.get("to")
                or kwargs.get("to_unit")
                or kwargs.get("value") is not None
            ):
                action = "convert"
        if action not in _ACTIONS:
            return ToolResult(
                ok=False,
                output="Unknown action. Use convert or constant.",
                data={"fail_class": "fail:action"},
            )
        if action == "constant":
            name = str(kwargs.get("name") or "")
            result = _lookup(name)
            if result.ok:
                return result
            # A model that picks action=constant for "90 degrees Fahrenheit in
            # Celsius" has asked for a conversion. Retry it as one.
            pair = _split_conversion(name)
            if pair is not None:
                return _convert(*pair)
            return result
        quantity = str(kwargs.get("quantity") or "").strip()
        if kwargs.get("value") is not None and (
            not quantity
            or quantity.lower() in _DIMENSION_NAMES
            or not re.search(r"\d", quantity)
        ):
            unit_from = str(
                kwargs.get("from_unit") or kwargs.get("from") or kwargs.get("unit") or ""
            ).strip()
            quantity = f"{kwargs.get('value')} {unit_from}".strip()
        quantity = _LEADING_DIMENSION_LABEL.sub("", quantity).strip()
        dest = str(kwargs.get("to") or kwargs.get("to_unit") or kwargs.get("target") or "").strip()
        return _convert(quantity, dest)


def _lookup(name: str) -> ToolResult:
    found = lookup_constant(name)
    if found is None:
        ids = ", ".join(available_constant_ids())
        return ToolResult(
            ok=False,
            output=(
                f"No published constant named {name!r} in the local table. "
                f"I will not recite one from memory. Available constants: {ids}."
            ),
            data={"fail_class": "fail:unknown_constant", "name": name},
        )
    items = found if isinstance(found, tuple) else (found,)
    lines = [format_constant(item) for item in items]
    if len(items) > 1:
        lines.append(
            "Those are published figures, not a measurement this turn. "
            "Cosmology still has a Hubble tension, pick a value with its source."
        )
    return ToolResult(
        ok=True,
        output="\n".join(lines),
        data={
            "name": name,
            "ids": [item.id for item in items],
            "values": [
                {"id": item.id, "value": item.value, "unit": item.unit, "source": item.source}
                for item in items
            ],
        },
    )


_TO_SPLIT = re.compile(r"(?i)\s+(?:to|into)\s+")
# "in" is also the inch. It only separates a quantity from a unit when no
# to/into is present, and only where the right-hand side is a real unit.
# The lookahead lets "10 in in cm" offer both " in " candidates.
_IN_SPLIT = re.compile(r"(?i)\s+in(?=\s)")


def _map_astro_au(text: str) -> str:
    """Uppercase AU is absorbance in the unit library. People mean the Earth-Sun distance."""
    return re.sub(r"\bAU\b", "astronomical_unit", text or "")


_HOW_MANY_IN = re.compile(
    r"(?i)^\s*how\s+many\s+(?P<dest>.+?)\s+(?:are\s+)?in\s+(?P<qty>.+?)\s*\??\s*$"
)
_HOW_MANY_IS = re.compile(
    r"(?i)^\s*how\s+many\s+(?P<dest>.+?)\s+(?:is|are)\s+(?P<qty>.+?)\s*\??\s*$"
)
_HOW_FAR_IN = re.compile(
    r"(?i)^\s*how\s+(?:far|long)\s+is\s+(?P<qty>.+?)\s+(?:in|to|into)\s+(?P<dest>.+?)\s*\??\s*$"
)
_LIGHT_YEAR_WORDS = re.compile(r"(?i)\blight\s+years?\b")
_LEADING_ARTICLE = re.compile(r"(?i)^(?:a|an|one)\s+")


def _tidy_spoken_quantity(text: str) -> str:
    out = (text or "").strip().rstrip("?.!")
    out = _LIGHT_YEAR_WORDS.sub("light_year", out)
    out = _LEADING_ARTICLE.sub("1 ", out)
    if re.fullmatch(r"(?i)light_year", out):
        return "1 light_year"
    return out


def _is_unit(text: str) -> bool:
    try:
        _UREG.parse_units(_normalize_unit(text))
    except Exception:
        # Silence is the answer: pint raises a different error type for an
        # unknown word, a bad token and an empty string, and every one of them
        # means "this is not a unit", so the caller tries the next split.
        return False
    return True


def _question_conversion(text: str) -> tuple[str, str] | None:
    """'how many km is 5 miles' and 'how far is a light year in km'."""
    raw = (text or "").strip()
    for pattern in (_HOW_MANY_IN, _HOW_FAR_IN, _HOW_MANY_IS):
        hit = pattern.match(raw)
        if hit is None:
            continue
        qty = _tidy_spoken_quantity(hit.group("qty"))
        dest = _LIGHT_YEAR_WORDS.sub("light_year", hit.group("dest").strip().rstrip("?.!"))
        if qty and dest and _is_unit(dest):
            return qty, dest
    return None


def _split_conversion(text: str) -> tuple[str, str] | None:
    """Split 'QTY to UNIT' / 'QTY into UNIT' / 'QTY in UNIT' into (qty, unit).

    ``to`` and ``into`` win, so '10 in to cm' is 10 inches. ``in`` is the
    fallback and is tried from the right: the last ' in ' whose right side
    parses as a unit, so '5 ft 8 in in cm' keeps its inches.
    """
    qty = (text or "").strip()
    parts = _TO_SPLIT.split(qty, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    for hit in reversed(list(_IN_SPLIT.finditer(qty))):
        left, right = qty[: hit.start()].strip(), qty[hit.end() :].strip()
        if left and right and _is_unit(right):
            return left, right
    return None


def _split_convert_args(quantity: str, to_unit: str) -> tuple[str, str]:
    """Accept '90 degrees Fahrenheit to Celsius' in quantity when to is empty."""
    qty = (quantity or "").strip()
    dest = (to_unit or "").strip()
    if dest or not qty:
        return qty, dest
    spoken = _question_conversion(qty)
    if spoken is not None:
        return spoken
    return _split_conversion(qty) or (qty, dest)


def _convert(quantity: str, to_unit: str) -> ToolResult:
    qty, dest = _split_convert_args(quantity, to_unit)
    if not qty or not dest:
        return ToolResult(
            ok=False,
            output="convert needs quantity and to (a unit).",
            data={"fail_class": "fail:args"},
        )
    blob = f"{qty} {dest}".lower()
    if any(word in blob for word in _FRAME_WORDS) or "cmb" in dest.lower():
        return ToolResult(
            ok=False,
            output=(
                "That is not a unit conversion. A cosmological or CMB frame "
                "change is a Doppler / Lorentz boost with a published dipole, "
                "not a Pint conversion. I will not fake it as meters-per-second "
                "dressing."
            ),
            data={"fail_class": "fail:not_a_unit", "quantity": qty, "to": dest},
        )
    try:
        src_text, dest_text = _temperature_pair(
            _normalize_quantity(qty),
            _normalize_unit(dest),
        )
        src = _UREG.Quantity(src_text)
        out = src.to(dest_text)
    except UndefinedUnitError as exc:
        hint = ""
        if qty.lower() in _DIMENSION_NAMES or not re.search(r"\d", qty):
            hint = " Pass number and unit together in quantity, e.g. quantity='43 degF', to='degC'."
        return ToolResult(
            ok=False,
            output=f"Unknown unit: {exc}.{hint}" if hint else f"Unknown unit: {exc}",
            data={"fail_class": "fail:unit", "quantity": qty, "to": dest},
        )
    except DimensionalityError as exc:
        # Kilogram to pound-force parsed, then Pint reported the mismatch as
        # dimension algebra. Say which kinds of unit those are.
        output = (
            _MASS_FORCE
            if _mass_versus_force(src_text, dest_text)
            else f"Those units do not convert: {exc}"
        )
        return ToolResult(
            ok=False,
            output=output,
            data={"fail_class": "fail:dimensionality", "quantity": qty, "to": dest},
        )
    except Exception as exc:
        return ToolResult(
            ok=False,
            output=f"Could not convert: {exc}",
            data={"fail_class": "fail:other", "quantity": qty, "to": dest},
        )
    magnitude = out.magnitude
    if hasattr(magnitude, "item"):
        try:
            magnitude = magnitude.item()
        except Exception:
            pass
    shown = f"{qty} = {out}"
    extra = ""
    dest_l = dest.lower()
    if "degc" in dest_l or "celsius" in dest_l or dest_l in {"c"}:
        extra = (
            " Temperature conversions use an offset (degC vs kelvin), "
            "not a scale factor."
        )
    return ToolResult(
        ok=True,
        output=shown + extra,
        data={
            "quantity": qty,
            "to": dest,
            "value": float(magnitude) if isinstance(magnitude, (int, float)) else str(out),
            "unit": str(out.units),
        },
    )


# Longer phrases first. "degrees fahrenheit" has to go before "degrees F",
# or the short pattern eats the F and leaves the word behind.
_TEMP_UNIT = (
    (re.compile(r"(?i)\bdegrees?\s+fahrenheit\b"), "degF"),
    (re.compile(r"(?i)\bdegrees?\s+celsius\b"), "degC"),
    (re.compile(r"(?i)\bdegrees?\s+kelvin\b"), "kelvin"),
    (re.compile(r"(?i)\bdegrees?\s+f\b"), "degF"),
    (re.compile(r"(?i)\bdegrees?\s+c\b"), "degC"),
    (re.compile(r"(?i)\bdeg\s*f\b"), "degF"),
    (re.compile(r"(?i)\bdeg\s*c\b"), "degC"),
    (re.compile(r"(?i)\bfahrenheit\b"), "degF"),
    (re.compile(r"(?i)\bcelsius\b"), "degC"),
    # Pint accepts °F / °C when the letter is uppercase. °f, ºF, and ℉ do not.
    (re.compile(r"(?i)℉|(?:°|º|˚)\s*f\b"), "degF"),
    (re.compile(r"(?i)℃|(?:°|º|˚)\s*c\b"), "degC"),
)
# Bare F and C are the farad and the coulomb. They are a temperature only
# when the other side of the conversion is a temperature too. uF, nF, mC,
# "10 F to uF", and C/V are not on this list, so they stay electrical.
_TEMP_SCALE = re.compile(
    r"(?i)^(?:"
    r"[fck]"
    r"|deg\s*[fckr]"
    r"|degree\s*[fc]"
    r"|°\s*[fc]"
    r"|kelvin|rankine|fahrenheit|celsius"
    r"|degree_fahrenheit|degree_celsius|degree_kelvin|degree_rankine"
    r")$"
)
_NUMBER_THEN_UNIT = re.compile(
    r"(?i)^(?P<head>[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?\s*)(?P<unit>.+?)\s*$"
)


# Pint's parser treats "-" as subtraction. "pound-force" and "lb-f" raise
# ParserHelper's "cannot add or subtract units" before a conversion exists.
# The defined name is force_pound. Bare "lbf" is only an alias of that.
_FORCE_POUND = re.compile(
    r"(?i)\b(?:"
    r"lbf"
    r"|lbs?[\s\-]+f"
    r"|pounds?[\s\-]*force"
    r"|lbs?[\s\-]*force"
    r"|force[\s\-]*pounds?"
    r")\b"
)


_COMMON_UNIT_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bsquare[_\s]+(?:feet|foot)\b|\bsq\.?\s*ft\.?\b|\bsqft\b"), "foot ** 2"),
    (re.compile(r"(?i)\bsquare[_\s]+inch(?:es)?\b|\bsq\.?\s*in\.?\b|\bsqin\b"), "inch ** 2"),
    (re.compile(r"(?i)\bsquare[_\s]+miles?\b|\bsq\.?\s*mi\.?\b|\bsqmi\b"), "mile ** 2"),
    (
        re.compile(
            r"(?i)\bsquare[_\s]+(?:kilometers?|kilometres?|km)\b|\bsq\.?\s*km\b|\bsqkm\b"
        ),
        "kilometer ** 2",
    ),
    (re.compile(r"(?i)\bsquare[_\s]+(?:meters?|metres?)\b|\bsq\.?\s*m\b|\bsqm\b"), "meter ** 2"),
    (re.compile(r"(?i)\bmpg\b"), "(mile / gallon)"),
    (re.compile(r"(?i)\bkph\b"), "(kilometer / hour)"),
    (re.compile(r"(?i)\bfl\.?\s*oz\.?\b|\bfloz\b"), "fluid_ounce"),
    (re.compile(r"(?i)\bgbps\b"), "(gigabit / second)"),
    (re.compile(r"(?i)\bmbps\b"), "(megabit / second)"),
    (re.compile(r"(?i)\bkbps\b"), "(kilobit / second)"),
    (re.compile(r"(?i)\bbps\b"), "(bit / second)"),
)


def _normalize_unit(text: str) -> str:
    out = _map_astro_au((text or "").strip())
    for pattern, repl in _TEMP_UNIT:
        out = pattern.sub(repl, out)
    out = _FORCE_POUND.sub("force_pound", out)
    for pattern, repl in _COMMON_UNIT_REWRITES:
        out = pattern.sub(repl, out)
    return out


def _dimensionality(text: str):
    """Pint dimensionality of a quantity or a bare unit, or None if it will not parse."""
    try:
        return _UREG.Quantity(text).dimensionality
    except Exception:
        # Pint raises a different type for an unknown word, a bad token and an
        # empty string. Every one of them means "not a quantity", so this pair
        # is not mass-versus-force and the caller keeps Pint's own message.
        return None


def _mass_versus_force(left: str, right: str) -> bool:
    """True when one side is mass and the other is force."""
    found = {_dimensionality(left), _dimensionality(right)}
    return found == {_MASS_DIM, _FORCE_DIM}


def _magnitude_and_unit(text: str) -> tuple[str, str]:
    raw = (text or "").strip()
    hit = _NUMBER_THEN_UNIT.match(raw)
    if hit is None:
        return "", raw
    return hit.group("head"), hit.group("unit").strip()


def _temperature_pair(quantity: str, dest: str) -> tuple[str, str]:
    """Use degF/degC for a bare F/C when both sides are temperatures.

    degF and degC are offset units, so 98.6 F becomes 37 C. delta_degF would
    drop the offset and report 98.6 * 5/9 instead.
    """
    q_head, q_unit = _magnitude_and_unit(quantity)
    d_head, d_unit = _magnitude_and_unit(dest)
    if _TEMP_SCALE.fullmatch(q_unit) is None or _TEMP_SCALE.fullmatch(d_unit) is None:
        return quantity, dest
    rewritten = {"f": "degF", "c": "degC"}
    q_name = rewritten.get(q_unit.lower())
    d_name = rewritten.get(d_unit.lower())
    if q_name is None and d_name is None:
        return quantity, dest
    if q_name is not None:
        quantity = f"{q_head.rstrip()} {q_name}".strip()
    if d_name is not None:
        dest = f"{d_head.rstrip()} {d_name}".strip()
    return quantity, dest


def _normalize_quantity(quantity: str) -> str:
    """Rewrite spoken heights so Pint adds feet and inches instead of multiplying."""
    rewritten = _HEIGHT.sub(r"(\g<feet> * foot + \g<inches> * inch)", quantity)
    return _normalize_unit(rewritten)
