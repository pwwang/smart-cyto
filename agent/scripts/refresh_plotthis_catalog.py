#!/usr/bin/env python3
"""
Refresh the plotthis function parameter lists from the installed R package.

Usage:
    uv run python scripts/refresh_plotthis_catalog.py

Reads the existing ``src/mcp_server/plotthis/annotations.toml``, queries the
installed plotthis R package for current function signatures, updates the
``params`` field for each function, and writes the TOML back.

All hand-maintained fields (category, description, tags, param_glossary,
classification sets) are preserved.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import toml

AGENT_DIR = Path(__file__).resolve().parent.parent
TOML_PATH = AGENT_DIR / "src" / "mcp_server" / "plotthis" / "annotations.toml"

R_SCRIPT = r"""
library(plotthis)

funcs <- ls("package:plotthis")

skip <- c(
    "dim_example", "enrich_example", "enrich_multidb_example",
    "gsea_example", "palette_list", "words_excluded",
    "element_textbox", "palette_this", "show_palettes",
    "theme_blank", "theme_box", "theme_this"
)
plot_funcs <- setdiff(funcs, skip)

result <- list()
for (f in sort(plot_funcs)) {
    params <- names(formals(f))
    cat(sprintf("  %-25s %d params\n", f, length(params)))
    result[[f]] <- params
}

con <- file("PLOTTHIS_PARAMS_OUTPUT", "w")
writeLines(jsonlite::toJSON(result, auto_unbox = TRUE, pretty = TRUE), con)
close(con)
cat(sprintf("\nDiscovered %d functions\n", length(result)))
"""


def main() -> None:
    # 1. Read existing TOML
    if not TOML_PATH.exists():
        print(f"ERROR: {TOML_PATH} not found. Run this script from the agent/ directory.",
              file=sys.stderr)
        sys.exit(1)

    try:
        data = toml.loads(TOML_PATH.read_text())
    except toml.TomlDecodeError as e:
        print(f"ERROR: Failed to parse {TOML_PATH}: {e}", file=sys.stderr)
        sys.exit(1)

    existing_functions = {f["name"]: f for f in data.get("functions", [])}
    print(f"Read {len(existing_functions)} functions from TOML\n")

    # 2. Extract current params from R
    print("Extracting plotthis function signatures from R ...\n")

    result = subprocess.run(
        ["Rscript", "--no-save", "--no-restore", "-"],
        input=R_SCRIPT.replace("PLOTTHIS_PARAMS_OUTPUT", "plotthis_params_tmp.json"),
        capture_output=True,
        text=True,
        cwd=str(AGENT_DIR),
        timeout=60,
    )

    tmp_json = AGENT_DIR / "plotthis_params_tmp.json"

    if result.returncode != 0:
        print(f"ERROR: Rscript failed (exit {result.returncode})", file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        tmp_json.unlink(missing_ok=True)
        sys.exit(1)

    print(result.stdout)

    if not tmp_json.exists():
        print("ERROR: No JSON output produced. Is plotthis installed?", file=sys.stderr)
        sys.exit(1)

    discovered = json.loads(tmp_json.read_text())
    tmp_json.unlink()

    # 3. Merge: update params, keep everything else
    updated = 0
    new_funcs = 0

    for name, params in discovered.items():
        if name in existing_functions:
            existing_functions[name]["params"] = params
            updated += 1
        else:
            # New function discovered — add with minimal metadata
            existing_functions[name] = {
                "name": name,
                "category": "Uncategorized",
                "description": f"(Auto-discovered) {name} — update description in annotations.toml",
                "tags": [],
                "params": params,
            }
            new_funcs += 1
            print(f"  NEW: {name} ({len(params)} params) — add category/description/tags")

    # Rebuild function list in original order, appending new ones
    original_names = [f["name"] for f in data.get("functions", [])]
    new_names = [n for n in discovered if n not in existing_functions]
    # Update original entries
    data["functions"] = [existing_functions[n] for n in original_names if n in discovered]
    # Append new entries
    data["functions"].extend([existing_functions[n] for n in new_names])

    # 4. Write back
    TOML_PATH.write_text(toml.dumps(data))
    print(f"\nUpdated: {updated} functions")
    if new_funcs:
        print(f"New:     {new_funcs} functions (marked Uncategorized)")
    print(f"Written to: {TOML_PATH}")
    print(f"File size: {TOML_PATH.stat().st_size:,} bytes")
    print("Done.")


if __name__ == "__main__":
    main()
