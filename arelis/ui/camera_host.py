"""Camera dock and look-on-ask capture hooks. Window methods stay as delegates."""

from __future__ import annotations

from arelis.paths import display_path
from arelis.ui.dock_surface import chrome_applying


def on_camera_dock_visibility(window, visible: bool) -> None:
    if chrome_applying(window.camera_dock):
        return
    if not visible:
        window.camera.stop()
    refresh_camera_capture_hook(window)


def on_camera_running_changed(window, _running: bool) -> None:
    refresh_camera_capture_hook(window)


def refresh_camera_capture_hook(window) -> None:
    """Expose live capture to the camera tool while the dock session is up."""
    if getattr(window.camera, "_running", False):
        window.config["_camera_capture"] = window.camera.snapshot_blocking
    else:
        window.config.pop("_camera_capture", None)


def on_camera_ask(window, path: str) -> None:
    """Dock Ask Arelis: submit a look-on-ask turn naming the snapshot path."""
    path_text = display_path(path)
    text = f"Look at the camera frame at {path_text}. What do you see?"
    if not window.camera_dock.isVisible():
        window.camera_dock.show()
        window.camera_dock.raise_()
    window.conversation.input.setFocus()
    role = str(window._current_role or "fast")
    window._on_submit(text, role)


def bind_camera(window) -> None:
    window.camera_dock.visibilityChanged.connect(
        lambda visible: on_camera_dock_visibility(window, visible)
    )
    window.camera.running_changed.connect(
        lambda running: on_camera_running_changed(window, running)
    )
    window.camera.ask_arelis.connect(lambda path: on_camera_ask(window, path))
