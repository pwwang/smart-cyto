# smart-cyto-app

Production Docker image for the [Smart-Cyto](https://github.com/pwwang/smart-cyto) Next.js web frontend.

## Overview

`smart-cyto-app` is a minimal 3-stage `node:22-alpine` image running the Next.js standalone server as non-root user `nextjs` (uid `1001`) on port `3000`. Dependencies are installed from `package-lock.json` via `npm ci --ignore-scripts`.

## Quick Start

```bash
docker run --rm -p 3000:3000 \
  -e LANGGRAPH_DEPLOYMENT_URL=http://agent:8123 \
  justold/smart-cyto-app:latest
```

## Environment

- `LANGGRAPH_DEPLOYMENT_URL` — URL of the running `smart-cyto-agent` server (default deployment target)
- `PORT` — listening port inside the container (default `3000`)
- `HOSTNAME` — bind interface inside the container (default `0.0.0.0`)

## Related Images

- `justold/smart-cyto-base`: Base conda/R/Python foundation
- `justold/smart-cyto-rpkgs`: Pinned custom R packages layer
- `justold/smart-cyto-agent`: Agent & MCP hub runtime image
