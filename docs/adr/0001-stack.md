# ADR 0001 · Stack: Django + DRF no back, React + Vite + TypeScript no front

- Status: proposto (vira "aceito" quando o PR da issue #7 entrar na `main`)
- Data: 2026-12-01
- Decide: iamSenna

## Contexto

O produto é um agendamento online multi-tenant para barbearias: link de agendamento por
barbearia, painel do barbeiro e, nas versões seguintes, agente no WhatsApp e sinal por Pix.
Roda numa VM própria atrás da Cloudflare, mantido por uma pessoa. Precisa de:

- regras de agenda que não possam ser contornadas (conflito de horário é garantido no banco);
- admin pronto para suporte e back-office, sem construir tela para isso;
- API documentada para o front web, o agente de WhatsApp e, depois, um app nas lojas;
- fila e agendador para lembretes, expiração de reserva e reconciliação de pagamento.

## Decisão

- **Back-end:** Django 5.2 + Django REST Framework, monolito modular com um app por domínio
  (`tenants`, `accounts`, `catalog`, `scheduling`, `billing`, `club`, `messaging`,
  `analytics`). Regras de negócio ficam em `services/` (escrita) e `selectors/` (leitura);
  views, admin, comandos e o agente só chamam esses módulos.
- **API:** `/api/v1`, OpenAPI gerado pelo drf-spectacular, somente JSON. DRF fechado por
  padrão (`IsAuthenticated` + sessão); cada rota pública libera o acesso explicitamente.
- **Banco:** PostgreSQL 16, um banco para todos os tenants (ver ADR 0002). Usamos recursos do
  Postgres sem medo de lock-in: `tstzrange` + `EXCLUDE USING gist` para conflito de horário.
- **Cache, locks e rate limit:** Redis 7.
- **Worker:** Celery com broker RabbitMQ (ADR 0004), a partir da v0.2 (primeiro job: liberar
  reserva `pending_payment` vencida). Até lá não entra no compose.
- **Front-end:** SPA React + Vite + TypeScript, duas superfícies no mesmo app (cliente em `/`,
  painel em `/painel`). Cliente HTTP gerado do OpenAPI. Tokens de tema por tenant viram
  variáveis CSS; componentes nunca usam cor fixa.
- **Qualidade:** ruff, mypy estrito com django-stubs, pytest com Postgres real no CI;
  lint, typecheck e build do front; gitleaks; checagem de autoria dos commits.
- **Infra:** Docker Compose em dev; hml e prod na VM atual com projetos compose separados,
  PgBouncer na frente do Postgres, publicados por Cloudflare Tunnel (sem porta aberta).
  Detalhes e critérios de saída na ADR 0004.

## Alternativas consideradas

| Alternativa | Por que não |
| --- | --- |
| FastAPI + SQLAlchemy | Sem admin, sem auth/sessão/CSRF prontos, sem migrations integradas. Tudo isso teria que ser escrito e mantido por uma pessoa só. |
| Node (NestJS/Next) full-stack | Equipe de uma pessoa com mais experiência em Python no back; Django resolve admin e auth de graça. O front continua em TypeScript. |
| Next.js no lugar de Vite | SSR não ajuda num app atrás de login e com tema por tenant resolvido no boot; Vite é mais simples de empacotar com Capacitor depois. |
| SQLite | Não tem exclusion constraint nem `tstzrange`; a garantia de conflito voltaria para a aplicação. |
| Templates Django (sem SPA) | Painel e fluxo do cliente são interativos no celular e o mesmo código vai para as lojas via Capacitor. |

## Consequências

- Ganhamos admin, auth, migrations e ORM maduros; o custo é seguir o jeito Django
  (custom User cedo, settings por ambiente, apps bem separados).
- OpenAPI vira contrato: mudar a API sem regenerar o cliente quebra o build do front, de
  propósito.
- Duas linguagens (Python e TypeScript) e dois toolchains no CI.
- Celery e worker são custo fixo a partir da v0.2; aceito porque lembrete, expiração e
  reconciliação não cabem no ciclo de request.
