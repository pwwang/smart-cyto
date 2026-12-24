# Documentation Site

Smart-Cyto's public documentation site is built with [Zensical](https://zensical.org/) from Markdown sources in `docs-site/` and published to GitHub Pages.

## Why `docs-site/` instead of `docs/`?

In this repository, `.gitignore` ignores `/docs/` because internal working notes live there locally. Keeping public documentation in **`docs-site/`** (`docs_dir = "docs-site"` in `zensical.toml`) ensures:

- Public docs are cleanly tracked in Git and never mixed with private notes.
- Build outputs (`site/` and `.cache/`) stay gitignored.
- Container build contexts stay slim because `.dockerignore` excludes `zensical.toml`, `docs-site`, and `site`.

## Local preview & production build

Install Zensical in an isolated virtual environment so it never modifies `agent/pyproject.toml` or `agent/.venv`:

```bash
uv venv /tmp/zensical-venv --python 3.13
uv pip install --python /tmp/zensical-venv/bin/python "zensical>=0.1.7,<0.2"
```

Preview locally with live reload:

```bash
/tmp/zensical-venv/bin/zensical serve
```

Run a clean production build (writes output to `site/`):

```bash
/tmp/zensical-venv/bin/zensical build --clean
```

## Site layout

| Path | Purpose |
|------|---------|
| `zensical.toml` | Site metadata, explicit `nav` tree, light/dark palette, theme features, and Markdown/Mermaid extensions |
| `docs-site/assets/smart-cyto.png` | Logo and favicon (copied from `public/smart-cyto.png`) |
| `docs-site/**/*.md` | Public documentation pages — every page must appear in `nav` |
| `site/` | Generated static HTML output (gitignored) |
| `.github/workflows/docs.yml` | Builds on PRs and publishes the built `site/` to the `gh-pages` branch on pushes to `copilotkit` |

## GitHub Pages publishing (`.github/workflows/docs.yml`)

The workflow triggers on `push` and `pull_request` to `copilotkit` (scoped to `zensical.toml`, `docs-site/**`, and `.github/workflows/docs.yml`) plus manual `workflow_dispatch`:

- **Pull requests**: run `zensical build --clean` and verify `site/index.html` exists. They build only and never push.
- **Pushes to `copilotkit` and `workflow_dispatch`**: build the site, then add an empty `site/.nojekyll` file so GitHub Pages skips Jekyll processing, and force-push an orphan commit of `site/` to the `gh-pages` branch. The push uses the job-scoped `GITHUB_TOKEN`, so the job requests `permissions: contents: write`.
- **Deterministic history**: every publish performs `git init -b gh-pages` inside `site/`, commits the whole tree, and force-pushes (`--force`) to `gh-pages`. Each run therefore replaces the branch with a fresh orphan commit rather than appending to history.
- **No concurrent publishes**: the workflow's `concurrency: group: pages` (with `cancel-in-progress: false`) serialises runs so two pushes never race to update `gh-pages`.

### One-time repository setup

Configure GitHub Pages in the repository settings:

**Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `gh-pages`, folder `/` (root)**

If repository workflow permissions are restricted, also allow write access for the `contents` scope under **Settings → Actions → General → Workflow permissions**; otherwise the job-level `permissions: contents: write` cannot take effect and the push to `gh-pages` fails.
