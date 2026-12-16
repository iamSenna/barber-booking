#!/bin/sh
# Um backup agora: pg_dump (formato custom) | age (chave pública) → R2, e apaga do bucket o
# que passou da retenção. Variáveis: PGHOST PGUSER PGPASSWORD PGDATABASE (libpq),
# BACKUP_AGE_RECIPIENT (age1…), BACKUP_REMOTE (ex.: r2:meu-bucket/hml), RCLONE_CONFIG_R2_*,
# BACKUP_RETENTION_DAYS (30).
set -eu
set -o pipefail

: "${PGHOST:?}" "${PGUSER:?}" "${PGPASSWORD:?}" "${PGDATABASE:?}"
: "${BACKUP_AGE_RECIPIENT:?}" "${BACKUP_REMOTE:?}"
retencao="${BACKUP_RETENTION_DAYS:-30}"

carimbo=$(date -u +%Y%m%dT%H%M%SZ)
nome="${PGDATABASE}-${carimbo}.dump.age"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# O dump nunca toca o disco em claro: vai do pg_dump direto para o age.
pg_dump --format=custom --compress=6 --no-owner --no-privileges \
  | age -r "$BACKUP_AGE_RECIPIENT" -o "$tmp/$nome"

rclone copyto "$tmp/$nome" "$BACKUP_REMOTE/$nome"
rclone delete "$BACKUP_REMOTE" --include "/${PGDATABASE}-????????T??????Z.dump.age" --min-age "${retencao}d"

tamanho=$(wc -c < "$tmp/$nome" | tr -d '[:space:]')
echo "{\"level\":\"INFO\",\"logger\":\"backup\",\"message\":\"backup ok\",\"name\":\"$nome\",\"bytes\":$tamanho,\"retention_days\":$retencao}"
