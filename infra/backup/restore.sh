#!/bin/sh
# Restaura um backup do R2 no banco do ambiente: `restore.sh <nome-do-arquivo>` (veja a lista
# com `rclone lsl "$BACKUP_REMOTE"`). Precisa da chave privada do age montada só na hora
# (BACKUP_AGE_IDENTITY aponta para o arquivo) e de api, worker e beat parados: o restore
# apaga e recria os objetos (`--clean`) dentro de uma transação.
set -eu

nome="${1:?nome do arquivo no bucket, ex.: barber-20261210T060000Z.dump.age}"
: "${PGHOST:?}" "${PGUSER:?}" "${PGPASSWORD:?}" "${PGDATABASE:?}"
: "${BACKUP_REMOTE:?}" "${BACKUP_AGE_IDENTITY:?arquivo com a chave privada do age}"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

rclone copyto "$BACKUP_REMOTE/$nome" "$tmp/$nome"
age -d -i "$BACKUP_AGE_IDENTITY" -o "$tmp/dump" "$tmp/$nome"
pg_restore --list "$tmp/dump" >/dev/null  # arquivo íntegro e decifrado antes de mexer no banco

pg_restore --clean --if-exists --single-transaction --no-owner --no-privileges \
  --dbname "$PGDATABASE" "$tmp/dump"

echo "{\"level\":\"INFO\",\"logger\":\"backup\",\"message\":\"restore ok\",\"name\":\"$nome\"}"
