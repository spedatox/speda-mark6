# The coding container: Autobots, their reviewer and Optimus's own repo_work commands run in it.
#
# Every container is a throwaway on one repository folder: ordinary user 1000, no capabilities, no
# credentials. It cannot install system packages, so whatever a normal project needs is baked in here;
# project dependencies go into the folder, and download caches into .autobot-cache there, which is
# never committed (app/services/coding_jobs.py) and survives between containers.
#
# Build on the server and name the tag in PROJECT_CELL_IMAGES (coder and reviewer):
#   docker build -t speda-autobot:<date> packages/autobot
# The Android SDK is left out: installing it accepts Google's licences on the owner's behalf.
FROM node:22-bookworm-slim AS node
FROM golang:1.25-bookworm AS go
FROM rust:1-slim-bookworm AS rust

FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        build-essential pkg-config cmake git curl wget ca-certificates openssh-client \
        jq unzip zip xz-utils file less procps patch rsync ripgrep fd-find shellcheck \
        sqlite3 libsqlite3-dev libssl-dev libffi-dev libpq-dev postgresql redis-server \
        openjdk-17-jdk-headless \
 && ln -s "$(command -v fdfind)" /usr/local/bin/fd \
 && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/ /usr/local/bin/
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=go /usr/local/go /usr/local/go
COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=rust /usr/local/cargo/bin /usr/local/cargo/bin

ENV RUSTUP_HOME=/usr/local/rustup PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PATH=/workspace/.autobot-cache/python/bin:/home/worker/.local/bin:/usr/local/cargo/bin:/usr/local/go/bin:/usr/lib/postgresql/15/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin
RUN npm install -g --force pnpm@10 yarn@1 typescript \
 && pip install --no-cache-dir uv ruff mypy pytest pytest-cov virtualenv playwright \
 && playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* /root/.npm

# A real user with a home, and a git identity for the local baseline a worker diffs against.
RUN useradd --uid 1000 --create-home --shell /bin/bash worker \
 && git config --system user.name "worker" \
 && git config --system user.email "worker@localhost" \
 && git config --system init.defaultBranch main \
 && git config --system --add safe.directory '*' \
 && chown -R worker /ms-playwright

ENV HOME=/home/worker \
    PYTHONUSERBASE=/workspace/.autobot-cache/python \
    PIP_CACHE_DIR=/workspace/.autobot-cache/pip UV_CACHE_DIR=/workspace/.autobot-cache/uv \
    npm_config_cache=/workspace/.autobot-cache/npm npm_config_store_dir=/workspace/.autobot-cache/pnpm \
    GOPATH=/workspace/.autobot-cache/go GOCACHE=/workspace/.autobot-cache/go-build \
    CARGO_HOME=/workspace/.autobot-cache/cargo GRADLE_USER_HOME=/workspace/.autobot-cache/gradle \
    PIP_DISABLE_PIP_VERSION_CHECK=1 npm_config_update_notifier=false
USER worker
WORKDIR /workspace
RUN python --version && node --version && npm --version && pnpm --version && go version && cargo --version \
 && java -version && psql --version && rg --version | head -1 && git --version
CMD ["sleep", "infinity"]
