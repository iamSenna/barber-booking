# barber-booking

Agendamento online para barbearias: link de agendamento por barbearia, painel do barbeiro e, depois, agente no WhatsApp e sinal por Pix.

Stack: Django + DRF (back) e React + Vite + TypeScript (front).

O planejamento está nas milestones v0.1 a v0.4 e nas issues deste repositório.

## Estrutura

```
backend/      API Django (Dockerfile próprio)
frontend/     app React + Vite + TS (issue #6)
infra/        infraestrutura das próximas milestones (hml, backup)
docs/         architecture.md (módulos da v0.1) e adr/ (decisões de arquitetura)
compose.yaml  ambiente de dev: api, postgres 16 e redis 7
```

## Rodando em dev

Precisa de Docker com Compose v2 (Podman com `docker compose` também funciona).

```sh
make up      # docker compose up -d --build
make ps      # status dos serviços
make logs    # acompanha os logs
make down    # para tudo (mantém os dados)
make reset   # para tudo e apaga os volumes
```

A api sobe em http://localhost:8000:

- `GET /api/v1/health`: 200 quando o banco e o Redis respondem, 503 quando algum falha (é o healthcheck do compose)
- `/api/v1/docs`: Swagger UI; o OpenAPI fica em `/api/v1/schema`
- `/admin/`: admin do Django

Cada barbearia é um tenant resolvido pelo host (ADR 0002): `http://ryu.localhost:8000` atende o tenant de slug `ryu`, `http://localhost:8000` é a plataforma (sem tenant) e um subdomínio sem tenant ativo responde 404. Crie o primeiro tenant pelo admin ou pelo shell: `make shell` e `Tenant.objects.create(slug="ryu", name="Barbearia do Ryu")`. Rótulos `www`, `api`, `admin`, `painel`, `hml`, `static` e `media` são reservados.

A conta é por barbearia (ADR 0003): o mesmo telefone em `ryu.localhost` e em `ken.localhost` são duas contas, com senhas separadas. Login por telefone (E.164, `+5511999999999`) e senha, com sessão em cookie preso ao host: `GET /api/v1/auth/csrf` (cookie `csrftoken`), `POST /api/v1/auth/login` com `{"phone", "password"}` e o header `X-CSRFToken`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout`. Contas da plataforma (admin) não têm tenant e só entram em `http://localhost:8000`; crie a primeira com `docker compose exec api python manage.py createsuperuser` (pede só o telefone e a senha). Contas de barbearia nascem pelo admin ou pelo shell: `User.objects.create_user("+5511999999999", "senha", tenant=ryu, role="owner")`.

Na subida ela roda as migrations. O código de `backend/` é montado no container, então o servidor recarrega sozinho quando você salva um arquivo. Se você tinha o banco de dev de antes da issue #5 (User custom), rode `make reset` uma vez.

As portas só ficam expostas em `127.0.0.1`. Os valores padrão servem para dev e podem ser trocados com variáveis de ambiente (exportadas no shell ou num arquivo de ambiente na raiz, que fica fora do git; há um exemplo com os valores de dev na raiz para copiar):

| Variável | Padrão | Uso |
| --- | --- | --- |
| `API_PORT` | `8000` | porta da api no host |
| `POSTGRES_HOST_PORT` | `5432` | porta do postgres no host |
| `REDIS_HOST_PORT` | `6379` | porta do redis no host |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `barber` | banco de dev |
| `DJANGO_SECRET_KEY` | valor fixo de dev | nunca use fora de dev |
| `DJANGO_DEBUG` | `1` | |
| `DJANGO_ALLOWED_HOSTS` | `localhost,.localhost,127.0.0.1` | inclui os subdomínios `*.localhost` dos tenants |
| `TENANT_BASE_DOMAINS` | `localhost,127.0.0.1` | domínios cujo primeiro subdomínio é o slug da barbearia (`ryu.localhost` → `ryu`); o próprio domínio base é a plataforma |
| `AUTH_LOGIN_RATE` | `10/min` | tentativas de login por IP antes do 429 |

### Settings

`backend/config/settings/` tem `base.py` (comum), `dev.py` (compose, testes e CI) e `prod.py` (atrás de proxy com TLS). O `manage.py` usa `dev` por padrão; `wsgi.py` e `asgi.py` usam `prod`. Para trocar, defina `DJANGO_SETTINGS_MODULE`.

Em prod, além das variáveis acima: `TENANT_BASE_DOMAINS` recebe o domínio real (`<dominio>`), `DJANGO_ALLOWED_HOSTS` precisa ser definida (sem padrão: vazia, toda requisição dá 400), `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_SECURE_HSTS_SECONDS` (padrão `3600`), `DJANGO_SECURE_HSTS_PRELOAD` (padrão `0`), `DJANGO_API_DOCS_ENABLED` (padrão `0`, esconde schema e docs) e `DJANGO_CONN_MAX_AGE` (padrão `60`).

## CI

Todo PR para a `main` roda o workflow `.github/workflows/ci.yml`:

- `backend`: ruff (lint e formatação), mypy e pytest com Postgres 16 e Redis 7; o pytest inclui a geração do OpenAPI sem warnings e o `check --deploy` das settings de prod
- `frontend`: lint, typecheck e build (`npm run lint`, `npm run typecheck`, `npm run build`); até o app existir (issue #6) o job passa sem rodar nada
- `gitleaks`: procura segredos no histórico inteiro
- `autoria`: autor e committer de cada commit do PR precisam estar em `.github/allowed-authors.txt`

Para rodar as checagens do backend na sua máquina:

```sh
cd backend
pip install -r requirements-dev.txt
ruff check . && ruff format --check . && mypy . && pytest
```

Os testes usam `config.settings.test` (o `dev` mais `tests.testapp`, um model mínimo que prova o isolamento do `TenantModel`). O mypy e o pytest leem as mesmas variáveis do compose (`DJANGO_SECRET_KEY`, `POSTGRES_*`, `REDIS_URL`); para o pytest, com `make up` rodando, use `POSTGRES_HOST=localhost` e `REDIS_URL=redis://localhost:6379/0`.

A checagem de autoria também roda local: `scripts/check-authors.sh origin/main HEAD`.
