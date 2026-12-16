#!/bin/sh
# Só no ensaio descartável. Sem TCP, sem credenciais do servidor e sem banco pré-existente.
set -eu
tmp=$(mktemp -d)
export PGHOST="$tmp" PGPORT=5432 PGUSER=postgres PGDATABASE=postgres
unset PGSERVICE PGOPTIONS
initdb -D "$tmp/data" --auth-local=trust --auth-host=reject -U postgres </dev/null >/dev/null
pg_ctl -D "$tmp/data" -l "$tmp/log" -o "-k $tmp -c listen_addresses=''" -w start </dev/null >/dev/null
trap 'pg_ctl -D "$tmp/data" -m fast -w stop >/dev/null' EXIT
pg_restore --single-transaction --no-owner --no-privileges --dbname=postgres
# A prova da primeira instalação exige catálogo, dono e agenda utilizáveis.
result=$(psql -XAt -v ON_ERROR_STOP=1 -c "
  SELECT EXISTS (
    SELECT 1 FROM tenants_tenant t
    JOIN accounts_user u ON u.tenant_id=t.id AND u.role='owner' AND u.is_active
    JOIN catalog_professional p ON p.tenant_id=t.id AND p.user_id=u.id AND p.is_active
    JOIN catalog_service s ON s.tenant_id=t.id AND s.is_active
    JOIN scheduling_availability a ON a.tenant_id=t.id AND a.professional_id=p.id
    WHERE t.slug='ryu' AND t.is_active AND EXISTS (SELECT 1 FROM django_migrations)
  )")
[ "$result" = t ] || { echo "Faltam dados do piloto." >&2; exit 1; }
echo "Restauração isolada conferida."
