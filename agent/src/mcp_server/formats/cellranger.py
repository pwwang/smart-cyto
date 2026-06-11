"""10X Genomics CellRanger format detector."""

from pathlib import Path

FORMAT_INFO = {
    "name": "10X Genomics (CellRanger)",
    "description": "CellRanger output: matrix.mtx + barcodes.tsv + features.tsv, or .h5 file",
    "extensions": [".h5", ".mtx", ".mtx.gz"],
    "file_patterns": ["matrix.mtx", "matrix.mtx.gz", "*.h5"],
}

_MTX_FILES = {"matrix.mtx", "matrix.mtx.gz"}
_BARCODES_FILES = {"barcodes.tsv", "barcodes.tsv.gz"}
_FEATURES_FILES = {"features.tsv", "features.tsv.gz", "genes.tsv", "genes.tsv.gz"}


def _has_files(directory: Path, names: set[str]) -> bool:
    """Check if directory contains any of the named files."""
    return (
        any((directory / name).exists() for name in names)
        or any(
            (directory / "filtered_feature_bc_matrix" / name).exists()
            for name in names
        )
        or any(
            (directory / "outs" / "filtered_feature_bc_matrix" / name).exists()
            for name in names
        )
    )


def can_handle(path: str) -> bool:

    p = Path(path)
    if p.is_dir():
        if (
            _has_files(p, _MTX_FILES)
            and _has_files(p, _BARCODES_FILES)
            and _has_files(p, _FEATURES_FILES)
        ):
            return True

        if _has_files(p, {"filtered_feature_bc_matrix.h5"}):
            return _is_10x_h5(path)

        return False

    if p.is_file() and p.suffix == ".h5":
        return _is_10x_h5(path)
    return False


def _is_10x_h5(path: str) -> bool:
    """Check if an HDF5 file has 10X Genomics structure."""
    try:
        import h5py

        with h5py.File(path, "r") as f:
            return "matrix" in f and any(
                k in f["matrix"] for k in ["barcodes", "data", "shape"]
            )
    except Exception:
        return False


def extract_sample_name(path: str) -> str:
    """Derive sample name from the directory or file name."""
    p = Path(path)
    if p.is_dir():
        return p.name
    # For .h5 files, strip the extension
    return p.stem
