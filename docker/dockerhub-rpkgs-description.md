# smart-cyto-rpkgs

Intermediate Docker image for [Smart-Cyto](https://github.com/pwwang/smart-cyto) containing pinned custom R packages built from the `pwwang` conda channel.

## Overview

`smart-cyto-rpkgs` is Layer 2 of Smart-Cyto's layered Docker build (`base` -> `rpkgs` -> `agent`). It extends `justold/smart-cyto-base` by copying only the compiled R libraries for the custom packages, avoiding conda metadata bloat and keeping base rebuilds isolated from frequent R package updates.

## Added R Packages

- `biopipen.utils` (`0.5.5`, `r45_1`)
- `scplotter` (`0.10.1`, `r45_1`)
- `plotthis` (`0.14.3`, `r45_1`)
- `enrichit` (`0.1.1`, `r45_1`)
- `gglogger` (`0.1.9`, `r45_1`)
- `hitype` (`0.2.0`, `r45_1`)

## Build & Usage

Built from `Dockerfile.rpkgs` and `docker/environment_rpkgs.yml` (with `BASE_IMAGE` defaulting to `justold/smart-cyto-base:latest`).

```bash
docker pull justold/smart-cyto-rpkgs:latest
docker run --rm -it justold/smart-cyto-rpkgs:latest R
```

## Related Images

- `justold/smart-cyto-base`: Parent foundation layer
- `justold/smart-cyto-agent`: Final agent & MCP hub runtime image
- `justold/smart-cyto-app`: Next.js standalone frontend image
