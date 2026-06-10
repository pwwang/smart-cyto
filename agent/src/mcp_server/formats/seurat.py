"""Seurat format detector — detection only (no content reading)."""

from pathlib import Path

FORMAT_INFO = {
    "name": "Seurat",
    "description": "Seurat RDS or qs/qs2 object. Content reading requires R/rpy2.",
    "extensions": [".RDS", ".rds", ".qs", ".qs2"],
    "file_patterns": ["*.RDS", "*.rds", "*.qs", "*.qs2"],
}

_SEURAT_EXTENSIONS = {".rds", ".qs", ".qs2"}


def can_handle(path: str) -> bool:
    return Path(path).suffix.lower() in _SEURAT_EXTENSIONS


def extract_sample_name(path: str) -> str:
    return Path(path).stem
