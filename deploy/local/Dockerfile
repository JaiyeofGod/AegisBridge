FROM node:24-bookworm-slim AS build
WORKDIR /app
RUN npm install -g pnpm@10.18.2
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY apps/web apps/web
ENV VITE_API_BASE_URL="" AEGIS_OFFLINE_BUILD=1
RUN pnpm install --frozen-lockfile && pnpm --filter @aegisbridge/web build

FROM nginx:1.28-alpine
COPY deploy/local/default.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/apps/web/dist /usr/share/nginx/html
