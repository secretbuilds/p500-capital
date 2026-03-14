"""Tests for the FileManager widget (knowledge directory browser)."""

from __future__ import annotations

import pytest
from pathlib import Path

from textual.app import App, ComposeResult
from textual.widgets import DirectoryTree, Static

from p500.tui.sidebar_files import FileManager


class FileManagerApp(App[None]):
    """Minimal app that mounts a FileManager for testing."""

    def __init__(self, knowledge_dir: str) -> None:
        super().__init__()
        self._knowledge_dir = knowledge_dir

    def compose(self) -> ComposeResult:
        yield FileManager(self._knowledge_dir, id="file-manager")


def _create_knowledge_tree(tmp_path: Path) -> Path:
    """Create a minimal knowledge/ directory structure for testing."""
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    (knowledge / "strategies").mkdir()
    (knowledge / "risk").mkdir()
    (knowledge / "markets").mkdir()
    (knowledge / "strategies" / "synth-edge.md").write_text("# Synth Edge\nDetails here.")
    (knowledge / "risk" / "position-sizing.md").write_text("# Position Sizing\nKelly criterion.")
    (knowledge / "markets" / "polymarket.md").write_text("# Polymarket\nEquity mapping.")
    (knowledge / "index.md").write_text("# Knowledge Index\nTop-level file.")
    return knowledge


@pytest.mark.asyncio
class TestFileManagerMount:
    """Verify FileManager mounts without error."""

    async def test_mounts_without_error(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            fm = app.query_one("#file-manager", FileManager)
            assert fm is not None

    async def test_directory_tree_present(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            tree = app.query_one("#knowledge-tree", DirectoryTree)
            assert tree is not None

    async def test_content_area_present(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            content = app.query_one("#file-content", Static)
            assert content is not None

    async def test_path_header_present(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            header = app.query_one("#file-path-header", Static)
            assert header is not None


@pytest.mark.asyncio
class TestFileManagerDirectoryTree:
    """Verify DirectoryTree shows files from knowledge/."""

    async def test_tree_root_is_knowledge_dir(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            tree = app.query_one("#knowledge-tree", DirectoryTree)
            assert Path(str(tree.path)) == knowledge

    async def test_set_knowledge_dir(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        alt_dir = tmp_path / "alt_knowledge"
        alt_dir.mkdir()
        (alt_dir / "readme.md").write_text("# Alt")

        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            fm = app.query_one("#file-manager", FileManager)
            fm.set_knowledge_dir(str(alt_dir))
            tree = app.query_one("#knowledge-tree", DirectoryTree)
            assert Path(str(tree.path)) == alt_dir

    async def test_refresh_tree_does_not_raise(self, tmp_path: Path) -> None:
        knowledge = _create_knowledge_tree(tmp_path)
        app = FileManagerApp(str(knowledge))
        async with app.run_test():
            fm = app.query_one("#file-manager", FileManager)
            fm.refresh_tree()  # Should not raise
