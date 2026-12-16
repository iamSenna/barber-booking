#!/usr/bin/env bash
# Recebe uma cópia cifrada no computador do operador. A chave fica fora do Docker.
set -euo pipefail
file="${1:?informe FILE}"
key="${2:?informe KEY}"
[ -s "$file" ] && [ -s "$key" ] || { echo "Confira FILE e KEY." >&2; exit 1; }
age -d -i "$key" "$file" |
  docker run --rm -i --network none --read-only --user postgres \
    --tmpfs /tmp:rw,nosuid,nodev,mode=1777 --entrypoint sh \
    docker.io/library/postgres:16-alpine -ec "$(cat "$(dirname "$0")/backup/check-restore.sh")"
