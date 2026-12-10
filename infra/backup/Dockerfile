# Backup noturno do Postgres para o Cloudflare R2 (ADR 0004, item 7): pg_dump do mesmo major
# do servidor, criptografado com age (chave pública; a privada nunca entra na VM) e enviado
# com rclone. Também faz a restauração (restore.sh). Fala direto com o postgres, na rede `db`.
FROM docker.io/library/postgres:16-alpine

RUN apk add --no-cache age rclone

COPY --chmod=755 backup.sh restore.sh nightly.sh /usr/local/bin/

USER postgres
ENTRYPOINT []
CMD ["nightly.sh"]
