# Arquitetura · v0.1 Fundação

Visão dos módulos que existem (ou nascem) na v0.1 e de como uma requisição atravessa o
sistema. As decisões que sustentam isto estão em `docs/adr/`: [0001 stack](adr/0001-stack.md),
[0002 multi-tenant por linha](adr/0002-multi-tenant-por-linha.md),
[0003 conta e sessão por subdomínio](adr/0003-conta-e-sessao-por-subdominio.md) e
[0004 operação e escala](adr/0004-operacao-e-escala.md). O plano das
versões seguintes fica no documento "Plano v0.1 → v0.4" e nas milestones do repositório.

## Visão geral

```
navegador em ryu.localhost
        │
        ▼
  frontend/  SPA React + Vite + TS  (#6)
        │  /api/v1, JSON, cookie de sessão + X-CSRFToken
        ▼
  backend/  Django + DRF ─────────────────────────────┐
     config/     settings base/dev/prod, urls, wsgi   │
     core/       health (#3)                          │
     tenants/    Tenant, middleware pelo host,         │
                 TenantModel + manager filtrado (#4)  │
     accounts/   User por tenant, backend de auth,    │
                 login/logout/me (#5)                 │
     catalog/    Professional e Service, CRUD do     │
                 dono, leitura pública (#12)          │
        │                         │                   │
        ▼                         ▼                   │
   postgres 16               redis 7   ◄──────────────┘ (cache, locks, rate limit)
```

Dev: `compose.yaml` na raiz sobe `api`, `postgres` e `redis`; o código de `backend/` é
montado no container. hml e prod entram na v0.2 (`infra/`, ADR 0004): PgBouncer entre a
aplicação e o Postgres, RabbitMQ como broker do Celery, tudo em containers na VM atual.

## Módulos da v0.1

| Módulo | Estado | Responsabilidade | Não faz |
| --- | --- | --- | --- |
| `config/` | pronto (#3) | `settings/base.py` comum, `dev.py` (compose, testes, CI) e `prod.py` (atrás de proxy TLS, `check --deploy` limpo); `urls.py` monta `/admin/` e `/api/v1/`; `API_DOCS_ENABLED` liga `/api/v1/schema` e `/api/v1/docs` | regra de negócio |
| `core/` | pronto (#3) | `GET /api/v1/health`: 200 quando banco e Redis respondem, 503 quando algum falha; único endpoint que ignora tenant | virar "utils" genérico |
| `tenants/` | pronto (#4) | model `Tenant` (`slug`, `name`, `timezone`, `theme` JSON, `is_active`); `TenantMiddleware` resolve pelo host e grava em `ContextVar`; `current_tenant()`; `TenantModel` com manager `objects` filtrado e `all_tenants` explícito; `save()`/`delete()`/`bulk_create()`/`bulk_update()`/`update()` recusam cruzar tenant, FK entre `TenantModel`s conferida no `save()`, `raw()` só pelo `all_tenants`; 404 para host desconhecido ou fora de `TENANT_BASE_DOMAINS` (exceto `/api/v1/health`); slugs reservados também por check constraint; `tenant_context()` para tasks e comandos | saber de usuários |
| `accounts/` | pronto (#5) | `User` custom (`tenant` nulo = plataforma, `phone` E.164, `login_key` = `USERNAME_FIELD`, `role`; um telefone por barbearia e `is_staff` só na plataforma, por constraint), argon2, `TenantPhoneBackend` (tenant do host, nunca do cliente), `TenantSessionMiddleware` que encerra sessão de tenant errado, `GET /auth/csrf`, `POST /auth/login` (CSRF obrigatório), `POST /auth/logout`, `GET /auth/me`; admin e `createsuperuser` (pede o telefone) funcionando | cadastro público, recuperação de senha, verificação de telefone, token para app |
| `catalog/` | pronto (#12) | `Professional` (`display_name`, `user` opcional da mesma barbearia com papel profissional ou dono, `is_active`) e `Service` (`name`, `duration_minutes` 5–480, `price`, `is_active`, restrição `professionals` via `ServiceProfessional`, também `TenantModel`); nomes únicos, sem espaços nas pontas e faixas também por constraint; `ServiceProfessional` com FK compostas `(id, tenant_id)` para serviço e profissional (migration `0002`), então nem SQL cruza barbearia; `save()`, `bulk_create()`, `bulk_update()` e `update()` validam (`full_clean`); `User` não vira cliente enquanto estiver ligado a profissional ativo; CRUD em `/api/v1/catalog/{professionals,services}` com `OwnerWritesAnyoneReads` (dono escreve, público lê só os ativos; `is_restricted` na leitura), sem `destroy`, escrita em transação com `select_for_update` e nome duplicado concorrente em 400; admin da plataforma enxerga e edita (`all_tenants` + `tenant_context`), sem apagar | agenda, preço por profissional, comissão, fotos |
| `frontend/` | pronto (#6) | SPA React + Vite + TS servida pelo serviço `web` do compose (`ryu.localhost:5173`, proxy de `/api` mantendo o Host); `GET /api/v1/tenant` no boot e `theme` aplicado como variáveis CSS antes da primeira tela (chave aninhada → `--a-b`, valores padrão em `tokens.css`); cliente `openapi-fetch` tipado por `schema.d.ts`, gerado de `frontend/openapi.json` (um teste do back compara com o schema real); rotas `/` (login e saudação) e `/painel` (recusa conta de cliente); host da plataforma mostra aviso | qualquer tela de agenda, cadastro, recuperação de senha |
| `infra/` | placeholder | compose de hml/prod (proxy, api, worker, beat, PgBouncer, RabbitMQ, Postgres, Redis, cloudflared), backup no R2 | nada na v0.1 |
| `docs/adr/` | esta issue (#7) | uma decisão por arquivo, numerada | diário de trabalho |

Módulos previstos a partir da v0.2 (`scheduling`, `billing`, `club`, `messaging`,
`analytics`) seguem a mesma regra: regras em `services/` e `selectors/`, views finas,
`TenantModel` em todo model de negócio.

## Caminho de uma requisição autenticada

1. `SecurityMiddleware` → `SessionMiddleware` carregam a sessão do cookie, que o navegador
   só envia para o host exato (sem `Domain`).
2. `TenantMiddleware` lê `request.get_host()`: se for `<slug>.<base>` para um domínio de
   `TENANT_BASE_DOMAINS`, busca o `Tenant` ativo e o guarda no `ContextVar`. Host da
   plataforma (o domínio base, IP, host sem ponto, rótulo reservado) deixa o tenant vazio;
   qualquer outro host (slug sem tenant ativo, dois níveis, domínio fora da lista) responde
   404 antes de qualquer view. Domínio próprio de barbearia só com mapeamento explícito
   (futuro), nunca deduzido do rótulo.
3. `AuthenticationMiddleware` resolve `request.user`; `TenantSessionMiddleware` (`accounts`)
   confere `user.tenant_id` contra o tenant do host (nulo em host da plataforma) e, se não
   bater, encerra a sessão e segue como anônimo.
4. `CsrfViewMiddleware` exige `X-CSRFToken` em métodos que escrevem.
5. A view DRF (permissão padrão `IsAuthenticated`) chama um service/selector; o manager
   filtra pelo tenant corrente, então uma query sem `tenant=` já vem isolada.
6. Resposta JSON. O OpenAPI descreve o contrato e gera o cliente TS do front.

## Ambientes e configuração

| Variável | Dev (compose) | hml/prod |
| --- | --- | --- |
| `DJANGO_SETTINGS_MODULE` | `config.settings.dev` | `config.settings.prod` |
| `DJANGO_SECRET_KEY` | valor fixo de dev | segredo real, fora do git |
| `DJANGO_ALLOWED_HOSTS` | `localhost,.localhost,127.0.0.1` | `.<dominio>` |
| `TENANT_BASE_DOMAINS` | `localhost,127.0.0.1` | `<dominio>` (o apex é a plataforma; `*.<dominio>` são tenants) |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | não usado | `https://*.<dominio>` |
| `POSTGRES_*` | `postgres` do compose | `POSTGRES_HOST=pgbouncer` (transaction pooling, `CONN_MAX_AGE=0`) |
| `REDIS_URL` | `redis` do compose | `redis` do compose de hml/prod (cache, locks, rate limit) |
| `CELERY_BROKER_URL` | não usado na v0.1 | `amqp://…@rabbitmq:5672/<vhost>` a partir da v0.2 |
| `DJANGO_API_DOCS_ENABLED` | sempre ligado | `0` por padrão |

Um `.env.example` na raiz lista as variáveis com os valores de dev; `.env` fica fora do git.

## Qualidade e entrega

- CI em todo PR (`.github/workflows/ci.yml`): ruff, mypy, pytest com Postgres 16 e Redis 7;
  lint, typecheck e build do front; gitleaks no histórico; autoria de cada commit em
  `.github/allowed-authors.txt`.
- Testes de isolamento de tenant e de sessão por subdomínio são critério de pronto das
  issues #4 e #5, não opcionais.
- Tag `v0.1.0` fecha a milestone quando: `docker compose up` sobe tudo, login em
  `ryu.localhost` funciona como cliente e como barbeiro e a sessão é recusada em
  `outra.localhost`.
