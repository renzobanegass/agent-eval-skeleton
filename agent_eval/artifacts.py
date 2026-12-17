"""Read local JSON report artifacts safely."""

import json
from pathlib import Path
from typing import Any

Record = dict[str, Any]


def _child(directory: Path, name: str) -> Path:
    """Keep saved artifact references to a single, non-symlink path component."""
    path = directory / name
    if not name or name == ".." or Path(name).name != name or path.is_symlink():
        raise ValueError(f"unsafe report path: {name}")
    return path


def _read(path: Path) -> Record:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return data


def saved_transcript(directory: Path, reference: str) -> Record | None:
    """Resolve an attempt's transcript without following links or traversal paths."""
    folder, _, name = reference.partition("/")
    if folder != "transcripts" or not name.endswith(".json"):
        raise ValueError("invalid transcript path")
    path = _child(_child(directory, folder), name)
    if not path.exists():
        return None
    return _read(path)
