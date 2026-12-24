"""
Process docker/cleanup.list to remove build-time artefacts from the conda prefix.

The target prefix defaults to ``/opt/conda`` and can be overridden with the
``--base`` CLI flag or the ``SC_CLEANUP_BASE`` environment variable (CLI takes
precedence).

Manifest format (see cleanup.list for annotated examples):
  path/to/remove     — exact path relative to base; removed silently if present
  path/*/glob        — shell glob (* and ** supported); all matches are removed
  !path/to/keep      — exclusion: never remove this path even if matched above
  # comment          — ignored
  (blank line)       — ignored
"""

import argparse
import glob as _glob
import os
import shutil

DEFAULT_BASE = "/opt/conda"
HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "cleanup.list")


def _load_manifest(base, manifest=MANIFEST):
    exclusions = []
    patterns = []
    with open(manifest, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("!"):
                exclusions.append(
                    os.path.normpath(os.path.join(base, line[1:].rstrip("/")))
                )
            else:
                patterns.append(line)
    return exclusions, patterns


def _is_excluded(path, exclusions):
    norm = os.path.normpath(path)
    for exc in exclusions:
        if norm == exc or norm.startswith(exc + os.sep):
            return True
    return False


def _remove(path, exclusions):
    if _is_excluded(path, exclusions):
        return False
    try:
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
            return True
        if os.path.isdir(path):
            shutil.rmtree(path)
            return True
    except OSError:
        pass
    return False


def cleanup(base=None, manifest=MANIFEST):
    target_base = os.path.normpath(
        base or os.environ.get("SC_CLEANUP_BASE") or DEFAULT_BASE
    )
    exclusions, patterns = _load_manifest(target_base, manifest=manifest)
    removed = []
    for pattern in patterns:
        full = os.path.join(target_base, pattern)
        if "*" in pattern or "?" in pattern:
            # Sort by length descending so children are removed before parents,
            # preventing "already removed" errors when both parent and child match.
            matches = sorted(
                _glob.glob(full, recursive=True), key=len, reverse=True
            )
            for p in matches:
                if _remove(p, exclusions):
                    removed.append(p)
        else:
            if _remove(full, exclusions):
                removed.append(full)
    return removed


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Remove build-time artefacts listed in docker/cleanup.list."
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Target conda prefix (overrides SC_CLEANUP_BASE; default: /opt/conda).",
    )
    parser.add_argument(
        "--manifest",
        default=MANIFEST,
        help="Path to cleanup manifest file (default: docker/cleanup.list).",
    )
    args = parser.parse_args(argv)
    cleanup(base=args.base, manifest=args.manifest)


if __name__ == "__main__":
    main()
