# These digests were pulled and verified on the deployment host, 2026-11-03.
FROM node:24.18.0-bookworm-slim@sha256:6f7b03f7c2c8e2e784dcf9295400527b9b1270fd37b7e9a7285cf83b6951452d AS node
FROM ghcr.io/astral-sh/uv:0.13.1@sha256:4a1f3666816dafadd20ceb71eac9a7d56d7ef30279f7d64048519ab901ada336 AS uv

FROM node AS solus
WORKDIR /build/solus
COPY packages/solus/package.json packages/solus/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY packages/solus/ ./
RUN npm run build -- --outDir /build/static/solus

FROM python:3.11.17-slim-bookworm@sha256:f06d01d4ba3f8ad5af45a3ec87df19c1d317d8e8961edc0fabda61811af6f7cf AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    SPEDA_DATA_DIR=/data \
    FASTEMBED_CACHE_PATH=/app/.fastembed_cache \
    DATABASE_URL=sqlite+aiosqlite:////data/speda.db

# PDF rendering needs native Pango/Harfbuzz; git and node support native tools
# and operator-pinned MCP packages. Browser engines stay in isolated sidecars.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates git openssh-client \
    libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
# Octavius backups: pg_dump must match the production server's major version (16);
# bookworm only ships 15, so use the signed PGDG repository.
RUN python -c "import urllib.request; urllib.request.urlretrieve('https://www.postgresql.org/media/keys/ACCC4CF8.asc', '/usr/share/keyrings/pgdg.asc')" \
    && echo "deb [signed-by=/usr/share/keyrings/pgdg.asc] http://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" \
       > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /usr/local/bin/
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

COPY pyproject.toml uv.lock LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
# Fetch the embedding model in its own layer, before any source is copied, so
# code-only changes reuse it instead of re-downloading and re-shipping it.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', cache_dir='/app/.fastembed_cache')"
# Notion and Tavily start through npx. Install them here so a new container starts them without
# downloading: a download cut off by the startup limit leaves a broken copy that fails every retry.
# Keep these versions equal to MCP_PACKAGE_PINS; a different pin is downloaded at startup instead.
# npx asks the registry about the version on every start unless npm prefers its own cache.
RUN echo "prefer-offline=true" >> /root/.npmrc \
    && npx -y --package @notionhq/notion-mcp-server@2.6.1 -- node -e 0 \
    && npx -y --package tavily-mcp@0.2.22 -- node -e 0 \
    && rm -rf /root/.npm/_logs
COPY app/ app/
COPY forge/ forge/
COPY scripts/ scripts/
COPY --from=solus /build/static/solus/ app/static/solus/
RUN uv sync --frozen --no-dev --no-editable \
    && mkdir -p /tmp/speda_outputs /data
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('HTTP_PORT','8000')+'/health/ready',timeout=3)"
CMD ["python", "-m", "app.supervisor"]

# The verification image uses the exact runtime libraries and application.
FROM runtime AS test
RUN uv sync --frozen --extra dev --no-editable
COPY tests/ tests/
COPY docs/ docs/
HEALTHCHECK NONE
CMD ["python", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider", "--basetemp", "/tmp/speda-tests"]

FROM runtime AS production
