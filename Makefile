.PHONY: up down logs ps shell migrate psql openapi reset \
	deploy infra-ps infra-logs infra-down infra-shell backup backups restore

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f

ps:
	docker compose ps

shell:
	docker compose exec api python manage.py shell

migrate:
	docker compose exec api python manage.py migrate

psql:
	docker compose exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

# Regenera o OpenAPI e o cliente TS do front. Mudou a API? Rode e commite os dois
# arquivos: um teste do backend compara frontend/openapi.json com o schema gerado.
openapi:
	docker compose exec -T api python manage.py spectacular --validate --fail-on-warn --format openapi-json > frontend/openapi.json
	docker compose exec -T web npm run -s api:types

# Apaga também os volumes (dados do banco, do redis e o node_modules do web).
reset:
	docker compose down -v

# ---- hml / prod (ADR 0004, infra/README.md) -------------------------------------------
# ENV escolhe infra/<ENV>.env (fora do git). TAG é a imagem do GHCR (v0.2.0, sha-abc1234).
ENV ?= hml
TAG ?=
INFRA = docker compose -f infra/compose.yaml --env-file infra/$(ENV).env

deploy:
	@test -n "$(TAG)" || { echo "uso: make deploy ENV=hml TAG=v0.2.0"; exit 1; }
	infra/deploy.sh $(ENV) $(TAG)

infra-ps:
	$(INFRA) ps

infra-logs:
	$(INFRA) logs -f --tail 200 $(SVC)

infra-down:
	$(INFRA) down

infra-shell:
	$(INFRA) exec api python manage.py shell

# Backup agora (fora do horário noturno) e lista do que há no bucket.
backup:
	$(INFRA) exec backup backup.sh

backups:
	$(INFRA) exec backup sh -c 'rclone lsl "$$BACKUP_REMOTE"'

# Restaura FILE= (nome em `make backups`) com a chave privada do age em KEY= (arquivo local).
# A chave entra pelo stdin do container (um arquivo 0600 do operador não seria legível pelo
# usuário postgres do container) e nunca toca o disco da VM fora dele. Para a aplicação antes
# e sobe de novo depois, mesmo que o restore falhe; o status final é o do restore.
restore:
	@test -n "$(FILE)" -a -n "$(KEY)" || { echo "uso: make restore ENV=hml FILE=barber-….dump.age KEY=/caminho/age-key.txt"; exit 1; }
	$(INFRA) stop api worker beat
	$(INFRA) run --rm --no-deps -T -e BACKUP_AGE_IDENTITY=- backup restore.sh $(FILE) < "$(KEY)"; rc=$$?; \
	$(INFRA) up -d --wait api worker beat; exit $$rc
