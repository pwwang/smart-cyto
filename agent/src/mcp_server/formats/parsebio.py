"""ParseBio format detector."""

from pathlib import Path

FORMAT_INFO = {
    "name": "ParseBio",
    "description": "ParseBio output: all_genes.csv + cell_metadata.csv + matrix.mtx",
    "extensions": [".csv", ".mtx"],
    "file_patterns": ["all_genes.csv", "cell_metadata.csv", "matrix.mtx"],
}

_REQUIRED_FILES = ["all_genes.csv", "cell_metadata.csv", "matrix.mtx"]


def can_handle(path: str) -> bool:
    p = Path(path)
    if not p.is_dir():
        return False
    for fname in _REQUIRED_FILES:
        if not (p / fname).exists() and not (p / (fname + ".gz")).exists():
            return False
    return True


def extract_sample_name(path: str) -> str:
    return Path(path).name
