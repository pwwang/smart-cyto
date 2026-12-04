"""Pure helpers for GEO dataset discovery and preparation (no FastMCP).

Everything here is synchronous and import-safe: no network or filesystem access
happens at import time. Network calls go through small module-level functions
(``_get_text`` / ``download_to``) so tests can monkeypatch them.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

# ---------------------------------------------------------------------------
# Accession parsing
# ---------------------------------------------------------------------------

_ACC_RE = re.compile(r"^\s*(GSE\d+)\s*$", re.IGNORECASE)


def parse_accession(value: str | None) -> str | None:
    """``gse356151`` / `` GSE356151 `` -> ``GSE356151``; anything else -> None.

    Only ``GSE\\d+`` matches, so a filesystem path never parses as an accession.
    """
    if not isinstance(value, str):
        return None
    m = _ACC_RE.match(value)
    return m.group(1).upper() if m else None


# ---------------------------------------------------------------------------
# File classification (shared by discovery and preparation)
# ---------------------------------------------------------------------------

_MTX_ROLE_SUFFIXES = {
    "matrix": ("matrix.mtx", "matrix.mtx.gz"),
    "barcodes": ("barcodes.tsv", "barcodes.tsv.gz"),
    "features": ("features.tsv", "features.tsv.gz", "genes.tsv", "genes.tsv.gz"),
}

# Order matters: the specific ``_filtered_feature_bc_matrix.h5`` suffix must be
# tried before the bare ``.h5``.
_FILE_ROLE_SUFFIXES = (
    "_filtered_feature_bc_matrix.h5",
    "_matrix.mtx.gz",
    "_matrix.mtx",
    "_barcodes.tsv.gz",
    "_barcodes.tsv",
    "_features.tsv.gz",
    "_features.tsv",
    "_genes.tsv.gz",
    "_genes.tsv",
    ".h5",
)


def _is_h5(name: str) -> bool:
    return name.endswith(".h5")


def _mtx_role(name: str) -> str | None:
    for role, suffixes in _MTX_ROLE_SUFFIXES.items():
        if any(name.endswith(s) for s in suffixes):
            return role
    return None


def _is_matrix_file(name: str) -> bool:
    """True for a file that carries a sample's expression matrix."""
    return _is_h5(name) or _mtx_role(name) is not None


def _is_archive(name: str) -> bool:
    return name.endswith((".zip", ".tar", ".tar.gz", ".tgz"))


def classify_files(files: list[dict]) -> dict:
    """Classify a GEO suppl listing into per-file kinds plus a ``loadable`` flag.

    ``loadable`` is True when the set contains a 10x h5 file or a complete mtx
    triplet (matrix + barcodes + features).
    """
    kinds = {"10x_h5": [], "mtx": [], "archive": [], "other": []}
    total = 0
    for f in files:
        name = f["name"] if isinstance(f, dict) else f
        if isinstance(f, dict):
            total += int(f.get("bytes") or 0)
        if _is_h5(name):
            kinds["10x_h5"].append(name)
        elif _mtx_role(name):
            kinds["mtx"].append(name)
        elif _is_archive(name):
            kinds["archive"].append(name)
        else:
            kinds["other"].append(name)

    roles = {_mtx_role(n) for n in kinds["mtx"]}
    complete_mtx = {"matrix", "barcodes", "features"} <= roles
    kinds["total_bytes"] = total
    kinds["loadable"] = bool(kinds["10x_h5"]) or complete_mtx
    return kinds


# ---------------------------------------------------------------------------
# Sample grouping
# ---------------------------------------------------------------------------


def _file_stem(name: str, accession: str) -> str:
    """Name with the accession prefix and the matrix-file role suffix stripped.

    ``GSE356151_Foxd3_WT_filtered_feature_bc_matrix.h5`` -> ``Foxd3_WT``.
    """
    s = name
    if accession and s.startswith(accession + "_"):
        s = s[len(accession) + 1:]
    for suf in _FILE_ROLE_SUFFIXES:
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s


def _full_stem(name: str, accession: str) -> str:
    """Name with the accession prefix and the file extension(s) stripped."""
    s = name
    if accession and s.startswith(accession + "_"):
        s = s[len(accession) + 1:]
    for _ in range(2):
        for ext in (".gz", ".tsv", ".mtx", ".h5", ".csv", ".loom"):
            if s.endswith(ext):
                s = s[: -len(ext)]
                break
        else:
            break
    return s


def _common_token_prefix(stems: list[str]) -> str:
    """The longest ``_``-delimited prefix shared by all stems, ending at ``_``."""
    if not stems:
        return ""
    splits = [s.split("_") for s in stems]
    common: list[str] = []
    for parts in zip(*splits):
        if len(set(parts)) == 1:
            common.append(parts[0])
        else:
            break
    return "_".join(common) + ("_" if common else "")


def _primary_matrix_count(names: list[str]) -> int:
    return sum(1 for n in names if _is_h5(n) or _mtx_role(n) == "matrix")


def group_samples(files: list, accession: str) -> list[dict]:
    """Group a series' suppl files into ``[{"sample", "files"}, ...]``.

    Only matrix-carrying files are considered. The accession prefix, any prefix
    shared by all samples (e.g. a gene name) and the matrix-file suffix are
    stripped to derive the sample name. Two matrix files that would collapse
    onto the same sample keep their full stems instead of silently overwriting.
    """
    names = [f["name"] if isinstance(f, dict) else f for f in files]
    matrix = [n for n in names if _is_matrix_file(n)]

    by_stem: dict[str, list[str]] = {}
    for n in matrix:
        by_stem.setdefault(_file_stem(n, accession), []).append(n)

    stems = sorted(by_stem)
    prefix = _common_token_prefix(stems) if len(stems) > 1 else ""
    result: list[dict] = []
    seen: set[str] = set()
    for stem in stems:
        sample = stem[len(prefix):] if prefix and stem.startswith(prefix) else stem
        if not sample:
            sample = stem
        files = by_stem[stem]
        if sample in seen or _primary_matrix_count(files) > 1:
            for n in files:
                result.append({"sample": _full_stem(n, accession), "files": [n]})
            continue
        seen.add(sample)
        result.append({"sample": sample, "files": files})
    return result


# ---------------------------------------------------------------------------
# Direct-loadability predicate (the loader contract, mirrored in Python)
# ---------------------------------------------------------------------------


def _is_10x_h5(path: str) -> bool:
    """True if an HDF5 file has 10X Genomics structure (matrix/barcodes/data/shape)."""
    try:
        import h5py

        with h5py.File(path, "r") as f:
            return "matrix" in f and any(
                k in f["matrix"] for k in ["barcodes", "data", "shape"]
            )
    except Exception:
        return False


_MTX = ("matrix.mtx", "matrix.mtx.gz")
_BC = ("barcodes.tsv", "barcodes.tsv.gz")
_FEAT = ("features.tsv", "features.tsv.gz", "genes.tsv", "genes.tsv.gz")


def _dir_has(directory: Path, names: tuple[str, ...]) -> bool:
    return any((directory / n).exists() for n in names)


def _dir_glob(directory: Path, pattern: str) -> bool:
    try:
        return any(fnmatch.fnmatch(c.name, pattern) for c in directory.iterdir())
    except OSError:
        return False


def _mtx_triplet(directory: Path) -> bool:
    plain = _dir_has(directory, _MTX) and _dir_has(directory, _BC) and _dir_has(directory, _FEAT)
    prefixed = (
        _dir_glob(directory, "*matrix.mtx.gz")
        and _dir_glob(directory, "*barcodes.tsv.gz")
        and (_dir_glob(directory, "*features.tsv.gz") or _dir_glob(directory, "*genes.tsv.gz"))
    )
    return plain or prefixed


def is_directly_loadable(path: str | Path) -> bool:
    """True if ``path`` is directly loadable by ``LoadSeuratSamples``.

    Mirrors ``.load_expression_data``'s real branches:
      - a file ending ``.loom``, or a real 10x h5 file;
      - a directory with the ParseBio triple, a hive table, or the mtx triplet
        (plain ``matrix.mtx[.gz]`` + ``barcodes.tsv[.gz]`` + ``features/genes``,
        or per-file prefixed ``*.gz`` variants).

    A directory that merely *contains* a ``*_filtered_feature_bc_matrix.h5`` is
    NOT loadable (``Read10X(data.dir=)`` fails and the symlink fallback finds
    no mtx files), and this returns False for it.
    """
    p = Path(path)
    if not p.exists():
        return False
    if p.is_file():
        if p.name.endswith(".loom"):
            return True
        return _is_10x_h5(str(p))
    if not p.is_dir():
        return False

    # ParseBio
    if all(
        (p / n).exists()
        for n in ("all_genes.csv", "cell_metadata.csv", "count_matrix.mtx")
    ):
        return True
    # hive
    if _dir_glob(p, "*TCM.tsv.gz") and _dir_glob(p, "*ReadsQC.tsv"):
        return True
    # mtx triplet (plain or prefixed)
    return _mtx_triplet(p)


# ---------------------------------------------------------------------------
# Network helpers (module-level so tests can monkeypatch; never at import time)
# ---------------------------------------------------------------------------


def suppl_url(accession: str, name: str = "") -> str:
    """The GEO FTP suppl URL for a series (``GSE356151`` -> ``.../GSE356nnn/...``)."""
    stem = accession[:-3] + "nnn"
    base = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{stem}/{accession}/suppl/"
    return base + name


def _get_text(url: str) -> str:
    """GET a URL as text, retrying NCBI's transient 403/429/5xx.

    NCBI's FTP host answers a burst of requests with ``403`` (measured: 1 in 4
    rounds of eutils-then-suppl), and the same URL succeeds a moment later. A
    single attempt therefore turns a working GEO series into an intermittent
    failure. Retry a few times with backoff, and do not retry a genuine 404.
    """
    import time

    import httpx

    attempts = 4
    delay = 1.0
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = httpx.get(url, timeout=30, follow_redirects=True)
            if resp.status_code in (403, 429) or resp.status_code >= 500:
                last = httpx.HTTPStatusError(
                    f"{resp.status_code} for {url}", request=resp.request, response=resp
                )
                if attempt < attempts - 1:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise last
            resp.raise_for_status()
            return resp.text
        except httpx.TransportError as e:  # timeouts, resets
            last = e
            if attempt < attempts - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise
    raise last  # pragma: no cover - the loop either returns or raises


def _esearch_uid(accession: str) -> str | None:
    data = json.loads(
        _get_text(f"{EUTILS}/esearch.fcgi?db=gds&term={accession}&retmode=json")
    )
    ids = data.get("esearchresult", {}).get("idlist", [])
    return ids[0] if ids else None


def series_metadata(accession: str) -> dict:
    """eutils search + summary for a GDS series -> a metadata dict."""
    uid = _esearch_uid(accession)
    if not uid:
        raise RuntimeError(f"No GEO dataset found for {accession}")
    data = json.loads(
        _get_text(f"{EUTILS}/esummary.fcgi?db=gds&id={uid}&retmode=json")
    )
    rec = data["result"][uid]
    return {
        "accession": accession,
        "title": rec.get("title", ""),
        "summary": rec.get("summary", ""),
        "organism": rec.get("taxon", ""),
        "n_samples": rec.get("n_samples"),
        "pubmed_ids": list(rec.get("pubmedids") or []),
        "submission_date": rec.get("PDAT") or rec.get("pdat", ""),
        "url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}",
    }


def _parse_size(token: str) -> int:
    m = re.fullmatch(r"([\d.]+)\s*([KMGT]?)", token.strip())
    if not m:
        return 0
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[
        (m.group(2) or "").upper()
    ]
    return int(float(m.group(1)) * mult)


def list_suppl_files(accession: str) -> list[dict]:
    """Parse the GEO FTP suppl index into ``[{"name", "bytes"}, ...]``."""
    html = _get_text(suppl_url(accession))
    files: list[dict] = []
    for line in html.splitlines():
        m = re.search(r'<a href="([^"]+)"', line)
        if not m:
            continue
        name = m.group(1)
        if name in ("../", "./") or name.endswith("/") or "/" in name:
            continue
        tokens = line.split()
        files.append({"name": name, "bytes": _parse_size(tokens[-1]) if tokens else 0})
    return files


def download_to(dest: str | Path, url: str) -> Path:
    """Stream ``url`` to ``dest`` (chunked — never ``read()`` the whole file).

    Retries the same transient ``403``/``429``/``5xx`` NCBI returns under burst
    (see ``_get_text``). A partial file from a failed attempt is removed before
    retrying, so a caller can never mistake a truncated download for a complete
    one — which matters here because a short ``.h5`` still opens.
    """
    import time

    import httpx

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    attempts = 4
    delay = 1.0
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            with httpx.stream("GET", url, timeout=120, follow_redirects=True) as resp:
                if resp.status_code in (403, 429) or resp.status_code >= 500:
                    last = httpx.HTTPStatusError(
                        f"{resp.status_code} for {url}",
                        request=resp.request,
                        response=resp,
                    )
                    if attempt < attempts - 1:
                        time.sleep(delay)
                        delay *= 2
                        continue
                    raise last
                resp.raise_for_status()
                with dest.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1 << 16):
                        fh.write(chunk)
            return dest
        except httpx.TransportError as e:
            last = e
            dest.unlink(missing_ok=True)
            if attempt < attempts - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise
    raise last  # pragma: no cover


def prepare_sample_dir(dest: str | Path, files: list[dict]) -> dict:
    """Arrange one sample's GEO suppl files into a loadable shape under ``dest``.

    ``files`` is ``[{"name", "url"}, ...]``. Returns ``{"status": "success",
    "path", "format"}`` or ``{"error": ...}``.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)

    h5 = [f for f in files if _is_h5(f["name"])]
    roles = {_mtx_role(f["name"]): f for f in files if _mtx_role(f["name"])}

    if h5:
        out = dest / "filtered_feature_bc_matrix.h5"
        download_to(out, h5[0]["url"])
        return {"status": "success", "path": str(out), "format": "10x h5"}

    if {"matrix", "barcodes", "features"} <= set(roles):
        for role, canon in (
            ("matrix", "matrix.mtx.gz"),
            ("barcodes", "barcodes.tsv.gz"),
            ("features", "features.tsv.gz"),
        ):
            download_to(dest / canon, roles[role]["url"])
        return {"status": "success", "path": str(dest), "format": "mtx"}

    present = sorted(roles)
    return {
        "error": (
            f"cannot prepare: expected a 10x h5 file or a full mtx set "
            f"(matrix+barcodes+features), got roles {present}"
        ),
    }
