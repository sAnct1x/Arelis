"""A streaming reply rewrites only its unsettled tail, not every block on each token."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _first_block(panel):
    from PySide6.QtGui import QTextCursor

    cursor = QTextCursor(panel.view.document())
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
    return cursor.currentTable().cellAt(0, 0).firstCursorPosition().block()


def test_streaming_leaves_finished_paragraphs_alone(qt_app):
    from arelis.ui.panels.chat import ChatPanel

    panel = ChatPanel()
    panel.resize(380, 400)
    panel.show()
    panel.begin_assistant()
    panel.append_delta("## First\n\nThe opening paragraph is done.\n\nThe second one is")
    panel._flush_stream_paint()
    first = _first_block(panel)
    first.setUserState(7)  # a full rewrite of the bubble would drop this block
    for word in " still streaming in, word by word, as the model writes".split(" "):
        panel.append_delta(word + " ")
        panel._flush_stream_paint()
    assert _first_block(panel).userState() == 7
    assert "word by word" in panel.view.toPlainText()
    panel.finish_assistant()
    assert "The second one is still streaming in" in panel.view.toPlainText()
    # A ```` fence is closed only by a run of at least four backticks, so the
    # blank line inside it is never a safe break.
    from arelis.ui.panels.chat import _settled_break

    part = "A.\n\nB para.\n\n````\n```\ninner\n\nstill code\n"
    assert _settled_break(part) <= part.index("````")

    # A long list settles item by item: finished items stay put and the list goes on.
    panel.begin_assistant()
    panel.append_delta("Steps:\n\n- one\n- two\n")
    panel._flush_stream_paint()
    item = _first_block(panel).next()
    assert item.textList() is not None
    item.setUserState(9)
    for n in ("three", "four", "five"):
        panel.append_delta(f"- {n}\n")
        panel._flush_stream_paint()
    item = _first_block(panel).next()
    assert item.userState() == 9
    assert item.textList().count() == 5


def test_streaming_multiple_settled_paragraphs_preserves_earlier_blocks(qt_app) -> None:
    """Advancing paragraph breaks must settle incrementally without rewriting block 0."""
    from arelis.ui.panels.chat import ChatPanel

    panel = ChatPanel()
    panel.resize(480, 420)
    panel.show()
    panel.begin_assistant()
    panel.append_delta("### Section 1\n\nAlpha settled paragraph.\n\nDrafting")
    panel._flush_stream_paint()
    first = _first_block(panel)
    first.setUserState(7)

    for section in range(2, 6):
        chunk = f" word one word two.\n\n### Section {section}\n\nBody {section} continues "
        for word in chunk.split(" "):
            panel.append_delta(word + (" " if not word.endswith("\n") else ""))
            panel._flush_stream_paint()

    assert _first_block(panel).userState() == 7
    assert panel._settled is not None and panel._settled[1] >= 4
    panel.finish_assistant()
    plain = panel.view.toPlainText()
    assert "Alpha settled paragraph." in plain
    assert "Section 5" in plain
    panel.deleteLater()


def test_extend_thought_coalesces_open_repaints(qt_app, monkeypatch) -> None:
    """extend_thought buffers streaming chunks until the coalesced timer or seal fires."""
    from arelis.ui.panels.chat import ChatPanel

    panel = ChatPanel()
    panel.resize(480, 420)
    panel.show()
    panel.mark_turn(True)
    panel.expand_thinking()

    repaints = {"n": 0}
    orig_repaint = panel._repaint_thought

    def counting_repaint(thought) -> None:
        repaints["n"] += 1
        orig_repaint(thought)

    monkeypatch.setattr(panel, "_repaint_thought", counting_repaint)
    for idx in range(50):
        panel.extend_thought(f"tok{idx} ")

    assert repaints["n"] == 0
    assert panel._thought_paint.isActive()
    panel._flush_thought_paint()
    assert repaints["n"] == 1
    assert "tok49" in panel.view.toPlainText()
    panel.seal_thought()
    assert "Thought for" in panel.view.toPlainText()
    panel.deleteLater()
