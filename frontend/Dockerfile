# Imagem do proxy de hml/prod: a SPA buildada servida pelo Caddy (infra/caddy/Caddyfile).
# Contexto de build: a raiz do repositório (`docker build -f frontend/Dockerfile .`).

FROM docker.io/library/node:24-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM docker.io/library/caddy:2-alpine
COPY infra/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv/web
RUN caddy validate --config /etc/caddy/Caddyfile
EXPOSE 80
