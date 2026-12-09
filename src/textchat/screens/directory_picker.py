from pathlib import Path
from typing import Iterable

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button
from textual.widgets import DirectoryTree
from textual.widgets import Input
from textual.widgets import Label
from textual.widgets import Tree


class FolderTree(DirectoryTree):
    """A DirectoryTree that displays only folders (including dotfiles)."""

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        directories: list[Path] = []
        for path in paths:
            try:
                if path.is_dir():
                    directories.append(path)
            except OSError:
                continue
        return sorted(directories, key=lambda p: p.name.casefold())


def resolve_existing_directory(initial_path: str | Path | None) -> Path:
    """Walk up from *initial_path* to the closest existing directory or home."""
    if initial_path:
        candidate = Path(initial_path).expanduser()
        for current in (candidate, *candidate.parents):
            try:
                if current.is_dir():
                    return current
            except OSError:
                continue
    return Path.home()


class DirectoryPickerScreen(ModalScreen[str | None]):
    """Modal folder browser for choosing a chat logging directory."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, initial_path: str | Path | None = None) -> None:
        super().__init__()
        self.initial_input = str(initial_path).strip() if initial_path else ""
        self.current_root = resolve_existing_directory(initial_path)
        self.selected_path = self.initial_input or str(self.current_root)

    def compose(self) -> ComposeResult:
        with Vertical(id="dir-picker-dialog"):
            yield Label("Choose Log Folder", id="dir-picker-title", markup=False)
            with Horizontal(id="dir-picker-nav"):
                yield Button("Up", id="dir-up")
                yield Button("Home", id="dir-home")
            yield FolderTree(str(self.current_root), id="dir-picker-tree")
            yield Input(
                value=self.selected_path,
                placeholder="Folder path for chat logs",
                id="selected-directory",
            )
            with Horizontal(id="dir-picker-actions"):
                yield Button("Select folder", id="select-dir", variant="primary")
                yield Button("Cancel", id="cancel-dir")

    def on_mount(self) -> None:
        self.query_one("#dir-picker-tree", FolderTree).focus()

    def _set_root(self, new_root: Path) -> None:
        try:
            if not new_root.is_dir():
                return
        except OSError:
            return
        self.current_root = new_root
        tree = self.query_one("#dir-picker-tree", FolderTree)
        tree.path = str(new_root)
        self._set_selected(new_root)

    def _set_selected(self, path: Path) -> None:
        self.selected_path = str(path)
        self.query_one("#selected-directory", Input).value = self.selected_path

    def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        self._set_selected(event.path)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        data = event.node.data
        node_path = getattr(data, "path", None)
        if node_path is not None:
            self._set_selected(node_path)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit_selection()

    def _submit_selection(self) -> None:
        raw = self.query_one("#selected-directory", Input).value.strip()
        if not raw:
            self.notify("Folder path cannot be empty.")
            return
        self.dismiss(str(Path(raw).expanduser()))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "dir-up":
            parent = self.current_root.parent
            if parent != self.current_root:
                self._set_root(parent)
            return
        if event.button.id == "dir-home":
            self._set_root(Path.home())
            return
        if event.button.id == "select-dir":
            self._submit_selection()
            return
        if event.button.id == "cancel-dir":
            self.dismiss(None)
