# barber-booking

Agendamento para barbearias com reserva pelo site, painel da equipe e [agente opcional pelo WhatsApp](docs/agente.md).

[Canal de mensagens e simulador local](docs/mensagens.md) para testar a verificação por WhatsApp antes da reserva, a área do cliente em `/meus-horarios`, o reenvio de links e os lembretes opcionais.

[Piloto controlado](docs/piloto.md) com verificação prévia, roteiro de teste e conferência de recibos.

Stack: Django + DRF (back) e React + Vite + TypeScript (front).

O planejamento está nas milestones v0.1 a v0.4 e nas issues deste repositório.

## Estrutura

```
backend/      API Django (Dockerfile próprio)
frontend/     SPA React + Vite + TS (cliente em /, painel em /painel)
infra/        infraestrutura das próximas milestones (hml, backup)
docs/         architecture.md (módulos da v0.1), adr/ (decisões de arquitetura) e repo-publico.md (o que não entra num repositório público)
compose.yaml  ambiente de dev: api, web (Vite), postgres 16 e redis 7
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

Pela ADR 0005 o login por senha é só de dono, profissional e contas da plataforma: o cliente de barbearia não tem senha, entra pelo telefone no fim do agendamento (#16, #17) e acessa a própria reserva por um link assinado; na área do cliente, por código no WhatsApp. O `TenantPhoneBackend` recusa a senha de uma conta `client` de barbearia mesmo que alguém a tenha definido pelo admin (responde como senha errada); a conta da plataforma entra qualquer que seja o `role`. A rota `/` da SPA é o fluxo de agendamento do cliente (#17); o login por senha fica em `/painel`.

Catálogo (issue #12): o dono (`role=owner`) cadastra quem atende e o que vende em `/api/v1/catalog/professionals` e `/api/v1/catalog/services` (`GET` lista, `POST` cria, `GET`/`PATCH`/`PUT` por `id`; não há `DELETE`: desativa com `is_active=false`, porque reservas vão apontar para eles). Profissional: `display_name` e `user` opcional (conta desta barbearia com papel profissional ou dono; vazio é um barbeiro sem login). Serviço: `name`, `duration_minutes` (5 a 480), `price` (decimal como string, `"35.00"`) e `professional_ids` (vazio: qualquer profissional atende). A leitura traz `is_restricted`: na leitura pública `professional_ids` só lista os ativos, então restrito com a lista vazia significa que ninguém atende no momento. Nomes são salvos sem espaços nas pontas; nome repetido na barbearia é 400 mesmo com duas requisições ao mesmo tempo. Sem login, qualquer um lê só os ativos da barbearia do host, para o fluxo do cliente; cliente e profissional logados não escrevem (403); host da plataforma responde 404 `platform_host` em qualquer método. No admin da plataforma dá para ver e editar, nunca apagar.

Agenda, parte 1 (issue #13): cada profissional tem uma semana padrão em `/api/v1/scheduling/availabilities` (`professional`, `weekday` 0=segunda a 6=domingo, `start`, `end`) e exceções por data em `/api/v1/scheduling/availability-exceptions` (`professional`, `date`, `start`/`end` nulos fecham o dia; preenchidos substituem a semana padrão naquela data; `note` opcional). Horários são hora local da barbearia (`Tenant.timezone`), em múltiplos de 5 min, com fim depois do início; almoço são duas linhas no mesmo dia; janelas do mesmo dia não se cruzam (podem encostar), e uma data fechada não aceita janela especial nem o contrário, tudo 400 no campo (`start`, `end`, `date`) e também por constraint no banco. O dono (`role=owner`) mexe na agenda de qualquer profissional; a conta profissional só na própria (lista só as suas, 403 ao escrever na de outro). Aqui há `DELETE`, porque ainda não existe reserva apontando para janela. Filtros: `?professional=<id>`; nas exceções também `?from=AAAA-MM-DD&to=AAAA-MM-DD`. Cliente e anônimo recebem 403, host da plataforma 404 `platform_host`. Quem calcula o dia é `scheduling.selectors.janelas_do_dia(professional, data)`: devolve `[Janela(inicio, fim)]` em UTC, convertendo a hora local no fuso da barbearia no próprio dia (com horário de verão, "9h" continua sendo 9h no relógio da parede; a janela em UTC muda de tamanho só no dia da virada, como o `zoneinfo` faz).

Agenda, parte 2 (issue #14): a reserva é o model `scheduling.Booking` (profissional, cliente, serviço, `slot` como `tstzrange` em UTC, `status` `confirmed`/`pending_payment`/`cancelled`/`done`/`no_show`, `source` `link`/`whatsapp`/`painel`). Quem garante que não há conflito é o banco: a constraint de exclusão `scheduling_booking_no_overlap` (`btree_gist`, migration 0003) recusa dois `slot` que se cruzem para o mesmo profissional entre reservas ativas (`confirmed` e `pending_payment`); cancelada, atendida e falta liberam o horário na hora. Em duas transações ao mesmo tempo a segunda espera a primeira e, se ela confirmou, recebe `scheduling.exceptions.HorarioIndisponivel`, a mesma exceção que `save()`, `bulk_create()` e `update()` levantam no caso simples (traduzida num savepoint, então a transação de fora continua útil). Duas check constraints completam: `slot` sempre `[)`, sem borda ausente nem `infinity`; e `update()` passa pelas mesmas validações do `save()` (slot e cliente da barbearia). Profissional, serviço e cliente têm FK compostas por barbearia (migration 0004). Ainda não há API nem services de reserva: criar, cancelar e remarcar, conferindo agenda e serviço, são a #16. No admin da plataforma a reserva aparece com tudo somente leitura, menos a situação; não se apaga, e reativar num horário que outra ocupou vira aviso no formulário.

Horários livres (issue #15): `GET /api/v1/slots?service=<id>&day=AAAA-MM-DD[&professional=<id>]` é público (sem login, só o host da barbearia; host da plataforma 404 `platform_host`) e responde `{day, timezone, step_minutes, slots: [{start, end, professional}]}` com `start`/`end` em ISO 8601 no fuso da barbearia. O cálculo é `scheduling.selectors.horarios_livres(professional, service, data)`: pega as janelas do dia (#13), fatia de 15 em 15 min (`PASSO_PADRAO`) pela duração do serviço, só entra o horário cuja duração inteira cabe na janela, e tira tudo que cruza uma reserva ativa (`confirmed` ou `pending_payment`, #14), mesmo marcada fora da grade; cancelada, atendida e falta não bloqueiam. Duas regras ficam no `Tenant`, editáveis no admin: `booking_min_notice_minutes` (padrão 60, até uma semana) corta o começo do dia de hoje, e `booking_horizon_days` (padrão 30, 1 a 365) inclui hoje e o último dia, hoje + N, em `/slots`, `/slots/days` e no seletor; dia passado ou além do horizonte devolve lista vazia, nunca erro. Sem `professional`, a resposta junta os profissionais ativos que atendem o serviço (serviço sem profissional vinculado vale para todos), ordenados por horário e depois por profissional. `service` ausente, inexistente, inativo ou de outra barbearia, `day` inválido e `professional` que não atende aquele serviço são 400 no campo. Virada de horário de verão: a hora que não existe não vira horário e a duração em UTC continua a do serviço, o teste é com Nova York em 8/3/2026.

Reserva, parte 1 (issue #16, services): quem grava `Booking` são os services de `scheduling.services`, nunca uma view. `criar_reserva(professional=, service=, inicio=, phone=, name=)` acha ou cria o cliente pelo telefone (conta `client` sem senha, ADR 0005) na mesma transação, sem alterar o perfil de quem já tem conta e recusando telefone de dono ou profissional (`TelefoneDeEquipe`), e só aceita um horário que `horarios_livres` (#15) oferece; o mesmo pedido repetido devolve a reserva que já existe (`repetida=True`) em vez de "horário indisponível". `cancelar_reserva` e `remarcar_reserva` travam a linha, recusam reserva que não está ativa e, para o cliente, respeitam `Tenant.booking_cancel_min_hours` (padrão 2 h antes do início; `forcar=True` é para dono e profissional). Remarcar é cancelar e criar numa transação só: se o novo horário falha, a original continua como estava. Os erros são as exceções de `scheduling.exceptions` (`HorarioIndisponivel`, `HorarioForaDaAgenda`, `ServicoNaoAtendido`, `TelefoneDeEquipe`, `ReservaNaoAtiva`, `PrazoDeCancelamentoVencido`), cada uma com um `code` estável. Criar e remarcar travam a linha do profissional (o mesmo `select_for_update` das escritas de agenda), então uma edição de janela não passa entre a checagem do horário e a gravação, e duas remarcações cruzadas entram em fila em vez de travar o banco.

Reserva, parte 2 (issue #16, API): `POST /api/v1/bookings` exige sessão de equipe ou verificação do número do cliente no piloto e recebe `{professional, service, start, phone, name}`, com `start` sendo um `start` de `GET /slots` (ISO 8601 **com** fuso; sem fuso é 400). Responde 201 com a reserva (`id`, `professional`, `service`, `start`/`end` no fuso da barbearia, `timezone`, `status`, `source`) e o `token` do link "meu horário"; o mesmo pedido repetido (reserva ainda ativa) responde 200 só com `id`, `start`/`end`, `timezone` e `token` nulo, sem `customer` (decisões de 03/12 e 05/12: repetir o pedido não prova ser o cliente; o cliente verificado pode solicitar o reenvio em Meus horários). O que a agenda recusa é 409 com `{detail, code}` e o `code` da exceção do service (`horario_indisponivel`, `horario_fora_da_agenda`, `servico_nao_atendido`, `telefone_de_equipe`, `reserva_nao_ativa`, `prazo_vencido`); 400 fica para pedido mal formado. O token (`django.core.signing`, com `booking_id` e `tenant_id`) é a chave do cliente: `GET /api/v1/bookings/r/<token>` lê, `POST …/r/<token>/cancel` cancela e `POST …/r/<token>/reschedule` (`{start}`) remarca, respeitando `Tenant.booking_cancel_min_hours`. Remarcar devolve a reserva nova com um `token` novo, e a cancelada guarda `rescheduled_to` (o id da nova, também na resposta); o link antigo continua valendo (decisão de 07/12): o token segue essa cadeia até a reserva vigente, então o link que ficou no WhatsApp abre, cancela e remarca o horário atual. Vale até o fim do horário dessa reserva. O token só alcança aquela cadeia, naquela barbearia; adulterado, vencido, de outra barbearia ou de reserva inexistente é 404 `token_invalido`. Pela sessão, o dono cancela e remarca qualquer reserva em `POST /api/v1/bookings/<id>/cancel|reschedule`, o profissional só as da própria agenda (as outras são 404), sem prazo; cliente logado e anônimo recebem 403. Criar pela equipe grava `source=painel`. O dono pode reservar para qualquer profissional da barbearia. Cada profissional só pode criar na própria agenda ativa. A API responde 403 em outra agenda ou sem vínculo ativo, mesmo ao repetir um pedido. Clientes continuam escolhendo quem atende o serviço. Rate limit na criação, por IP (`BOOKINGS_IP_RATE`) e por telefone na barbearia (`BOOKINGS_PHONE_RATE`), 429 com `Retry-After`; a equipe logada fica fora. O contador é um `INCR` por janela fixa no Redis (atômico, pedidos simultâneos não passam do limite); com o Redis fora do ar o limite deixa passar e registra um aviso no log (a reserva continua, o banco já impede duplicidade). Nenhuma view grava `Booking` (há teste disso). `GET /api/v1/bookings/me` lista os horários do cliente verificado.

**Privacidade e reenvios.** A criação e todas as respostas por link omitem `customer`.
O perfil fica restrito às rotas de equipe. Para criar, remarcar ou cancelar por link,
a SPA envia `Idempotency-Key` (UUID por intenção). O mesmo pedido usa a mesma chave.
Uma criação repetida mantém a resposta 200 sem novo token. Uma confirmação já superada
ou o uso da mesma chave com dados diferentes resulta em 409. Uma reserva nova após
cancelamento exige outra intenção. Ao remarcar ou cancelar pelo link, `Booking-Id` indica
a reserva exibida para confirmação. Se ela mudou, a SPA relê a vigente. Ambos os headers
são opcionais para clientes antigos, que não têm a proteção contra reenvios tardios.
Remarcar para o mesmo início mantém a reserva existente.

Na subida a API roda as migrations. O código de `backend/` é montado no container, então o servidor recarrega sozinho quando você salva um arquivo. Se você tinha o banco de dev de antes da issue #5 (User custom), rode `make reset` uma vez.

A SPA sobe em http://ryu.localhost:5173 (serviço `web`, Vite com hot reload; o `npm ci` roda na primeira subida). O Vite repassa `/api` para a api mantendo o host, então o tenant, o CSRF e o cookie de sessão funcionam como na api direta. Em `http://localhost:5173` (plataforma) a SPA só avisa que ali não há barbearia. Rotas (#17): `/` é o agendamento do cliente (serviço → profissional, escondido quando só um atende → dia e horário de `GET /slots` → resumo → telefone e nome, sem senha → confirmação com o link "Meu horário"); `/r/<token>` é "Meu horário" (vê, cancela e remarca a própria reserva pelo token; o link antigo continua valendo depois de remarcar); `/painel` é o login por senha da equipe (recusa conta de cliente). Também dá para rodar fora do container, com Node 24: `cd frontend && npm ci && npm run dev` (a api continua no compose, em `127.0.0.1:8000`).

- Tema por barbearia: `GET /api/v1/tenant` devolve `slug`, `name`, `timezone` e `theme`; a SPA aplica o `theme` como variáveis CSS no `<html>` antes de desenhar qualquer tela. Chaves aninhadas viram nomes com hífen: `{"color": {"primary": "#c8102e"}, "radius": "8px"}` → `--color-primary` e `--radius`. Os tokens com valor padrão estão em `frontend/src/theme/tokens.css` (`--color-bg`, `--color-surface`, `--color-text`, `--color-primary`, `--color-on-primary`, `--font-family`, `--radius`…); chave desconhecida é ignorada; chave fora de `[a-z0-9]` com hífen simples entre partes, valor com `url(`, `;`, `{`, barra invertida ou mais de 200 caracteres, e aninhamento acima de 4 níveis são descartados. Em `http://ryu.localhost:5173`, um 404 com `code: tenant_not_found` (barbearia inexistente ou inativa) mostra "Barbearia não encontrada"; só o 404 com `code: platform_host` mostra a página da plataforma.
- Cliente da API: `frontend/src/api/schema.d.ts` é gerado do OpenAPI commitado em `frontend/openapi.json` (`openapi-typescript`) e usado com `openapi-fetch`, que já manda o `X-CSRFToken`. Mudou a API? `make openapi` regenera os dois; um teste do backend falha se o `openapi.json` ficar para trás.

As portas só ficam expostas em `127.0.0.1`. Os valores padrão servem para dev e podem ser trocados com variáveis de ambiente (exportadas no shell ou num arquivo de ambiente na raiz, que fica fora do git; há um exemplo com os valores de dev na raiz para copiar):

| Variável | Padrão | Uso |
| --- | --- | --- |
| `API_PORT` | `8000` | porta da api no host |
| `WEB_PORT` | `5173` | porta da SPA (Vite) no host |
| `POSTGRES_HOST_PORT` | `5432` | porta do postgres no host |
| `REDIS_HOST_PORT` | `6379` | porta do redis no host |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `barber` | banco de dev |
| `DJANGO_SECRET_KEY` | valor fixo de dev | nunca use fora de dev |
| `DJANGO_DEBUG` | `1` | |
| `DJANGO_ALLOWED_HOSTS` | `localhost,.localhost,127.0.0.1` | inclui os subdomínios `*.localhost` dos tenants |
| `TENANT_BASE_DOMAINS` | `localhost,127.0.0.1` | domínios cujo primeiro subdomínio é o slug da barbearia (`ryu.localhost` → `ryu`); o próprio domínio base é a plataforma |
| `AUTH_LOGIN_RATE` | `10/min` | tentativas de login por IP antes do 429 |
| `BOOKINGS_IP_RATE` | `20/min` | pedidos de reserva por IP antes do 429 (`POST /api/v1/bookings`, sem sessão de equipe) |
| `BOOKINGS_PHONE_RATE` | `5/min` | pedidos de reserva por telefone na barbearia antes do 429 |
| `NUM_PROXIES` | `0` | proxies confiáveis entre a internet e a api (ADR 0004: proxy TLS e cloudflared). Os limites por IP leem `X-Forwarded-For` esse número de saltos de trás para a frente; `0` usa `REMOTE_ADDR`. Em hml/prod precisa bater com a cadeia real, senão todos os clientes dividem o IP do proxy ou um cliente forja o próprio |

### Settings

`backend/config/settings/` tem `base.py` (comum), `dev.py` (compose, testes e CI) e `prod.py` (atrás de proxy com TLS). O `manage.py` usa `dev` por padrão; `wsgi.py` e `asgi.py` usam `prod`. Para trocar, defina `DJANGO_SETTINGS_MODULE`.

Em prod, além das variáveis acima: `TENANT_BASE_DOMAINS` recebe o domínio real (`<dominio>`), `DJANGO_ALLOWED_HOSTS` precisa ser definida (sem padrão: vazia, toda requisição dá 400), `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_SECURE_HSTS_SECONDS` (padrão `3600`), `DJANGO_SECURE_HSTS_PRELOAD` (padrão `0`), `DJANGO_API_DOCS_ENABLED` (padrão `0`, esconde schema e docs) e `DJANGO_CONN_MAX_AGE` (padrão `0`, porque a api fala com o PgBouncer em `transaction` pooling, ADR 0004; cursores do lado do servidor ficam desligados pelo mesmo motivo).

## hml e prod

A [issue #45](https://github.com/iamSenna/barber-booking/issues/45) prevê um ambiente único até a entrada de clientes reais. O [guia de infraestrutura](infra/README.md) cobre o preparo sem deploy, a primeira execução autorizada, a barbearia de teste e a restauração descartável. A entrada é pelo Cloudflare Tunnel, sem publicar portas no host. Os dados e segredos de operação ficam fora do Git.

## CI

Todo PR para a `main` roda o workflow `.github/workflows/ci.yml`:

- `backend`: ruff (lint e formatação), mypy e pytest com Postgres 16 e Redis 7; o pytest inclui a geração do OpenAPI sem warnings, a comparação com `frontend/openapi.json` e o `check --deploy` das settings de prod
- `frontend`: `npm ci`, lint (eslint), typecheck (`tsc -b`), testes (`npm test`) e build (Vite) com Node 24
- `infra`: `docker compose config` com o exemplo de ambiente, sintaxe dos scripts e build das três imagens (api, web com `caddy validate`, backup), ensaio em Compose descartável com cadastro, prova HTTP e restauração, sem publicar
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
