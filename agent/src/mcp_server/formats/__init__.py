"""Format registry and dispatch."""

from src.mcp_server.formats import cellranger, loom_, parsebio, hive, seurat

# Ordered list of (FormatInfo, reader_module) tuples.
# Order matters: more specific checks first to avoid false positives.
FORMATS: list[tuple[dict, object]] = [
    (cellranger.FORMAT_INFO, cellranger),
    (loom_.FORMAT_INFO, loom_),
    (parsebio.FORMAT_INFO, parsebio),
    (hive.FORMAT_INFO, hive),
    (seurat.FORMAT_INFO, seurat),
]


def detect_format(path: str) -> tuple[object, str] | None:
    """Detect which format reader can handle the given path.

    Returns (reader_module, format_name) or None.
    """
    for info, reader in FORMATS:
        if reader.can_handle(path):
            return reader, info["name"]
    return None
