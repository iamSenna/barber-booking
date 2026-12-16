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
     scheduling/ Availability e exceções (#13),      │
                 Booking com exclusion constraint,   │
                 horários livres /slots (#14, #15),  │
                 reserva: services, API e token (#16) │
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
| `core/` | pronto (#3) | `GET /api/v1/health`: 200 quando banco e Redis respondem, 503 quando algum falha; único endpoint que ignora tenant; `core.throttling.ThrottlePorJanela` (throttle por janela fixa com `INCR` atômico e fail-open se o Redis cair, usado por login e reservas); `core.serializers.CleanOnSaveMixin` (escrita em transação, `ValidationError` do model e `constraint_errors` viram 400 no campo, `update` relê com `select_for_update`, gancho `lock_for_write`) | virar "utils" genérico |
| `tenants/` | pronto (#4) | model `Tenant` (`slug`, `name`, `timezone`, `theme` JSON, `is_active`, `booking_min_notice_minutes` e `booking_horizon_days` com validators e check constraints, #15; `booking_cancel_min_hours`, #16); `TenantMiddleware` resolve pelo host e grava em `ContextVar`; `current_tenant()`; `TenantModel` com manager `objects` filtrado e `all_tenants` explícito; `save()`/`delete()`/`bulk_create()`/`bulk_update()`/`update()` recusam cruzar tenant, FK entre `TenantModel`s conferida no `save()`, `raw()` só pelo `all_tenants`; 404 para host desconhecido ou fora de `TENANT_BASE_DOMAINS` (exceto `/api/v1/health`); slugs reservados também por check constraint; `tenant_context()` para tasks e comandos; `ValidatedTenantModel` (`save()`, `bulk_create()`, `bulk_update()` e `update()` com `full_clean`, `constraint_errors` mapeando constraint → campo) e `tenants.admin.TenantModelAdmin` (admin da plataforma lê `all_tenants`, edita dentro de `tenant_context`, sem criar nem apagar) para os apps de negócio | saber de usuários |
| `accounts/` | pronto (#5) | `User` custom (`tenant` nulo = plataforma, `phone` E.164, `login_key` = `USERNAME_FIELD`, `role`; um telefone por barbearia e `is_staff` só na plataforma, por constraint), argon2, `TenantPhoneBackend` (tenant do host, nunca do cliente; recusa senha de `client` de barbearia, ADR 0005), `TenantSessionMiddleware` que encerra sessão de tenant errado, `GET /auth/csrf`, `POST /auth/login` (CSRF obrigatório, limite por IP com `core.throttling.ThrottlePorJanela`), `POST /auth/logout`, `GET /auth/me`; admin e `createsuperuser` (pede o telefone) funcionando | cadastro público, recuperação de senha, verificação de telefone, token para app |
| `catalog/` | pronto (#12) | `Professional` (`display_name`, `user` opcional da mesma barbearia com papel profissional ou dono, `is_active`) e `Service` (`name`, `duration_minutes` 5–480, `price`, `is_active`, restrição `professionals` via `ServiceProfessional`, também `TenantModel`); nomes únicos, sem espaços nas pontas e faixas também por constraint; `ServiceProfessional` com FK compostas `(id, tenant_id)` para serviço e profissional (migration `0002`), então nem SQL cruza barbearia; `ValidatedTenantModel` (validação em `save()` e nas escritas em lote); `User` não vira cliente enquanto estiver ligado a profissional ativo; CRUD em `/api/v1/catalog/{professionals,services}` com `OwnerWritesAnyoneReads` (dono escreve, público lê só os ativos; `is_restricted` na leitura), sem `destroy`, escrita em transação com `select_for_update` e nome duplicado concorrente em 400; admin da plataforma enxerga e edita (`all_tenants` + `tenant_context`), sem apagar | agenda, preço por profissional, comissão, fotos |
| `scheduling/` | pronto (#13, #14, #15, #16) | `Availability` (`professional`, `weekday` 0–6, `start`, `end` em hora local, múltiplos de 5 min) e `AvailabilityException` (`professional`, `date`, `start`/`end` nulos = fechado, preenchidos = janela especial, `note`); ambos `ValidatedTenantModel`, com FK compostas `(professional_id, tenant_id)` (migration `0002`); `clean()` recusa janela cruzando outra do mesmo dia e mistura de fechado com janela na mesma data, constraints para fim > início, faixa de `weekday`, início único por dia (`nulls_distinct=False` nas exceções); `selectors.janelas_do_dia(professional, data)` combina semana padrão e exceções e devolve `Janela(inicio, fim)` em UTC no fuso do tenant; CRUD em `/api/v1/scheduling/{availabilities,availability-exceptions}` com `OwnerOrProfessional` (dono em qualquer agenda, profissional só na própria, 403 fora dela), `DELETE` permitido, `select_for_update` no profissional para serializar escritas na mesma agenda, filtros `professional`, `from`, `to`; admin da plataforma lê e edita, só superuser apaga; `Booking` (`professional`, `customer`, `service`, `slot` `tstzrange` em UTC, `status`, `source`) com `ExclusionConstraint` `scheduling_booking_no_overlap` (`btree_gist`, `professional_id =` e `slot &&`, só `confirmed`/`pending_payment`), check de bordas `[)`, FK compostas para profissional, serviço e cliente (migration `0004`; `accounts_user_id_tenant` na `0002` de accounts); a violação vira `exceptions.HorarioIndisponivel` em `save()`, `bulk_create()`, `bulk_update()` e `update()`, num savepoint; `validate_constraints()` deixa a exclusão para o banco; admin só muda a situação, sem apagar; `selectors.horarios_livres(professional, service, data, agora, passo)` fatia as janelas do dia pela duração do serviço a cada 15 min (`PASSO_PADRAO`), tira o que cruza reserva ativa (`reservas_ativas` com `slot__overlap`) e aplica antecedência mínima e horizonte do `Tenant`; `SlotsView` em `GET /api/v1/slots` (`AllowAny`, `tenant_or_404`, `service`+`day` obrigatórios, `professional` opcional, sem ele junta os ativos que atendem o serviço) responde no fuso do tenant; `SlotDaysView` em `GET /api/v1/slots/days` (`AllowAny`, `service` obrigatório, `professional` opcional) lista as datas de hoje até o fim do horizonte em que algum profissional elegível tem janela (`selectors.dias_com_atendimento`, a mesma regra de `janelas_do_dia`, sem olhar reservas: "há atendimento", não "há vaga"); o filtro `professional` das listas e dos slots passa por `_id_param` (dígitos ASCII, `0` filtra); `services.criar_reserva(professional, service, inicio, phone, name, source, agora)` acha ou cria o cliente sem senha (ADR 0005), sem alterar perfil existente e recusando telefone de equipe, trava o profissional (mesmo lock das escritas de agenda) e só aceita horário que `horarios_livres` oferece, idempotente para o mesmo pedido (`ReservaFeita(reserva, repetida)`), `cancelar_reserva` e `remarcar_reserva` (cancela e cria na mesma transação; se o novo horário falha, a original continua ativa) com lock da linha e prazo `Tenant.booking_cancel_min_hours` que `forcar=True` (dono, profissional) ignora; erros são as exceções de `scheduling.exceptions` (`ReservaRecusada` com `code`: `HorarioIndisponivel`, `HorarioForaDaAgenda`, `ServicoNaoAtendido`, `TelefoneDeEquipe`, `ReservaNaoAtiva`, `PrazoDeCancelamentoVencido`), nunca `IntegrityError`; `BookingViewSet` em `/api/v1/bookings` (nenhuma view grava `Booking`, há teste): `POST` com telefone verificado no piloto cria via `criar_reserva` (201 com `token`; pedido repetido 200 só com `id`, horário e `token` nulo, sem `customer`; `source=painel` para a equipe, dono em qualquer agenda da barbearia e profissional só na própria agenda ativa, vínculo conferido sob trava inclusive na repetição; `csrf_protect` mesmo sem sessão, como no login, para um formulário em outro site não reservar com o navegador do visitante), `POST /{id}/cancel|reschedule` por sessão (dono em tudo, profissional só na própria agenda, 404 fora dela, `forcar=True`), `GET /bookings` (lista, `from` inclusive e `to` exclusive obrigatórios e com fuso, `professional`, `status`, paginada em 50, sem token) e `GET /bookings/{id}` (com o `token` do link para reenviar, a mesma string que o POST devolveu) só pela sessão de equipe, na mesma regra de dono/profissional (404 fora da agenda; a paginação só existe nesta lista), `GET|POST /r/{token}[/cancel|/reschedule]` pelo token do cliente (`forcar=False`, prazo da barbearia); `Booking.rescheduled_to` (self-FK que `remarcar_reserva` grava na cancelada; check `rescheduled_only_cancelled` e FKs compostas `(rescheduled_to_id, tenant_id)` e `(rescheduled_to_id, customer_id)` na migration `0005`: a cadeia que o token segue não muda de barbearia nem de cliente, nem por SQL); `tokens.token_da_reserva`/`reserva_do_token` (`django.core.signing.Signer` sem carimbo de hora, então o token de uma reserva é sempre a mesma string; salt `scheduling.booking`, `booking_id` + `tenant_id`, conferido contra o tenant do host; segue `rescheduled_to` até a reserva vigente, então o link antigo continua valendo depois de remarcar, decisão de 07/12; vencido = fim do horário dessa reserva; 404 `token_invalido`); `ReservaRecusada` vira 409 `{detail, code}`; throttles `BookingIpThrottle` (`bookings.ip`) e `BookingPhoneThrottle` (`bookings.phone`, por tenant+telefone) só na criação e só para quem não é equipe logada, contando com `INCR` por janela fixa (atômico) e deixando passar com aviso no log se o Redis cair; `start` sem fuso é 400 (`InicioComFusoField`) | bloqueio por reserva, agenda da barbearia inteira, feriados automáticos |
| `messaging/agent/` | validação local | [Conversas](agente.md), classificação local ou externa, propostas confirmadas, orçamento por loja e atendimento pela equipe. | Prova com provedor autorizado. |
| `messaging/` | validação local | [Contrato de transporte e acesso do cliente](mensagens.md). Código de uso único, sessão do cliente, `GET /bookings/me`, alterações pelo serviço de agenda, consentimentos e lembretes pelo Celery. | Prova do canal real e política de retenção. |
| `frontend/` | pronto (#6, #17, #18 partes A e B) | SPA React + Vite + TS servida pelo serviço `web` do compose (`ryu.localhost:5173`, proxy de `/api` mantendo o Host); `GET /api/v1/tenant` no boot (`slug`, `name`, `timezone`, `theme`, `booking_horizon_days`, que limita a tira de dias do seletor de horário) e `theme` aplicado como variáveis CSS antes da primeira tela (chave aninhada → `--a-b`, valores padrão em `tokens.css`); cliente `openapi-fetch` tipado por `schema.d.ts`, gerado de `frontend/openapi.json` (um teste do back compara com o schema real); rotas `/` (fluxo de agendamento do cliente, `pages/BookingPage` + `booking/`: serviço → profissional (pulado com um só) → dia e horário de `GET /slots` → resumo → telefone e nome → confirmação com o link `/r/<token>`), `/r/:token` ("Meu horário", `pages/MyBookingPage`: lê, cancela e remarca pelo token) e `/painel` (login por senha, recusa conta de cliente; agenda do dia e da semana no fuso da barbearia, cancelar e reenviar link do cliente por cópia ou WhatsApp; o painel tem abas Agenda (com bloqueio de dia ou janela especial), Disponibilidade (semana padrão), Conversas e Catálogo (só dono), e o seletor de horário desabilita os dias sem atendimento de `GET /slots/days`; a SPA consulta a sessão também na etapa de verificação e em `/meus-horarios`); erros da API tratados pelo `code`; host da plataforma mostra aviso | cadastro da equipe, recuperação de senha |
| `infra/` | configuração e scripts | compose de hml/prod (proxy, api, worker, beat, PgBouncer, RabbitMQ, Postgres, Redis, cloudflared), backup no R2 | nada na v0.1 |
| `docs/adr/` | esta issue (#7) | uma decisão por arquivo, numerada | diário de trabalho |

Módulos previstos a partir da v0.2 (`billing`, `club`, `messaging`,
`analytics`) seguem a mesma regra: regras em `services/` e `selectors/`, views finas,
`TenantModel` em todo model de negócio.

## Confirmações e respostas públicas

A criação e as rotas por link usam serializers sem o perfil do cliente. O painel recebe
`customer` por sessão autorizada. O link consulta a reserva vigente. A SPA envia o
`Booking-Id` exibido ao confirmar, para que uma alteração em outra aba não alcance a sucessora.

A chave opcional `Idempotency-Key` identifica uma tentativa lógica na barbearia.
`BookingOperation` guarda a chave, a assinatura HMAC do pedido, o instante e a referência
à reserva. A FK composta impede vínculos entre barbearias. Uma trava transacional do
PostgreSQL por barbearia e chave serializa reenvios, inclusive o primeiro. A operação e a
reserva confirmam ou revertem juntas. Não há cópia de telefone, nome ou link na tabela.
Pedidos sem chave continuam usando a regra de repetição de reserva ativa da ADR 0005.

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
| `REDIS_CONNECT_TIMEOUT`, `REDIS_SOCKET_TIMEOUT` | `1` e `2` segundos | iguais; Redis parado cai no fail-open do throttle em vez de prender o pedido |
| `CELERY_BROKER_URL` | não usado na v0.1 | `amqp://…@rabbitmq:5672/<vhost>` a partir da v0.2 |
| `DJANGO_API_DOCS_ENABLED` | sempre ligado | `0` por padrão |

Um `.env.example` na raiz lista as variáveis com os valores de dev; `.env` fica fora do git.

## Qualidade e entrega

- CI em todo PR (`.github/workflows/ci.yml`): ruff, mypy, pytest com Postgres 16 e Redis 7;
  lint, typecheck, testes e build do front; gitleaks no histórico; autoria de cada commit em
  `.github/allowed-authors.txt`.
- Testes de isolamento de tenant e de sessão por subdomínio são critério de pronto das
  issues #4 e #5, não opcionais.
- Tag `v0.1.0` fecha a milestone quando: `docker compose up` sobe tudo, login em
  `ryu.localhost` funciona como cliente e como barbeiro e a sessão é recusada em
  `outra.localhost`.
