"""Apply a unified diff using only the Python standard library.

The offline container image ships no version control or patch binary,
so the solve entrypoint relies on this small applier. It verifies every
context and removal line before writing, and refuses a patch whose
context does not match the tree it is applied to.
"""

import pathlib
import re
import sys

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_patch(text):
    """Split unified diff text into per-file hunk lists."""
    files = []
    current = None
    hunk = None
    for line in text.splitlines(keepends=True):
        if line.startswith("--- "):
            current = {"old_path": line[4:].strip(), "new_path": None, "hunks": []}
            files.append(current)
            hunk = None
        elif line.startswith("+++ ") and current is not None:
            current["new_path"] = line[4:].strip()
        elif line.startswith("@@ ") and current is not None:
            match = HUNK_RE.match(line)
            if not match:
                raise ValueError("unreadable hunk header: %s" % line.strip())
            hunk = {
                "old_start": int(match.group(1)),
                "old_count": int(match.group(2) or 1),
                "new_start": int(match.group(3)),
                "new_count": int(match.group(4) or 1),
                "lines": [],
            }
            current["hunks"].append(hunk)
        elif hunk is not None and line[:1] in (" ", "+", "-", "\\"):
            hunk["lines"].append(line)
        elif line.strip() == "":
            continue
        else:
            raise ValueError("unexpected patch line: %s" % line.strip())
    for entry in files:
        if not entry["new_path"] or not entry["hunks"]:
            raise ValueError("incomplete patch entry for %s" % entry["old_path"])
    return files


def strip_prefix(path):
    for prefix in ("a/", "b/"):
        if path.startswith(prefix):
            return path[len(prefix):]
    return path


def apply_file_patch(root, entry):
    rel = strip_prefix(entry["new_path"])
    target = root / rel
    original = target.read_text(encoding="utf-8").splitlines(keepends=True)
    result = []
    cursor = 0
    for hunk in entry["hunks"]:
        start = hunk["old_start"] - 1 if hunk["old_count"] else hunk["old_start"]
        if start < cursor:
            raise ValueError("overlapping hunks in %s" % rel)
        result.extend(original[cursor:start])
        cursor = start
        for line in hunk["lines"]:
            marker, content = line[0], line[1:]
            if marker == "\\":
                continue
            if marker in (" ", "-"):
                if cursor >= len(original) or original[cursor] != content:
                    raise ValueError(
                        "patch context mismatch in %s near line %d" % (rel, cursor + 1))
                cursor += 1
                if marker == " ":
                    result.append(content)
            elif marker == "+":
                result.append(content)
    result.extend(original[cursor:])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(result), encoding="utf-8")
    return rel


def apply_patch(patch_path, root):
    root = pathlib.Path(root)
    entries = parse_patch(pathlib.Path(patch_path).read_text(encoding="utf-8"))
    changed = []
    # Validate every file first by applying to in-memory copies through
    # a dry pass on copies, so a bad patch leaves the tree untouched.
    staged = {}
    for entry in entries:
        rel = strip_prefix(entry["new_path"])
        staged[rel] = (root / rel).read_text(encoding="utf-8")
    try:
        for entry in entries:
            changed.append(apply_file_patch(root, entry))
    except Exception:
        for rel, text in staged.items():
            (root / rel).write_text(text, encoding="utf-8")
        raise
    return changed


def main(argv):
    if len(argv) != 3:
        print("usage: apply_patch.py PATCH ROOT", file=sys.stderr)
        return 2
    changed = apply_patch(argv[1], argv[2])
    for rel in changed:
        print("patched %s" % rel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
