FROM node:24.15.0-alpine AS build
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN pnpm build
FROM nginxinc/nginx-unprivileged:1.29.4-alpine
LABEL org.opencontainers.image.licenses="LicenseRef-Proprietary" \
      org.opencontainers.image.vendor="KJC InfoTech Limited"
# Apply fixed OS security updates (e.g. brotli, OpenSSL) published after the base tag, then drop
# back to the image's unprivileged user. Release image scans enforce no fixable criticals.
USER root
RUN apk upgrade --no-cache
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
# Build-time smoke test as the unprivileged runtime user: the SPA bundle and server config must be present.
# nginx -t is not usable here because the config proxies to the "api" upstream, which only resolves in-cluster.
RUN test -s /usr/share/nginx/html/index.html && test -s /etc/nginx/conf.d/default.conf
EXPOSE 8080
HEALTHCHECK CMD wget -q -O- http://127.0.0.1:8080/healthz || exit 1
