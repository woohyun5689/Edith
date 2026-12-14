"""Portable file inventory and backup for the bundled desktop skills."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._paths import resolve_allowed_dirs
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _root(value: str, allowed: list[str]) -> Path:
    if not value:
        raise ValueError("An explicit folder is required.")
    root = Path(value).expanduser().resolve(strict=True)
    if allowed and not any(root.is_relative_to(Path(d).resolve()) for d in allowed):
        raise ValueError("Folder is outside the configured workspace.")
    if not root.is_dir():
        raise ValueError("Select an existing directory.")
    return root


def _files(root: Path):
    def regular(p: Path):
        info = p.lstat()
        return not stat.S_ISLNK(info.st_mode) and not (
            os.name == "nt"
            and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )

    def fail(error):
        raise error

    for folder, dirs, files in os.walk(root, onerror=fail, followlinks=False):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if regular(base / d))
        for name in sorted(files):
            entry = base / name
            if regular(entry) and entry.is_file():
                yield entry


@ToolRegistry.register("workspace_files")
class WorkspaceFilesTool(BaseTool):
    tool_id = "workspace_files"

    def __init__(self, allowed_dirs=None):
        self._allowed_dirs = allowed_dirs

    @property
    def spec(self):
        return ToolSpec(
            name=self.tool_id,
            description="List files, group duplicates, or create a new ZIP backup.",
            category="filesystem",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "duplicates", "backup"],
                    },
                    "directory": {"type": "string"},
                    "destination": {"type": "string"},
                },
                "required": ["action", "directory"],
            },
            required_capabilities=["file:read", "file:write"],
        )

    def execute(self, **params):
        try:
            allowed = resolve_allowed_dirs(self._allowed_dirs)
            root = _root(params.get("directory", ""), allowed)
            action = params.get("action")
            if action == "backup":
                target = _root(params.get("destination", ""), allowed)
                if target.is_relative_to(root):
                    raise ValueError(
                        "Choose a backup destination outside the source folder."
                    )
                name = f"backup-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:12]}.zip"
                tmp = target / (name + ".partial")
                try:
                    with zipfile.ZipFile(
                        tmp, "x", compression=zipfile.ZIP_DEFLATED
                    ) as archive:
                        for p in _files(root):
                            archive.write(p, str(p.relative_to(root)))
                    tmp.rename(target / name)
                finally:
                    tmp.unlink(missing_ok=True)
                content = str(target / name)
            elif action == "duplicates":
                sizes = defaultdict(list)
                for p in _files(root):
                    sizes[p.stat().st_size].append(p)
                duplicates = []
                for group in sizes.values():
                    if len(group) < 2:
                        continue
                    hashes = defaultdict(list)
                    for p in group:
                        digest = hashlib.sha256()
                        with p.open("rb") as stream:
                            for block in iter(lambda: stream.read(1024 * 1024), b""):
                                digest.update(block)
                        hashes[digest.hexdigest()].append(str(p.relative_to(root)))
                    duplicates.extend(
                        paths for paths in hashes.values() if len(paths) > 1
                    )
                content = json.dumps(duplicates, ensure_ascii=False)
            elif action == "list":
                content = json.dumps(
                    [str(p.relative_to(root)) for p in _files(root)], ensure_ascii=False
                )
            else:
                raise ValueError("Choose list, duplicates, or backup.")
            return ToolResult(tool_name=self.tool_id, success=True, content=content)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            return ToolResult(tool_name=self.tool_id, success=False, content=str(exc))
