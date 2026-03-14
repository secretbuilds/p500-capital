"""FileManager: knowledge directory browser widget."""

from __future__ import annotations

from pathlib import Path

from textual.app import ComposeResult
from textual.widget import Widget
from textual.widgets import DirectoryTree, Static


class FileManager(Widget):
    """Left sidebar widget for browsing the knowledge/ directory.

    Displays a DirectoryTree of the knowledge base. When a file is selected,
    its content is shown in a read-only Static area below the tree.
    """

    DEFAULT_CSS = """
    FileManager {
        height: 100%;
        padding: 0;
    }

    FileManager #knowledge-tree {
        height: 1fr;
        min-height: 6;
    }

    FileManager #file-path-header {
        height: 1;
        background: #24283b;
        color: #bb9af7;
        text-style: bold;
        padding: 0 1;
    }

    FileManager #file-content {
        height: 1fr;
        min-height: 4;
        padding: 0 1;
        overflow-y: auto;
        color: #a9b1d6;
    }
    """

    def __init__(
        self,
        knowledge_dir: str | Path = "knowledge",
        *,
        name: str | None = None,
        id: str | None = None,
        classes: str | None = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self._knowledge_dir = Path(knowledge_dir)

    def compose(self) -> ComposeResult:
        yield DirectoryTree(str(self._knowledge_dir), id="knowledge-tree")
        yield Static("", id="file-path-header")
        yield Static("Select a file to view its content.", id="file-content")

    def on_directory_tree_file_selected(
        self, event: DirectoryTree.FileSelected
    ) -> None:
        """Handle file selection — display file content below the tree."""
        file_path = event.path
        path_header = self.query_one("#file-path-header", Static)
        content_area = self.query_one("#file-content", Static)

        try:
            text = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            path_header.update(f"Error: {file_path.name}")
            content_area.update(f"Could not read file: {exc}")
            return

        # Show path relative to knowledge dir for brevity
        try:
            relative = file_path.relative_to(self._knowledge_dir)
        except ValueError:
            relative = Path(file_path.name)

        path_header.update(f" {relative}")
        content_area.update(text)

    def refresh_tree(self) -> None:
        """Reload directory tree (for when Director writes new files)."""
        tree = self.query_one("#knowledge-tree", DirectoryTree)
        tree.reload()

    def set_knowledge_dir(self, path: str | Path) -> None:
        """Set base directory and reload the tree."""
        self._knowledge_dir = Path(path)
        tree = self.query_one("#knowledge-tree", DirectoryTree)
        tree.path = self._knowledge_dir
        tree.reload()
