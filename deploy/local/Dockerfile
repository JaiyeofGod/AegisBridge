FROM node:24-bookworm-slim AS build
WORKDIR /app
RUN npm install -g pnpm@10.18.2
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY apps/web apps/web
ARG VITE_LOCAL_LIVE=false
ARG VITE_API_BASE_URL=http://127.0.0.1:8787
# Local builds use system fonts without contacting a font service.
RUN sed -i '/<link rel="preconnect" href="https:\/\/fonts.googleapis.com"/,/<title>AegisBridge<\/title>/{ /<title>/!d; }' apps/web/index.html
RUN pnpm install --frozen-lockfile && pnpm --filter @aegisbridge/web build

FROM nginx:1.28-alpine
# Apply available vendor security updates when building release images.
RUN apk upgrade --no-cache
COPY deploy/local/default.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/web/dist /usr/share/nginx/html
