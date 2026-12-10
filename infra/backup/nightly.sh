#!/bin/sh
# Laço do container `backup`: roda backup.sh todo dia às BACKUP_HOUR_UTC (padrão 06 = 03h em
# São Paulo) e segue mesmo se um backup falhar (fica no log; o Uptime Kuma olha a idade do
# último arquivo). Um sinal de parada encerra na hora.
set -eu

hora="${BACKUP_HOUR_UTC:-6}"
trap 'exit 0' TERM INT

while :; do
  agora=$(( $(date -u +%s) % 86400 ))
  alvo=$(( hora * 3600 ))
  espera=$(( alvo - agora ))
  [ "$espera" -le 0 ] && espera=$(( espera + 86400 ))
  echo "{\"level\":\"INFO\",\"logger\":\"backup\",\"message\":\"próximo backup em ${espera}s\"}"
  sleep "$espera" &
  wait $!
  backup.sh || echo "{\"level\":\"ERROR\",\"logger\":\"backup\",\"message\":\"backup falhou\"}"
done
