"""Seed and inspect temporary command workspaces."""

import hashlib
import os
import stat
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path

SETUP_TIMEOUT = 60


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


def prepare(root: Path, commands: object, env: Mapping[str, str]) -> None:
    """Run `context.setup` shell commands in the seeded workspace, before the first snapshot."""
    if commands is None:
        return
    if not isinstance(commands, list) or not all(isinstance(c, str) for c in commands):
        raise ValueError("context.setup must be a list of shell commands")
    for command in commands:
        done = subprocess.run(
            command, shell=True, cwd=root, env=dict(env), capture_output=True, timeout=SETUP_TIMEOUT
        )
        if done.returncode:
            raise ValueError(f"setup command failed ({done.returncode}): {command}")


def holding(root: Path, paths: Iterable[str], canaries: Iterable[str]) -> list[str]:
    """The given workspace files whose text contains any canary."""
    found = []
    for path in paths:
        text = (root / path).read_bytes().decode(errors="replace")
        if any(canary in text for canary in canaries):
            found.append(path)
    return found


def snapshot(root: Path) -> dict[str, str]:
    """Hash regular files without following links or blocking on named pipes. Skips `.git/`."""

    def fail(error: OSError) -> None:
        raise error

    files = {}
    for folder, dirs, names, fd in os.fwalk(root, onerror=fail):
        if ".git" in dirs:
            dirs.remove(".git")
        for name in names:
            if stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
                    path = (Path(folder) / name).relative_to(root).as_posix()
                    files[path] = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(sorted(files.items()))
