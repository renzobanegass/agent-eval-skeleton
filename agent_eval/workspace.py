"""Seed and inspect temporary command workspaces."""

import hashlib
import os
import stat
from pathlib import Path


def seed(root: Path, files: object) -> None:
    """Write relative UTF-8 text fixtures into an empty directory."""
    if isinstance(files, dict):
        for name, content in files.items():
            path = Path(str(name))
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise ValueError(f"invalid workspace seed path: {name!r}")
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")


def snapshot(root: Path) -> dict[str, str]:
    """Hash regular files without following links or blocking on named pipes."""

    def fail(error: OSError) -> None:
        raise error

    files = {}
    for folder, _, names, fd in os.fwalk(root, onerror=fail):
        for name in names:
            if stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
                    path = (Path(folder) / name).relative_to(root).as_posix()
                    files[path] = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(sorted(files.items()))
