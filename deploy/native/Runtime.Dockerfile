# Build-time assembly ONLY. The exported preview rootfs runs native processes
# in an isolated Linux chroot/guest without Docker or Compose installed.
FROM node:24-bookworm-slim AS web
WORKDIR /build
RUN npm install -g pnpm@10.18.2
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY apps/web apps/web
ENV VITE_LOCAL_LIVE=false VITE_API_BASE_URL=http://127.0.0.1:8787
RUN sed -i '/<link rel="preconnect" href="https:\/\/fonts.googleapis.com"/,/<title>AegisBridge<\/title>/{ /<title>/!d; }' apps/web/index.html \
    && pnpm install --frozen-lockfile && pnpm --filter @aegisbridge/web build \
    && mv apps/web/dist /build/demo-dist \
    && VITE_LOCAL_LIVE=true VITE_API_BASE_URL=http://127.0.0.1:8788 pnpm --filter @aegisbridge/web build

FROM python:3.14.8-slim-bookworm AS api
COPY --from=ghcr.io/astral-sh/uv:0.13.3 /uv /bin/uv
WORKDIR /opt/aegisbridge
COPY apps/api/pyproject.toml apps/api/uv.lock apps/api/README.md apps/api/
COPY apps/api/app apps/api/app
COPY alembic.ini alembic.ini
COPY migrations migrations
ENV UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/aegisbridge/apps/api/.venv
RUN uv sync --project apps/api --frozen --no-dev

FROM valkey/valkey:8 AS valkey
FROM chrislusf/seaweedfs:4.48 AS seaweed
FROM postgres:18 AS runtime
USER root
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends nginx libssl3t64 libffi8 \
       libsqlite3-0 libbz2-1.0 liblzma5 libreadline8t64 libncursesw6 zlib1g \
       libstdc++6 libsystemd0 libgomp1 ca-certificates iproute2 util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY --from=api /usr/local/ /usr/local/
COPY --from=api /opt/aegisbridge /opt/aegisbridge
COPY --from=valkey /usr/local/bin/valkey-server /usr/local/bin/valkey-server
COPY --from=seaweed /usr/bin/weed /usr/local/bin/weed
COPY --from=web /build/demo-dist /opt/aegisbridge-web
COPY --from=web /build/apps/web/dist /opt/aegisbridge-web-live
COPY deploy/native /opt/aegisbridge/deploy/native
COPY deploy/native/wsl.conf /etc/wsl.conf
COPY deploy/local/default.conf deploy/local/verify.py /opt/aegisbridge/deploy/local/
WORKDIR /opt/aegisbridge
RUN ldconfig && useradd --uid 10001 --create-home --shell /bin/bash aegis-native \
    && /usr/local/bin/python3.14 --version \
    && /opt/aegisbridge/apps/api/.venv/bin/python -c 'import fastapi, psycopg, numpy, pyarrow, celery, boto3' \
    && /usr/local/bin/valkey-server --version \
    && /usr/local/bin/weed version \
    && /usr/sbin/nginx -v
ENTRYPOINT []
CMD ["/bin/false"]

# Optional bootable appliance. All kernel and dependency packages are acquired
# on the trusted build machine; installation targets need no package downloads.
FROM runtime AS vm
RUN chmod 0755 /opt/aegisbridge/deploy/native/guest_init.sh /opt/aegisbridge/deploy/native/guest_launch.sh \
    && apt-get update && apt-get install -y --no-install-recommends \
    linux-image-$(dpkg --print-architecture) initramfs-tools iproute2 util-linux \
    && rm -rf /var/lib/apt/lists/*

FROM runtime AS preview
