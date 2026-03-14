"""Parse markdown + YAML frontmatter + wikilinks."""

from __future__ import annotations

import re

import yaml  # type: ignore[import-untyped]


def parse_frontmatter(content: str) -> tuple[dict, str]:
    """Split YAML frontmatter from markdown body.

    Expects content in the format:
        ---
        key: value
        ---
        # Markdown body

    Args:
        content: The full markdown file content.

    Returns:
        A tuple of (metadata_dict, body_string).
        If no frontmatter is found, returns ({}, full_content).
    """
    if not content.startswith("---"):
        return {}, content

    # Find the closing --- delimiter
    end_idx = content.find("---", 3)
    if end_idx == -1:
        return {}, content

    yaml_block = content[3:end_idx].strip()
    body = content[end_idx + 3:].lstrip("\n")

    if not yaml_block:
        return {}, body

    metadata = yaml.safe_load(yaml_block)
    if metadata is None:
        metadata = {}

    return metadata, body


_WIKILINK_PATTERN = re.compile(r"\[\[([^\]]+)\]\]")


def extract_wikilinks(content: str) -> list[str]:
    """Find all [[link]] patterns in content.

    Args:
        content: The markdown content to search.

    Returns:
        A list of unique link targets (without brackets).
    """
    matches = _WIKILINK_PATTERN.findall(content)
    # Preserve order, deduplicate
    seen: set[str] = set()
    result: list[str] = []
    for match in matches:
        if match not in seen:
            seen.add(match)
            result.append(match)
    return result
