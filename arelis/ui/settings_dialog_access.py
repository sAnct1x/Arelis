"""Settings dialog Allow and Folders (roots) tabs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from arelis.i18n import tr
from arelis.paths import expand_displayed_home, ui_display_path
from arelis.ui.theme import SPACE, space_box


class _AccessRootsMixin:
    """Allow gates and workspace roots tab builders and handlers."""

    def _build_allow_tab(self: Any, tabs: QTabWidget, config: dict[str, Any]) -> None:
        allow_tab = QWidget()
        allow_tab.setObjectName("SettingsTabBody")
        allow_tab.setAccessibleName("allow")
        allow_l = QVBoxLayout(allow_tab)
        allow_l.setContentsMargins(*space_box("inset", "plate", "inset", "inset"))
        allow_l.setSpacing(SPACE["inset"])
        agent = config.get("agent") or {}

        def _allow_hint(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setObjectName("SettingsHint")
            lab.setWordWrap(True)
            lab.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
            )
            return lab

        def _allow_section(title: str) -> QLabel:
            lab = QLabel(title)
            lab.setObjectName("SettingsSection")
            return lab

        self.ask_is_grant = QCheckBox("the ask is the grant")
        self.ask_is_grant.setChecked(bool(agent.get("ask_is_grant", True)))
        self._allow_grant_blurb = _allow_hint("")
        allow_l.addWidget(self.ask_is_grant)
        allow_l.addWidget(self._allow_grant_blurb)

        self._allow_ask_all = QPushButton("ask me everything")
        self._allow_ask_all.setObjectName("SettingsField")
        self._allow_ask_all.setToolTip(
            "Every checked class shows Allow, even a job you named."
        )
        self._allow_ask_all.clicked.connect(self._preset_allow_everything)
        self._allow_trust_local = QPushButton("never ask about local work")
        self._allow_trust_local.setObjectName("SettingsField")
        self._allow_trust_local.setToolTip(
            "Never pause for files, pictures, her window, or seeing. "
            "Mail and programs still can."
        )
        self._allow_trust_local.clicked.connect(self._preset_allow_trust_local)
        preset_row = QHBoxLayout()
        preset_row.addWidget(self._allow_ask_all)
        preset_row.addWidget(self._allow_trust_local)
        preset_row.addStretch(1)
        allow_l.addLayout(preset_row)

        self._allow_local_h = _allow_section("On her own")
        self._allow_local_blurb = _allow_hint("")
        allow_l.addWidget(self._allow_local_h)
        allow_l.addWidget(self._allow_local_blurb)
        self.confirm_writes = QCheckBox("files, memory, calendar")
        self.confirm_writes.setChecked(bool(agent.get("confirm_writes", True)))
        self.confirm_writes.setToolTip(
            "Save, remember, calendar. Deletes always pause."
        )
        self.confirm_image = QCheckBox("pictures")
        self.confirm_image.setChecked(bool(agent.get("confirm_image", True)))
        self.confirm_image.setToolTip("Pictures she makes.")
        self.confirm_browser = QCheckBox("her window, when she offers it")
        self.confirm_browser.setChecked(bool(agent.get("confirm_browser", True)))
        self.confirm_browser.setToolTip(
            "When she offers her window. Pay still pauses when this is on."
        )
        self.confirm_desktop = QCheckBox("the desk, when she offers it")
        self.confirm_desktop.setChecked(bool(agent.get("confirm_desktop", True)))
        self.confirm_desktop.setToolTip(
            "When she offers to drive your Windows session. "
            "Delete, Pay, and Windows permission prompts still ask first when this is on."
        )
        self.confirm_vision = QCheckBox("seeing images and the screen")
        self.confirm_vision.setChecked(bool(agent.get("confirm_vision", True)))
        self.confirm_vision.setToolTip("Looking at an image or the screen.")
        for gate in (
            self.confirm_writes,
            self.confirm_image,
            self.confirm_browser,
            self.confirm_desktop,
            self.confirm_vision,
        ):
            allow_l.addWidget(gate)

        self._allow_always_h = _allow_section("Even when you named it")
        self._allow_always_blurb = _allow_hint(
            "Naming the job is never enough for these. Mail and texts always "
            "ask. Uncheck programs to never ask."
        )
        allow_l.addWidget(self._allow_always_h)
        allow_l.addWidget(self._allow_always_blurb)
        self.confirm_send = QCheckBox("mail and texts")
        self.confirm_send.setChecked(True)
        self.confirm_send.setEnabled(False)
        self.confirm_send.setToolTip(
            "Every mail and text always asks. This cannot be turned off.\n"
            "Filament (testing) is exempt."
        )
        self.confirm_run = QCheckBox("programs in the project")
        self.confirm_run.setChecked(bool(agent.get("confirm_run", True)))
        self.confirm_run.setToolTip(
            "Running a project program still needs Allow when this is on."
        )
        allow_l.addWidget(self.confirm_send)
        allow_l.addWidget(self.confirm_run)
        self.ask_is_grant.toggled.connect(self._sync_allow_copy)
        self._sync_allow_copy()
        allow_l.addStretch(1)
        tabs.addTab(allow_tab, "allow")

    def _build_roots_tab(self: Any, tabs: QTabWidget) -> None:
        roots_tab = QWidget()
        roots_tab.setObjectName("SettingsTabBody")
        roots_tab.setAccessibleName("folders")
        roots_l = QVBoxLayout(roots_tab)
        roots_l.setContentsMargins(*space_box("inset", "plate", "inset", "inset"))
        roots_l.setSpacing(SPACE["gap"])
        roots_hint = QLabel(
            "Folders Arelis may read and write. "
            "When Arelis first opens, it asks you to choose the folder it may work in. "
            "Add a folder below. "
            "Changing a file still asks you first. A read-only folder cannot be changed."
        )
        roots_hint.setObjectName("SettingsHint")
        roots_hint.setWordWrap(True)
        roots_l.addWidget(roots_hint)

        self.roots_list = QListWidget()
        self.roots_list.setObjectName("SettingsList")
        self.roots_list.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if self._fusion_style is not None:
            self.roots_list.setStyle(self._fusion_style)
        self.roots_list.currentRowChanged.connect(self._on_root_selected)
        roots_l.addWidget(self.roots_list, stretch=1)

        root_form = QFormLayout()
        root_form.setSpacing(8)
        self.root_name = QLineEdit()
        self.root_name.setObjectName("SettingsField")
        self.root_name.setPlaceholderText("arelis")
        path_row = QHBoxLayout()
        self.root_path = QLineEdit()
        self.root_path.setObjectName("SettingsField")
        self.root_path.setPlaceholderText("your folder")
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_root_path)
        path_row.addWidget(self.root_path, stretch=1)
        path_row.addWidget(browse_btn)
        self.root_read_only = QCheckBox("Read-only")
        root_form.addRow("Name", self.root_name)
        root_form.addRow("Folder", path_row)
        root_form.addRow(self.root_read_only)
        roots_l.addLayout(root_form)

        root_btns = QHBoxLayout()
        add_btn = QPushButton("Add")
        update_btn = QPushButton("Update")
        remove_btn = QPushButton("Remove")
        add_btn.clicked.connect(self._add_root)
        update_btn.clicked.connect(self._update_root)
        remove_btn.clicked.connect(self._remove_root)
        root_btns.addWidget(add_btn)
        root_btns.addWidget(update_btn)
        root_btns.addWidget(remove_btn)
        root_btns.addStretch(1)
        roots_l.addLayout(root_btns)
        self._refresh_roots_list()
        tabs.addTab(roots_tab, "folders")

    @staticmethod
    def _load_roots(config: dict[str, Any]) -> list[dict[str, Any]]:
        workspace = config.get("workspace") or {}
        named = workspace.get("named_roots")
        if isinstance(named, list) and named:
            out: list[dict[str, Any]] = []
            for item in named:
                if not isinstance(item, dict):
                    continue
                out.append(
                    {
                        "name": str(item.get("name") or "").strip(),
                        "path": str(item.get("path") or "").strip(),
                        "read_only": bool(item.get("read_only", False)),
                    }
                )
            return out
        flat = workspace.get("roots") or ["."]
        loaded: list[dict[str, Any]] = []
        for item in flat:
            if isinstance(item, dict):
                loaded.append(
                    {
                        "name": str(item.get("name") or Path(str(item.get("path") or ".")).name),
                        "path": str(item.get("path") or ".").strip(),
                        "read_only": bool(item.get("read_only", False)),
                    }
                )
            else:
                p = str(item)
                loaded.append(
                    {"name": Path(p).name or "root", "path": p, "read_only": False}
                )
        return loaded or [{"name": "root", "path": ".", "read_only": False}]

    def _root_label(self: Any, entry: dict[str, Any]) -> str:
        ro = " [read-only]" if entry.get("read_only") else ""
        shown = ui_display_path(str(entry.get("path") or "")) or "?"
        return f"{entry.get('name') or '?'}, {shown}{ro}"

    def _editor_path(self: Any, stored: str) -> str:
        """Short form when saving it back lands on the same folder."""
        shown = ui_display_path(stored)
        try:
            if Path(expand_displayed_home(shown)).resolve() == Path(stored).resolve():
                return shown
        except OSError:
            return stored
        return stored

    def _refresh_roots_list(self: Any) -> None:
        self.roots_list.blockSignals(True)
        self.roots_list.clear()
        for entry in self._roots:
            self.roots_list.addItem(self._root_label(entry))
        self.roots_list.blockSignals(False)

    def _on_root_selected(self: Any, row: int) -> None:
        if row < 0 or row >= len(self._roots):
            return
        entry = self._roots[row]
        self.root_name.setText(str(entry.get("name") or ""))
        self.root_path.setText(self._editor_path(str(entry.get("path") or "")))
        self.root_read_only.setChecked(bool(entry.get("read_only")))

    def _browse_root_path(self: Any) -> None:
        start = self.root_path.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder", start)
        if chosen:
            self.root_path.setText(self._editor_path(chosen))

    def _draft_root(self: Any) -> dict[str, Any] | None:
        name = self.root_name.text().strip()
        path = expand_displayed_home(self.root_path.text().strip())
        if not name or not path:
            self.test_status.setText("Root needs a name and a path.")
            return None
        return {
            "name": name,
            "path": path,
            "read_only": self.root_read_only.isChecked(),
        }

    def _add_root(self: Any) -> None:
        entry = self._draft_root()
        if entry is None:
            return
        if any(r["name"] == entry["name"] for r in self._roots):
            self.test_status.setText(f"Root name `{entry['name']}` already exists.")
            return
        self._roots.append(entry)
        self._refresh_roots_list()
        self.roots_list.setCurrentRow(len(self._roots) - 1)
        self.test_status.setText(f"Added root `{entry['name']}`.")

    def _update_root(self: Any) -> None:
        row = self.roots_list.currentRow()
        if row < 0 or row >= len(self._roots):
            self.test_status.setText("Select a root to update.")
            return
        entry = self._draft_root()
        if entry is None:
            return
        for i, other in enumerate(self._roots):
            if i != row and other["name"] == entry["name"]:
                self.test_status.setText(f"Root name `{entry['name']}` already exists.")
                return
        self._roots[row] = entry
        self._refresh_roots_list()
        self.roots_list.setCurrentRow(row)
        self.test_status.setText(f"Updated root `{entry['name']}`.")

    def _remove_root(self: Any) -> None:
        row = self.roots_list.currentRow()
        if row < 0 or row >= len(self._roots):
            self.test_status.setText("Select a root to remove.")
            return
        if len(self._roots) <= 1:
            self.test_status.setText("Keep at least one workspace root.")
            return
        removed = self._roots.pop(row)
        self._refresh_roots_list()
        self.root_name.clear()
        self.root_path.clear()
        self.root_read_only.setChecked(False)
        self.test_status.setText(f"Removed root `{removed.get('name')}`.")

    def _sync_allow_copy(self: Any) -> None:
        """Headings follow the grant so the page describes the live gate."""
        from arelis.ui.theme import active_theme

        grant = self.ask_is_grant.isChecked()
        if active_theme() == "filament":
            self.ask_is_grant.setToolTip(
                "filament: the spoken ask is the grant. "
                "Mail and texts go. Deletes, Pay, and programs still pause."
            )
            self._allow_grant_blurb.setText(
                "filament: saying it is the grant. Mail and texts "
                "go. Only deletes, Pay, and programs still pause."
            )
            self._allow_local_h.setText("On her own")
            self._allow_local_blurb.setText(
                "Pause if she does this without you naming it. Uncheck to never ask."
            )
            return
        if grant:
            self.ask_is_grant.setToolTip(tr(
                "When on, a job you already named does not open Allow, "
                "except mail, texts, deletes, Pay, and programs."
            ))
            self._allow_grant_blurb.setText(tr(
                "A job you named skips Allow for pictures, files, seeing, "
                "and her window. Mail, texts, deletes, Pay, and programs "
                "still pause."
            ))
            self._allow_local_h.setText(tr("On her own"))
            self._allow_local_blurb.setText(tr(
                "Pause if she does this without you naming it. Uncheck to never ask."
            ))
        else:
            self.ask_is_grant.setToolTip(tr(
                "Off: every checked class shows Allow, even a job you named."
            ))
            self._allow_grant_blurb.setText(tr(
                "Every checked class shows Allow, even a job you named."
            ))
            self._allow_local_h.setText(tr("Pause every time"))
            self._allow_local_blurb.setText(tr(
                "A checked class always shows Allow. Uncheck to never ask."
            ))

    def _preset_allow_everything(self: Any) -> None:
        self.confirm_writes.setChecked(True)
        self.confirm_image.setChecked(True)
        self.confirm_browser.setChecked(True)
        self.confirm_desktop.setChecked(True)
        self.confirm_vision.setChecked(True)
        self.confirm_send.setChecked(True)
        self.confirm_run.setChecked(True)
        self.ask_is_grant.setChecked(False)
        self._sync_allow_copy()

    def _preset_allow_trust_local(self: Any) -> None:
        self.confirm_writes.setChecked(False)
        self.confirm_image.setChecked(False)
        self.confirm_browser.setChecked(False)
        self.confirm_desktop.setChecked(False)
        self.confirm_vision.setChecked(False)
        self.confirm_send.setChecked(True)
        self.confirm_run.setChecked(True)
        self.ask_is_grant.setChecked(True)
        self._sync_allow_copy()
