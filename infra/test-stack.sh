#!/usr/bin/env bash
# CI somente. Imagens locais sem publicação, volumes descartáveis e sem túnel ou R2.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" = true && "${GITHUB_RUN_ID:-}" =~ ^[0-9]+$ ]] || exit 1
export IMAGE_PREFIX=booking-ci TAG="sha-${GITHUB_SHA:0:7}"
# Cada execução tem segredos próprios, sem credenciais externas ou valores do exemplo.
DJANGO_SECRET_KEY=$(openssl rand -hex 32)
POSTGRES_PASSWORD=$(openssl rand -hex 32)
RABBITMQ_PASSWORD=$(openssl rand -hex 32)
export DJANGO_SECRET_KEY POSTGRES_PASSWORD RABBITMQ_PASSWORD
project="booking-ci-${GITHUB_RUN_ID}-$GITHUB_RUN_ATTEMPT"
compose() {
  docker compose -p "$project" -f infra/compose.yaml --env-file infra/hml.env.example "$@"
}
trap 'compose down -v --remove-orphans' EXIT
python3 - <<'PY'
import os
from infra.environment import check_host, check_images
check_host()
check_images([f"booking-ci-{kind}:" + os.environ["TAG"] for kind in ("api","web","backup")], first=True)
PY
compose up -d --wait --wait-timeout 180 postgres pgbouncer redis rabbitmq
compose run --rm -T --no-deps api python manage.py check --deploy
compose run --rm -T --no-deps api python manage.py migrate --noinput
compose up -d --wait --wait-timeout 300 api caddy worker worker-messaging worker-agent beat
printf '%s\n' '+5511999990001' "$(openssl rand -hex 20)" |
  compose exec -T api python manage.py seed_ryu --stdin
compose exec -T api python - exemplo-hml.com.br --internal < infra/smoke.py
# O arquivo só circula entre processos descartáveis do runner.
compose run --rm -T --no-deps backup sh -ec '
    dir=$(mktemp -d)
    age-keygen -o "$dir/key" 2>/dev/null
    BACKUP_AGE_RECIPIENT=$(age-keygen -y "$dir/key")
    export BACKUP_AGE_RECIPIENT BACKUP_REMOTE="$dir/bucket"
    backup.sh >&2
    age -d -i "$dir/key" "$dir"/bucket/*.dump.age
  ' |
  docker run --rm -i --network none --read-only --user postgres \
    --tmpfs /tmp:rw,nosuid,nodev,mode=1777 --entrypoint sh \
    docker.io/library/postgres:16-alpine -ec "$(cat infra/backup/check-restore.sh)"
