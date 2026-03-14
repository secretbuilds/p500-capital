"""Atomic writes to knowledge/ directory."""

from __future__ import annotations

import os
import tempfile


def validate_path(path: str, base_dir: str) -> str:
    """Resolve and validate that path stays within base_dir.

    Prevents path traversal attacks by resolving the full path
    and checking it is a descendant of the base directory.

    Args:
        path: Relative or absolute path to validate.
        base_dir: The base directory that path must stay within.

    Returns:
        The resolved absolute path.

    Raises:
        ValueError: If the resolved path is outside base_dir.
    """
    resolved_base = os.path.realpath(base_dir)
    resolved_path = os.path.realpath(os.path.join(resolved_base, path))

    # Ensure the resolved path starts with the base directory
    if not resolved_path.startswith(resolved_base + os.sep) and resolved_path != resolved_base:
        raise ValueError(
            f"Path '{path}' resolves outside base directory '{base_dir}'"
        )

    return resolved_path


def write_atomic(filepath: str, content: str) -> None:
    """Write content to filepath atomically.

    Writes to a temporary file in the same directory, then renames
    to the target. This ensures the file is either fully written
    or not written at all.

    Args:
        filepath: The target file path.
        content: The content to write.
    """
    target_dir = os.path.dirname(filepath)
    if target_dir:
        os.makedirs(target_dir, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        dir=target_dir or ".",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.replace(tmp_path, filepath)
    except BaseException:
        # Clean up temp file on any failure
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
