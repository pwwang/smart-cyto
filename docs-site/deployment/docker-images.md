# Docker Images

Smart-Cyto ships as four layered container images published to Docker Hub under `justold/`. Three conda/micromamba layers build the Python + R/Seurat runtime chain, while the Next.js frontend builds independently on Alpine Linux.

## Image inventory

| Image | Dockerfile | Base | Purpose |
|-------|------------|------|---------|
| `justold/smart-cyto-base` | `Dockerfile.base` | `mambaorg/micromamba:2.5.0` | Slimmed conda/micromamba foundation with Python 3.13, `uv`, R 4.5, and the core Bioconductor/Seurat stack (`docker/environment_base.yml`). *(2.15 GB on disk / 647 MB content size as measured in PR #2.)* |
| `justold/smart-cyto-rpkgs` | `Dockerfile.rpkgs` | `justold/smart-cyto-base:latest` | Overlays pinned custom R packages from `docker/environment_rpkgs.yml` (`biopipen.utils`, `scplotter`, `plotthis`, `enrichit`, `gglogger`, `hitype`). |
| `justold/smart-cyto-agent` | `Dockerfile.agent` | `justold/smart-cyto-rpkgs:latest` | Installs locked Python agent dependencies (`uv export --frozen --no-dev`), copies `agent/main.py`, `agent/langgraph.json`, `agent/src/`, and `docker/entry-agent.sh`. Serves `agent` (`:8123`), `hub` (`:8900`), or `token` CLI. |
| `justold/smart-cyto-app` | `Dockerfile` | `node:22-alpine` | 3-stage standalone Next.js production frontend (runs as unprivileged `nextjs`, UID/GID `1001`, listens on `:3000`). |

## Layered build chain

```mermaid
flowchart LR
    M["mambaorg/micromamba:2.5.0"] --> Base["justold/smart-cyto-base<br/>Dockerfile.base"]
    Base --> Rpkgs["justold/smart-cyto-rpkgs<br/>Dockerfile.rpkgs"]
    Rpkgs --> Agent["justold/smart-cyto-agent<br/>Dockerfile.agent<br/>:8123 / :8900"]
    Node["node:22-alpine"] --> App["justold/smart-cyto-app<br/>Dockerfile<br/>:3000"]
```

Splitting the runtime into three layers keeps rebuilds fast:

- Editing Python code or `agent/uv.lock` rebuilds only `smart-cyto-agent`.
- Bumping custom R packages in `docker/environment_rpkgs.yml` rebuilds `smart-cyto-rpkgs` and `smart-cyto-agent`, copying only the six package directories into a fresh stage on top of `smart-cyto-base`.
- Changing core system, Python, or Bioconductor dependencies in `docker/environment_base.yml` rebuilds the full chain starting at `smart-cyto-base`.

### Build slimming (`docker/cleanup.py` and `docker/cleanup.list`)

Each conda-based Dockerfile runs a multi-stage build: a `builder` stage installs packages, runs `micromamba clean --all --yes`, and invokes `python /smart-cyto/docker/cleanup.py` against `docker/cleanup.list`, then a fresh final stage copies only the trimmed `/opt/conda` (or the six R package directories for `rpkgs`).

`docker/cleanup.list` removes:

- Compilers, headers, static libraries (`**/*.a`), `include/`, `lib/gcc`, `libexec/gcc`, and `x86_64-conda-linux-gnu`.
- Documentation, help pages, vignettes, demos, tests, `.Rd` files, README/NEWS/CHANGELOG files, and locales.
- Build/dev share data (`cmake`, `pkgconfig`, `jupyter`, `postgresql` samples, GUI/desktop share data, `pandoc`).
- Python stdlib GUI/test modules (`tkinter`, `idlelib`, `ensurepip`, `lib2to3`, `turtle*`, `test`), `.pyx`/`.pyi`, `__pycache__`, and `site-packages` test directories.
- Unused heavy runtimes (`perl5`, `tcl`/`tk`, `qt6`/`PySide*`, LLVM/Clang shared libs, sanitizer libs).
- Package manager metadata (`conda-meta/`, `pkgs/`).

At the same time, explicit `!` exclusion rules preserve runtime-required R `data/` and `extdata/` directories:

- `SeuratObject/data` (`pbmc_small`)
- `Seurat/data` (`cc.genes`)
- `plotthis/data` (built-in palettes)
- `enrichit/data` and `enrichit/extdata` (built-in gene sets)
- `HGNChelper/data` (`hgnc.table`)
- `biopipen.utils/extdata` (runtime assets)

`BiocManager` is also kept in the environment so packages such as `SeuratWrappers` load cleanly at runtime.

### Build context hygiene (`.dockerignore`)

`.dockerignore` excludes local caches, tests, secrets, private working notes, and documentation sources from Docker build contexts — including `node_modules`, `.next`, `.git`, `.env*` (keeping `.env.example`), `.mcp.env*` (keeping `.mcp.env.example`), `agent/.venv`, `agent/src/mcp_server/tests`, `workdir`, `docs`, `zensical.toml`, `docs-site`, and `site`.

## `smart-cyto-agent` entrypoint modes

`Dockerfile.agent` configures:

```dockerfile
ENTRYPOINT ["/usr/local/bin/_entrypoint.sh", "bash", "/smart-cyto/docker/entry-agent.sh"]
CMD ["agent"]
```

`docker/entry-agent.sh` supports five modes:

| Mode | Behavior | Key environment overrides |
|------|----------|---------------------------|
| `agent [args...]` *(default)* | Runs `langgraph dev --no-browser --no-reload` | `SC_AGENT_HOST` (`0.0.0.0`), `SC_AGENT_PORT` (`8123`), `SC_AGENT_JOBS_PER_WORKER` (`4`) |
| `hub [args...]` | Exports `__MCP_SERVER=1` and runs `python -m src.mcp_hub` | `SC_MCP_BIND_HOST` (`0.0.0.0`), `SC_MCP_BIND_PORT` (`8900`) |
| `token [args...]` | Runs `python -m src.mcp_token` | `SC_USERS_DB` or `SC_WORKING_DIRECTORY` |
| `help`, `-h`, `--help` | Prints usage summary and exits `0` | — |
| `<command>` | Executes an arbitrary command inside the activated conda environment | — |

Default runtime environment baked into `Dockerfile.agent`:

- `PYTHONDONTWRITEBYTECODE=true`
- `SC_WORKING_DIRECTORY=/data/state`
- `SC_MCP_WORKING_DIRECTORY=/workdir`
- Exposed ports: `8123` (agent) and `8900` (hub)

## CI workflow (`.github/workflows/docker.yml`)

Docker images are built and smoke-tested on GitHub Actions (`linux/amd64`):

| Trigger | Behavior |
|---------|----------|
| `push` to `copilotkit` or `v*` tags | Builds changed layers (`base` → `rpkgs` → `agent`) and `app` in parallel; pushes to Docker Hub and updates `:latest` on `copilotkit` and tags. |
| `pull_request` to `copilotkit` | Builds and smoke-tests without pushing to Docker Hub. If `base` or `rpkgs` changes on a PR, downstream jobs that depend on the unpushed remote tag are skipped with a notice. |
| `workflow_dispatch` | Manual run with boolean inputs: `force_base`, `force_rpkgs`, and `skip_smoke`. |

Commit message flags and automatic behavior:

- **`[wip]`** in the head commit message skips all four Docker jobs on `push`.
- **`[force-base]`** forces rebuilding `smart-cyto-base` (and therefore downstream `rpkgs` and `agent`).
- **`[force-rpkgs]`** forces rebuilding `smart-cyto-rpkgs` (and therefore `agent`).
- **Automatic bootstrap**: if `docker manifest inspect` cannot find `justold/smart-cyto-base:latest` or `justold/smart-cyto-rpkgs:latest` remotely, the workflow automatically rebuilds the missing layer.
- **Image namespace**: derived from `DOCKERHUB_USERNAME` (lowercased), defaulting to `justold`.
- **Smoke tests**: verify Python/`uv` and core R library imports (`base`), custom R libraries and preserved `data`/`extdata` directories (`rpkgs`), `agent`/`hub` Python imports + `help` + R stack (`agent`), and an HTTP `200` on `http://127.0.0.1:3000/` within 30s (`app`).
