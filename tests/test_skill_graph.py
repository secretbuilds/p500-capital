"""Tests for the SkillGraph markdown knowledge base."""

import os
import tempfile

import pytest

from p500.memory.reader import extract_wikilinks, parse_frontmatter
from p500.memory.skill_graph import SkillGraph
from p500.memory.writer import validate_path, write_atomic


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def knowledge_dir(tmp_path):
    """Create a temporary knowledge directory with seed files."""
    kdir = tmp_path / "knowledge"
    kdir.mkdir()

    # index.md
    (kdir / "index.md").write_text(
        "---\ndescription: Knowledge base index\ntags: [index]\n---\n"
        "# Index\n\n- [[strategies/synth-edge]]\n- [[risk/position-sizing]]\n"
    )

    # strategies/
    (kdir / "strategies").mkdir()
    (kdir / "strategies" / "synth-edge.md").write_text(
        "---\ndescription: Synth edge strategy\ntags: [strategy, edge]\n---\n"
        "# Synth Edge\n\nExploit mispricing between prediction markets.\n"
    )

    # risk/
    (kdir / "risk").mkdir()
    (kdir / "risk" / "position-sizing.md").write_text(
        "---\ndescription: Kelly criterion sizing\ntags: [risk, kelly]\n---\n"
        "# Position Sizing\n\nUse fractional Kelly for safety.\n"
    )

    return str(kdir)


@pytest.fixture()
def graph(knowledge_dir):
    """Return a SkillGraph pointed at the temp knowledge dir."""
    return SkillGraph(knowledge_dir=knowledge_dir)


# ---------------------------------------------------------------------------
# SkillGraph.read_node
# ---------------------------------------------------------------------------


class TestReadNode:
    """Tests for reading knowledge nodes."""

    def test_read_existing_file(self, graph):
        """read_node returns file content for an existing file."""
        content = graph.read_node("index.md")
        assert "# Index" in content
        assert "strategies/synth-edge" in content

    def test_read_nonexistent_file_raises(self, graph):
        """read_node raises FileNotFoundError for missing files."""
        with pytest.raises(FileNotFoundError):
            graph.read_node("does-not-exist.md")

    def test_read_nested_file(self, graph):
        """read_node can read files in subdirectories."""
        content = graph.read_node("strategies/synth-edge.md")
        assert "Synth Edge" in content


# ---------------------------------------------------------------------------
# SkillGraph.list_nodes
# ---------------------------------------------------------------------------


class TestListNodes:
    """Tests for listing knowledge nodes."""

    def test_list_all_files(self, graph):
        """list_nodes without category returns all .md files."""
        nodes = graph.list_nodes()
        assert len(nodes) >= 3
        assert "index.md" in nodes
        assert "strategies/synth-edge.md" in nodes
        assert "risk/position-sizing.md" in nodes

    def test_list_filtered_by_category(self, graph):
        """list_nodes with category filters to that subdirectory."""
        nodes = graph.list_nodes(category="risk")
        assert len(nodes) == 1
        assert "risk/position-sizing.md" in nodes

    def test_list_empty_category(self, graph, knowledge_dir):
        """list_nodes with nonexistent category returns empty list."""
        nodes = graph.list_nodes(category="nonexistent")
        assert nodes == []


# ---------------------------------------------------------------------------
# SkillGraph.write_node
# ---------------------------------------------------------------------------


class TestWriteNode:
    """Tests for writing knowledge nodes."""

    def test_write_new_file(self, graph, knowledge_dir):
        """write_node creates a new file with correct content."""
        content = "---\ndescription: Test\ntags: [test]\n---\n# Test Node\n"
        graph.write_node("test-node.md", content)

        written = open(os.path.join(knowledge_dir, "test-node.md")).read()
        assert written == content

    def test_write_creates_subdirectory(self, graph, knowledge_dir):
        """write_node creates parent directories if needed."""
        content = "# Deep Node\n"
        graph.write_node("deep/nested/file.md", content)

        filepath = os.path.join(knowledge_dir, "deep", "nested", "file.md")
        assert os.path.exists(filepath)
        assert open(filepath).read() == content

    def test_write_path_traversal_raises(self, graph):
        """write_node raises ValueError on path traversal attempts."""
        with pytest.raises(ValueError, match="outside"):
            graph.write_node("../../etc/passwd", "malicious content")

    def test_write_path_traversal_dotdot_in_middle(self, graph):
        """write_node raises ValueError on embedded .. traversal."""
        with pytest.raises(ValueError, match="outside"):
            graph.write_node("strategies/../../etc/passwd", "malicious")


# ---------------------------------------------------------------------------
# SkillGraph.search
# ---------------------------------------------------------------------------


class TestSearch:
    """Tests for keyword search across files."""

    def test_search_finds_matching_files(self, graph):
        """search returns results matching the keyword."""
        results = graph.search("Kelly")
        assert len(results) >= 1
        paths = [r["path"] for r in results]
        assert "risk/position-sizing.md" in paths

    def test_search_returns_dict_format(self, graph):
        """search results contain path, title, snippet, score."""
        results = graph.search("Kelly")
        assert len(results) >= 1
        result = results[0]
        assert "path" in result
        assert "title" in result
        assert "snippet" in result
        assert "score" in result

    def test_search_respects_max_results(self, graph):
        """search limits results to max_results."""
        results = graph.search("the", max_results=1)
        assert len(results) <= 1

    def test_search_no_matches(self, graph):
        """search returns empty list for unmatched queries."""
        results = graph.search("xyzzy_nonexistent_term_42")
        assert results == []


# ---------------------------------------------------------------------------
# SkillGraph.get_index
# ---------------------------------------------------------------------------


class TestGetIndex:
    """Tests for reading the index file."""

    def test_get_index_returns_content(self, graph):
        """get_index returns the content of index.md."""
        content = graph.get_index()
        assert "# Index" in content
        assert "strategies/synth-edge" in content


# ---------------------------------------------------------------------------
# reader: parse_frontmatter
# ---------------------------------------------------------------------------


class TestParseFrontmatter:
    """Tests for YAML frontmatter parsing."""

    def test_splits_yaml_from_body(self):
        """parse_frontmatter separates YAML metadata from body."""
        content = (
            "---\ndescription: Test doc\ntags: [a, b]\n---\n"
            "# Title\n\nBody text here.\n"
        )
        meta, body = parse_frontmatter(content)
        assert meta["description"] == "Test doc"
        assert meta["tags"] == ["a", "b"]
        assert "# Title" in body
        assert "Body text here." in body

    def test_no_frontmatter_returns_empty_dict(self):
        """Content without frontmatter returns empty metadata."""
        content = "# Just a title\n\nNo frontmatter here.\n"
        meta, body = parse_frontmatter(content)
        assert meta == {}
        assert "# Just a title" in body

    def test_empty_frontmatter(self):
        """Empty frontmatter block returns empty dict."""
        content = "---\n---\n# Title\n"
        meta, body = parse_frontmatter(content)
        assert meta == {} or meta is None
        assert "# Title" in body


# ---------------------------------------------------------------------------
# reader: extract_wikilinks
# ---------------------------------------------------------------------------


class TestExtractWikilinks:
    """Tests for wikilink extraction."""

    def test_finds_wikilinks(self):
        """extract_wikilinks finds [[link]] patterns."""
        content = "See [[strategies/synth-edge]] and [[risk/position-sizing]].\n"
        links = extract_wikilinks(content)
        assert "strategies/synth-edge" in links
        assert "risk/position-sizing" in links

    def test_no_wikilinks(self):
        """extract_wikilinks returns empty for content without links."""
        content = "No links here, just text.\n"
        links = extract_wikilinks(content)
        assert links == []

    def test_duplicate_wikilinks(self):
        """extract_wikilinks returns unique links."""
        content = "Link [[a]] and [[a]] again.\n"
        links = extract_wikilinks(content)
        assert links.count("a") == 1


# ---------------------------------------------------------------------------
# writer: validate_path
# ---------------------------------------------------------------------------


class TestValidatePath:
    """Tests for path validation."""

    def test_valid_path_resolves(self, knowledge_dir):
        """validate_path returns resolved path for valid input."""
        result = validate_path("index.md", knowledge_dir)
        assert result == os.path.join(knowledge_dir, "index.md")

    def test_blocks_traversal(self, knowledge_dir):
        """validate_path raises ValueError for ../../../etc/passwd."""
        with pytest.raises(ValueError, match="outside"):
            validate_path("../../../etc/passwd", knowledge_dir)

    def test_blocks_absolute_path(self, knowledge_dir):
        """validate_path raises ValueError for absolute paths outside base."""
        with pytest.raises(ValueError, match="outside"):
            validate_path("/etc/passwd", knowledge_dir)


# ---------------------------------------------------------------------------
# writer: write_atomic
# ---------------------------------------------------------------------------


class TestWriteAtomic:
    """Tests for atomic file writing."""

    def test_file_fully_written(self, tmp_path):
        """write_atomic writes content completely."""
        filepath = str(tmp_path / "test.md")
        content = "# Test\n\nFull content here.\n"
        write_atomic(filepath, content)

        assert open(filepath).read() == content

    def test_creates_parent_directories(self, tmp_path):
        """write_atomic creates parent dirs if needed."""
        filepath = str(tmp_path / "a" / "b" / "test.md")
        write_atomic(filepath, "content")

        assert os.path.exists(filepath)
        assert open(filepath).read() == "content"
