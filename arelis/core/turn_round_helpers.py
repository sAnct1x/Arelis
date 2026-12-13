"""Round-level scratch write-back, retry bubble, and prompt-continuation helpers."""

from __future__ import annotations

from typing import Any

from arelis.core.agent_loop import _RETRY_NOTE, _WRITE_AFTER_TOOL_NOTICE
from arelis.core.events import Event, EventType
from arelis.core.turn_context import TurnContext
from arelis.core.turn_scratch import (
    RoundScratch,
    strip_tool_schemas,
    uncovered_named_steps,
)

_CHAIN_STILL_OPEN = "That result does not finish what they asked."
_CHECKING_AGAIN = _RETRY_NOTE
_DISCARDED_CALL = "not applied; this call was not run."
# Pure computation: no side effect, so a rejected call cannot leave a claim
# of work done. A draft in front of one is worked steps, not a receipt.
_SIDE_EFFECT_FREE = frozenset({"calculator", "units", "cas"})


def _keeps_draft_on_reask(
    calls: list[tuple[str, dict[str, Any]]], calls_from_text: bool
) -> bool:
    """True when a discarded plain-only round's draft stays in the bubble.

    #259: after a calculator answer the model paints its steps, then asks
    for one more calculation. Swapping that draft for the wait note left the
    steps only in thinking. A text-parsed call keeps the retract, because
    its markup may be in the painted text. Any tool that acts keeps it too,
    so a discarded "I fixed the row" never stays up.
    """
    if calls_from_text or not calls:
        return False
    return all(name in _SIDE_EFFECT_FREE for name, _args in calls)


def _chain_continue_notice(owed: list[str]) -> str:
    """Ask for the step the last receipt did not cover. Tools stay on."""
    if owed:
        names = ", ".join(owed)
        return (
            f"{_CHAIN_STILL_OPEN} "
            f"Call {names} for the step still open, then answer in your own words. "
            "Do not paste the tool output as the answer."
        )
    return (
        f"{_CHAIN_STILL_OPEN} "
        "Do the next step before you answer. "
        "Do not paste the tool output as the answer."
    )


def _append_assistant_round(
    loop: Any,
    messages: list[dict[str, Any]],
    content: str,
    *,
    tool_calls: list[dict[str, Any]] | None = None,
) -> None:
    """Append the current round's assistant row with its reasoning_content intact."""
    assistant_msg: dict[str, Any] = {
        "role": "assistant",
        "content": content,
    }
    if tool_calls:
        assistant_msg["tool_calls"] = tool_calls
    round_reasoning = getattr(loop, "_round_reasoning", "")
    if round_reasoning:
        assistant_msg["reasoning_content"] = round_reasoning
        loop._round_reasoning = ""
    messages.append(assistant_msg)


async def _ask_for_tool_writeup(loop: Any, ctx: TurnContext, r: RoundScratch) -> None:
    """One write-up round. Schemas stay off. The model answers in words."""
    ctx.tool_answer_nudge_used = True
    strip_tool_schemas(ctx, r)
    await loop._retract()
    # The write-up line is already on the request that carried the tool
    # result. Adding it here, after that request was sent, would change
    # how the call renders.
    if not any(
        item.get("content") == _WRITE_AFTER_TOOL_NOTICE for item in r.messages
    ):
        _append_assistant_round(loop, r.messages, r.content)
        r.messages.append(
            {"role": "user", "content": _WRITE_AFTER_TOOL_NOTICE}
        )
    await loop.bus.publish(
        Event(
            EventType.THINKING,
            {"text": "empty after tool; asking for a write-up"},
        )
    )


def _asked_to_continue(messages: list[dict[str, Any]]) -> bool:
    return any(
        str(item.get("content") or "").startswith(_CHAIN_STILL_OPEN) for item in messages
    )


async def _ask_for_next_step(loop: Any, ctx: TurnContext, r: RoundScratch) -> None:
    """Hold the turn open. Do not add the plain-answer line that forbids calls."""
    owed = uncovered_named_steps(loop, ctx)
    await loop._retract()
    _append_assistant_round(loop, r.messages, r.content or "")
    r.messages.append({"role": "user", "content": _chain_continue_notice(owed)})
    await loop.bus.publish(
        Event(
            EventType.THINKING,
            {"text": "chain still open; asking for the next step"},
        )
    )


async def _keep_bubble_on_retry(loop: Any) -> None:
    """A retry must not leave the reply bubble blank.

    Native tool rounds already keep the draft. A discarded plain-only
    round still has to show something until the next tokens arrive.
    Retract only to swap in the wait note, never to sit empty.
    """
    if str(getattr(loop, "_painted", "") or "").strip():
        await loop._retract()
    await loop._publish_delta(_CHECKING_AGAIN)


def _record_discarded_round(
    loop: Any,
    messages: list[dict[str, Any]],
    tool_calls: list[dict[str, Any]],
) -> None:
    """Keep the rejected call in the transcript, marked as not applied.

    The assistant row with tool_calls is what the next request needs so
    that call still renders. Rows come from that same list: one tool row
    per tool_call, with a matching id. Content from the discarded round
    is dropped, and the tool rows say the work did not run, so the next
    answer cannot treat those claims as done.
    """
    _append_assistant_round(loop, messages, "", tool_calls=tool_calls)
    for call in tool_calls:
        fn = call.get("function") or {}
        name = str(fn.get("name") or "")
        row = loop._tool_message(name, _DISCARDED_CALL)
        call_id = call.get("id")
        if call_id:
            row["tool_call_id"] = str(call_id)
        messages.append(row)


def _write_round(ctx: TurnContext, r: RoundScratch) -> None:
    """Hand the next round the surface this one decided.

    These are the fields a step rebinds on ``r`` that the *next* round
    reads off ``ctx``. Everything else is already the same object on both
    (sets, the ledger, the drafts) or dies with the scratch.

    Goes through ``r``, not a local snapshot. A snapshot taken before a
    raise is how a wander-hide that already landed on the scratch could
    still be undone when ``dispatch_calls`` blew up, next round would
    offer web_search again.
    """
    ctx.available = r.available
    ctx.visible = r.visible
    ctx.chat_tools = r.chat_tools
    ctx.offer_tools = r.offer_tools
    ctx.research_mode = r.research_mode
    ctx.sms_preinject = r.sms_preinject
    ctx.email_preinject = r.email_preinject
    ctx.weather_preinject = r.weather_preinject
    ctx.agenda_preinject = r.agenda_preinject
    ctx.agenda_open_read_ok = r.agenda_open_read_ok
    ctx.calculator_preinject = r.calculator_preinject
    ctx.calculator_ok = r.calculator_ok
    ctx.units_preinject = r.units_preinject
    ctx.units_ok = r.units_ok
    ctx.browser_preinject = r.browser_preinject
    ctx.browser_ok = r.browser_ok
    ctx.tile_preinject = r.tile_preinject
    ctx.tile_ok = r.tile_ok
    ctx.workspace_preinject = r.workspace_preinject
    ctx.inspect_ok = r.inspect_ok
    ctx.run_script_preinject = r.run_script_preinject
    ctx.run_script_ok = r.run_script_ok
    ctx.exact_need = r.exact_need
