"""Loom format detector."""

from pathlib import Path

FORMAT_INFO = {
    "name": "Loom",
    "description": "Loom file format (.loom) — HDF5-based single-cell expression data",
    "extensions": [".loom"],
    "file_patterns": ["*.loom"],
}


def can_handle(path: str) -> bool:
    p = Path(path)
    return p.is_file() and p.suffix == ".loom"


def extract_sample_name(path: str) -> str:
    return Path(path).stem
