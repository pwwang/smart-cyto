"""HIVE (BeeNet) format detector."""

from pathlib import Path

FORMAT_INFO = {
    "name": "HIVE (BeeNet)",
    "description": "HIVE/BeeNet output: *TCM.tsv.gz + *ReadsQC.tsv",
    "extensions": [".tsv", ".tsv.gz"],
    "file_patterns": ["*TCM.tsv.gz", "*ReadsQC.tsv"],
}


def can_handle(path: str) -> bool:
    p = Path(path)
    if not p.is_dir():
        return False
    has_tcm = len(list(p.glob("*TCM.tsv.gz"))) > 0
    has_qc = len(list(p.glob("*ReadsQC.tsv"))) > 0
    return has_tcm and has_qc


def extract_sample_name(path: str) -> str:
    """Derive sample name from the TCM file prefix."""
    p = Path(path)
    tcm_files = list(p.glob("*TCM.tsv.gz"))
    if tcm_files:
        # e.g. "Sample1_TCM.tsv.gz" → "Sample1"
        name = tcm_files[0].name
        suffix = "_TCM.tsv.gz"
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return p.name
