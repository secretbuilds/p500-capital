"""SkillGraph: read/write markdown knowledge base."""

from __future__ import annotations

import os

from p500.memory.reader import parse_frontmatter
from p500.memory.writer import validate_path, write_atomic


class SkillGraph:
    """Markdown-based knowledge graph with path-safe I/O.

    The Director reads from and writes to this knowledge base to learn
    and remember strategies, market patterns, and risk insights.
    All files live under a single knowledge directory.
    """

    def __init__(self, knowledge_dir: str = "knowledge") -> None:
        """Initialize the skill graph.

        Args:
            knowledge_dir: Base directory for all knowledge files.
        """
        self._base_dir = os.path.realpath(knowledge_dir)

    def read_node(self, path: str) -> str:
        """Read a markdown file's content.

        Args:
            path: Path relative to knowledge_dir.

        Returns:
            The file content as a string.

        Raises:
            FileNotFoundError: If the file does not exist.
            ValueError: If the path escapes the knowledge directory.
        """
        resolved = validate_path(path, self._base_dir)
        if not os.path.isfile(resolved):
            raise FileNotFoundError(f"Knowledge node not found: {path}")
        with open(resolved) as f:
            return f.read()

    def list_nodes(self, category: str | None = None) -> list[str]:
        """List markdown files, optionally filtered by subdirectory.

        Args:
            category: If provided, only list files under this subdirectory.

        Returns:
            Sorted list of relative paths to .md files.
        """
        search_dir = self._base_dir
        if category is not None:
            search_dir = os.path.join(self._base_dir, category)

        if not os.path.isdir(search_dir):
            return []

        result: list[str] = []
        for dirpath, _dirnames, filenames in os.walk(search_dir):
            for fname in filenames:
                if fname.endswith(".md"):
                    full = os.path.join(dirpath, fname)
                    rel = os.path.relpath(full, self._base_dir)
                    result.append(rel)

        return sorted(result)

    def write_node(self, path: str, content: str) -> None:
        """Atomically write a markdown file.

        Creates parent directories if needed. Path is validated
        to prevent directory traversal.

        Args:
            path: Path relative to knowledge_dir.
            content: The markdown content to write.

        Raises:
            ValueError: If the path escapes the knowledge directory.
        """
        resolved = validate_path(path, self._base_dir)
        write_atomic(resolved, content)

    def get_index(self) -> str:
        """Return the content of the knowledge index file.

        Returns:
            The content of index.md.

        Raises:
            FileNotFoundError: If index.md does not exist.
        """
        return self.read_node("index.md")

    def search(self, query: str, max_results: int = 10) -> list[dict]:
        """Keyword search across all markdown files.

        Performs case-insensitive matching of the query against
        file contents and titles.

        Args:
            query: The search query string.
            max_results: Maximum number of results to return.

        Returns:
            List of dicts with keys: path, title, snippet, score.
            Sorted by score descending.
        """
        query_lower = query.lower()
        query_terms = query_lower.split()
        results: list[dict] = []

        for node_path in self.list_nodes():
            content = self.read_node(node_path)
            content_lower = content.lower()

            # Score: count of query term occurrences
            score = sum(content_lower.count(term) for term in query_terms)
            if score == 0:
                continue

            # Extract title from first heading or frontmatter
            title = _extract_title(content, node_path)

            # Build snippet: first line containing a match
            snippet = _build_snippet(content, query_terms)

            results.append({
                "path": node_path,
                "title": title,
                "snippet": snippet,
                "score": score,
            })

        # Sort by score descending, then path ascending for stability
        results.sort(key=lambda r: (-r["score"], r["path"]))
        return results[:max_results]


def _extract_title(content: str, fallback_path: str) -> str:
    """Extract the first markdown heading or use frontmatter description."""
    meta, body = parse_frontmatter(content)
    if meta.get("description"):
        return meta["description"]

    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()

    return os.path.splitext(os.path.basename(fallback_path))[0]


def _build_snippet(content: str, query_terms: list[str]) -> str:
    """Build a snippet from the first line containing a query term."""
    for line in content.splitlines():
        line_lower = line.lower()
        if any(term in line_lower for term in query_terms):
            snippet = line.strip()
            if len(snippet) > 120:
                return snippet[:117] + "..."
            return snippet
    return ""
