.PHONY: up down logs ps shell migrate psql reset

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

# Apaga também os volumes (dados do banco e do redis).
reset:
	docker compose down -v
