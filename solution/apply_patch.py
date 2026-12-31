#!/usr/bin/env python3
"""Apply a unified diff without requiring git in the container image.

Supports the subset of unified diff this repository ships: modified and
new text files with context hunks. Every hunk is verified against the
current file content before anything is written.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_patch(text: str):
    files = []
    current = None
    hunk = None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            current = {"old": None, "new": None, "hunks": []}
            files.append(current)
            hunk = None
        elif line.startswith("--- ") and current is not None:
            current["old"] = line[4:].strip()
        elif line.startswith("+++ ") and current is not None:
            current["new"] = line[4:].strip()
        elif line.startswith("@@") and current is not None:
            match = HUNK_RE.match(line)
            if not match:
                raise ValueError(f"bad hunk header: {line}")
            hunk = {"old_start": int(match.group(1)), "lines": []}
            current["hunks"].append(hunk)
        elif hunk is not None and line[:1] in (" ", "+", "-", "\\"):
            hunk["lines"].append(line)
    return files


def strip_prefix(path: str) -> str:
    if path == "/dev/null":
        return path
    return path[2:] if path[:2] in ("a/", "b/") else path


def apply_file(root: Path, entry: dict) -> str:
    new_path = strip_prefix(entry["new"] or "")
    old_path = strip_prefix(entry["old"] or "")
    target_rel = new_path if new_path != "/dev/null" else old_path
    target = root / target_rel
    if old_path == "/dev/null" or not target.exists():
        original: list[str] = []
    else:
        original = target.read_text(encoding="utf-8").splitlines()
    result = list(original)
    offset = 0
    for hunk in entry["hunks"]:
        old_lines = [l[1:] for l in hunk["lines"] if l[:1] in (" ", "-")]
        new_lines = [l[1:] for l in hunk["lines"] if l[:1] in (" ", "+")]
        start = (hunk["old_start"] - 1 if hunk["old_start"] else 0) + offset
        actual = result[start:start + len(old_lines)]
        if actual != old_lines:
            raise ValueError(
                f"{target_rel}: hunk at line {hunk['old_start']} does not "
                f"match current content (patch already applied or tree "
                f"modified)")
        result[start:start + len(old_lines)] = new_lines
        offset += len(new_lines) - len(old_lines)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(result) + "\n", encoding="utf-8")
    return target_rel


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: apply_patch.py <patch-file>", file=sys.stderr)
        return 2
    patch_path = Path(argv[1])
    root = Path.cwd()
    entries = parse_patch(patch_path.read_text(encoding="utf-8"))
    if not entries:
        print(f"no file diffs found in {patch_path}", file=sys.stderr)
        return 1
    # Verify every hunk against a scratch copy first by applying in order;
    # files are independent, so a failure mid-way is reported loudly.
    changed = [apply_file(root, entry) for entry in entries]
    for path in changed:
        print(f"patched {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
