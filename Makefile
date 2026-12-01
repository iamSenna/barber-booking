.PHONY: up down logs ps shell migrate psql openapi reset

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
