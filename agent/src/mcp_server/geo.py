"""Pure helpers for GEO dataset discovery and preparation (no FastMCP).

Everything here is synchronous and import-safe: no network or filesystem access
happens at import time. Network calls go through small module-level functions
(``_get_text`` / ``download_to``) so tests can monkeypatch them.
"""

from __future__ import annotations

import fnmatch
import json
import re
from functools import lru_cache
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
    "_raw_feature_bc_matrix.h5",
    "_filtered_gene_bc_matrices_h5.h5",
    "_feature_bc_matrix.h5",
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


#: Matrix-type files inside an archive are named per GSM
#: (``GSM10124511_A1Cr_matrix.mtx.gz``), so an archive member carries the same
#: roles as a top-level file and can be grouped and prepared the same way.
def archive_member_role(member: str) -> str | None:
    """``matrix``/``barcodes``/``features`` for an archive member, else None."""
    return _mtx_role(member)


def is_matrix_member(member: str) -> bool:
    """True for an archive member that carries a sample's expression matrix."""
    base = member.rsplit("/", 1)[-1]
    return _is_h5(base) or _mtx_role(base) is not None


def classify_files(files: list[dict]) -> dict:
    """Classify a GEO suppl listing into per-file kinds plus a ``loadable`` flag.

    ``loadable`` is True when the set contains a 10x h5 file, a complete mtx
    triplet, or an archive — an archive is *potentially* loadable because GEO's
    ``*_RAW.tar`` normally holds the per-GSM matrices; only its members can say
    for sure, so callers list the tar before preparing.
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
    kinds["loadable"] = bool(
        kinds["10x_h5"] or complete_mtx or kinds["archive"]
    )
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
# Archive members (GEO's *_RAW.tar holds per-GSM matrices)
# ---------------------------------------------------------------------------


def list_tar_members(tar_path: str | Path) -> list[dict]:
    """``[{"name", "bytes"}]`` for a local ``.tar`` without extracting it."""
    import tarfile

    out: list[dict] = []
    with tarfile.open(tar_path, "r:*") as tf:
        for m in tf.getmembers():
            if m.isfile():
                out.append({"name": m.name, "bytes": m.size})
    return out


def extract_tar_members(
    tar_path: str | Path, dest: str | Path, names: list[str]
) -> list[Path]:
    """Extract only ``names`` from ``tar_path`` into ``dest`` (no path escapes)."""
    import tarfile

    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    wanted = set(names)
    written: list[Path] = []
    with tarfile.open(tar_path, "r:*") as tf:
        for m in tf.getmembers():
            if not m.isfile() or m.name not in wanted:
                continue
            base = m.name.rsplit("/", 1)[-1]
            if not base or base in (".", ".."):
                continue  # never trust a member name as a path
            target = dest / base
            src = tf.extractfile(m)
            if src is None:
                continue
            with target.open("wb") as fh:
                while chunk := src.read(1 << 20):
                    fh.write(chunk)
            written.append(target)
    return written


def remote_tar_members(url: str) -> list[dict]:
    """Member list of a remote ``.tar`` without downloading the whole archive.

    GEO's ``*_RAW.tar`` is often >1 GB, so pulling it just to count samples is
    unacceptable during discovery. A tar is a sequence of 512-byte headers with
    data blocks between them, so reading only the header/seek positions is
    enough — using an HTTP range request for each header when the server
    supports ranges.
    """
    import httpx

    block = 512
    members: list[dict] = []
    # Cap the walk: a pathological archive must not loop forever.
    max_headers = 20000

    def header_at(offset: int) -> bytes:
        resp = httpx.get(
            url,
            headers={"Range": f"bytes={offset}-{offset + block - 1}"},
            timeout=60,
            follow_redirects=True,
        )
        resp.raise_for_status()
        return resp.content

    offset = 0
    for _ in range(max_headers):
        hdr = header_at(offset)
        if len(hdr) < block or not hdr.strip(b"\x00"):
            break
        name = hdr[0:100].split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        if not name:
            break
        try:
            size = int(hdr[124:136].split(b"\x00", 1)[0].decode().strip() or "0", 8)
        except ValueError:
            size = 0
        prefix = hdr[345:500].split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        full = f"{prefix}/{name}" if prefix else name
        typeflag = hdr[156:157]
        if typeflag in (b"0", b"\x00", b""):
            members.append({"name": full, "bytes": size})
        offset += block + ((size + block - 1) // block) * block
    return members


def group_archive_samples(members: list[dict], accession: str) -> list[dict]:
    """Group a tar's members into samples, keyed on the GSM id in the filename.

    ``GSM10124511_A1Cr_matrix.mtx.gz`` -> sample ``A1Cr`` (the GSM id is stable
    even when the descriptive part contains underscores). Files that carry no
    matrix are ignored.
    """
    import re as _re

    by_gsm: dict[str, list[str]] = {}
    for m in members:
        name = m["name"] if isinstance(m, dict) else m
        base = name.rsplit("/", 1)[-1]
        if not is_matrix_member(base):
            continue
        gsm = _re.match(r"(GSM\d+)", base)
        key = gsm.group(1) if gsm else base
        by_gsm.setdefault(key, []).append(base)

    out: list[dict] = []
    for key, files in sorted(by_gsm.items()):
        # Descriptive part: the shared token after the GSM id, minus the role
        # suffix, e.g. "A1Cr" from "GSM10124511_A1Cr_matrix.mtx.gz".
        stem = _file_stem(files[0], "")
        sample = stem.split("_", 1)[1] if stem.startswith(key + "_") else key
        sample = sample or key
        out.append({"sample": sample, "gsm": key, "files": files})
    return out


# ---------------------------------------------------------------------------
# Direct-loadability predicate (the loader contract, mirrored in Python)
# ---------------------------------------------------------------------------


def _is_10x_h5(path: str) -> bool:
    """True if an HDF5 file has 10X Genomics structure.

    CellRanger v3 stores the matrix under a top-level ``matrix`` group; v2 under
    a top-level genome group (e.g. ``GRCh38``). Both hold barcodes/data/shape.
    """
    try:
        import h5py

        def has_matrix_keys(group) -> bool:
            return isinstance(group, h5py.Group) and any(
                k in group for k in ("barcodes", "data", "shape")
            )

        with h5py.File(path, "r") as f:
            if "matrix" in f and has_matrix_keys(f["matrix"]):
                return True
            return any(has_matrix_keys(f[k]) for k in f.keys())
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


_GEO_TEXT_URL = (
    "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi"
    "?acc={accession}&targ=self&form=text&view=brief"
)


def sample_characteristics(gsm: str) -> dict[str, str]:
    """Parse a GSM's GEO text record into ``{field: value}``.

    ``!Sample_title`` becomes ``"title"`` and every
    ``!Sample_characteristics_ch1 = group: Control`` becomes
    ``"group" -> "Control"`` (split on the first colon). GEO publishes each
    sample's disease group here, not in the series-level eutils summary.
    """
    text = _get_text(_GEO_TEXT_URL.format(accession=gsm))
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("!Sample_title"):
            out["title"] = line.partition("=")[2].strip()
        elif line.startswith("!Sample_characteristics_ch1"):
            key, sep, value = line.partition("=")[2].partition(":")
            if sep:
                out[key.strip()] = value.strip()
    return out


@lru_cache(maxsize=None)
def series_sample_metadata(accession: str) -> list[dict]:
    """``[{"gsm", "title", "characteristics"}, ...]`` for a series' samples.

    The GSM ids come from the series text record's ``!Series_sample_id`` lines;
    each then gets one brief text request. Cached per accession for the life of
    the process so repeated discovery does not re-query NCBI for every sample.
    """
    text = _get_text(_GEO_TEXT_URL.format(accession=accession))
    gsms = [
        line.partition("=")[2].strip()
        for line in text.splitlines()
        if line.strip().startswith("!Series_sample_id")
    ]
    out: list[dict] = []
    for gsm in gsms:
        fields = sample_characteristics(gsm)
        title = fields.pop("title", "")
        out.append({"gsm": gsm, "title": title, "characteristics": fields})
    return out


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
    # ``read=None``: a 1.2 GB archive on a slow link legitimately takes longer
    # than any fixed read timeout, and an abort means retrying from zero. The
    # retry loop still bounds the number of attempts.
    timeout = httpx.Timeout(connect=30, read=None, write=60, pool=30)
    for attempt in range(attempts):
        try:
            with httpx.stream(
                "GET", url, timeout=timeout, follow_redirects=True
            ) as resp:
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
                expected = resp.headers.get("content-length")
                # With a content encoding the header counts encoded bytes
                # while iter_bytes yields decoded bytes, so it is not comparable.
                comparable = resp.headers.get("content-encoding", "identity") == "identity"
                written = 0
                with dest.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1 << 16):
                        fh.write(chunk)
                        written += len(chunk)
                if expected is not None and comparable:
                    try:
                        expected_bytes = int(expected)
                    except ValueError:
                        expected_bytes = None
                    if expected_bytes is not None and written != expected_bytes:
                        raise httpx.RemoteProtocolError(
                            f"incomplete download of {url}: "
                            f"{written} of {expected_bytes} bytes"
                        )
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
