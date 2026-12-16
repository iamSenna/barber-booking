#!/bin/sh
# Restaura um backup do R2 no banco do ambiente: `restore.sh <nome-do-arquivo>` (veja a lista
# com `rclone lsl "$BACKUP_REMOTE"`). Precisa da chave privada do age só na hora
# (BACKUP_AGE_IDENTITY: caminho do arquivo, ou `-` para ler do stdin, como faz `make restore`)
# e de api, worker, worker-messaging, worker-agent e beat parados: o restore apaga e recria os objetos (`--clean`) dentro de
# uma transação.
#
# O age garante que o arquivo foi cifrado para a nossa chave pública, não quem o cifrou:
# quem tiver escrita no bucket pode trocar um backup. Por isso o restore é manual, o token
# do R2 só vale para o bucket do backup e o operador confere a lista (`rclone lsl`, data e
# tamanho) antes de escolher o arquivo. Assinatura dos backups fica para quando houver prod.
set -eu

nome="${1:?nome do arquivo no bucket, ex.: barber-20261210T060000Z.dump.age}"
: "${PGHOST:?}" "${PGUSER:?}" "${PGPASSWORD:?}" "${PGDATABASE:?}"
: "${BACKUP_REMOTE:?}" "${BACKUP_AGE_IDENTITY:?chave privada do age: caminho ou - (stdin)}"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

chave="$BACKUP_AGE_IDENTITY"
if [ "$chave" = "-" ]; then
  chave="$tmp/key"
  umask 077
  cat > "$chave"
fi

rclone copyto "$BACKUP_REMOTE/$nome" "$tmp/$nome"
age -d -i "$chave" -o "$tmp/dump" "$tmp/$nome"
pg_restore --list "$tmp/dump" >/dev/null  # arquivo íntegro e decifrado antes de mexer no banco

pg_restore --clean --if-exists --single-transaction --no-owner --no-privileges \
  --dbname "$PGDATABASE" "$tmp/dump"

echo "{\"level\":\"INFO\",\"logger\":\"backup\",\"message\":\"restore ok\",\"name\":\"$nome\"}"
