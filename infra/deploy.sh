#!/usr/bin/env bash
# Deploy de um ambiente (ADR 0004, item 2): `infra/deploy.sh hml v0.2.0`, ou pelo Makefile:
# `make deploy ENV=hml TAG=v0.2.0`. Faz pull das imagens, sobe as dependências, roda as
# migrations uma vez (pelo PgBouncer, como a aplicação) e só então troca api, worker, beat e
# proxy, esperando os health checks. Falhou a migration: nada foi trocado.
set -euo pipefail

env_name="${1:?ambiente: hml ou prod}"
tag="${2:?tag da imagem, ex.: v0.2.0 ou sha-abc1234}"
raiz="$(cd "$(dirname "$0")/.." && pwd)"
env_file="$raiz/infra/$env_name.env"
[ -f "$env_file" ] || { echo "falta $env_file (copie de infra/hml.env.example)"; exit 1; }

export TAG="$tag"
compose() {
  docker compose -f "$raiz/infra/compose.yaml" --env-file "$env_file" "$@"
}

# Um deploy por ambiente de cada vez: dois `compose up` entrelaçados podiam deixar a imagem
# antiga de pé sobre o schema novo. O segundo falha na hora, em vez de esperar.
trava="$raiz/infra/.deploy-$env_name.lock"
exec 9>"$trava"
flock -n 9 || { echo "já há um deploy de $env_name em andamento ($trava)"; exit 1; }

echo "== pull ($tag)"
compose pull --quiet

echo "== dependências"
compose up -d --wait postgres pgbouncer redis rabbitmq

# Cada migration do Django roda numa transação própria, então fica presa a um só backend
# mesmo pelo PgBouncer em `transaction`; a trava acima impede duas migrações ao mesmo tempo.
echo "== migrate"
compose run --rm --no-deps --quiet-pull api python manage.py migrate --noinput

echo "== aplicação"
compose up -d --wait --remove-orphans

echo "== health"
compose exec -T caddy wget -qO- http://localhost/api/v1/health
echo
compose ps
