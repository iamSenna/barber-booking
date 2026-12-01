# ADR 0002 · Multi-tenant por linha, com o tenant resolvido pelo host

- Status: aceito (PR #21, 2026-12-01)
- Data: 2026-12-01
- Decide: iamSenna
- Relacionadas: ADR 0001 (stack), ADR 0003 (conta e sessão por subdomínio)

## Contexto

Cada barbearia é um tenant com dados próprios (profissionais, serviços, clientes, agenda,
pagamentos) e tema próprio. Um barbeiro autônomo é um tenant com um único profissional; equipe
é uma flag, não um produto separado. Dezenas a centenas de tenants pequenos, não milhares.

O requisito duro é **nenhum vazamento entre barbearias**: uma query esquecida não pode listar
a agenda de outra. O requisito prático é uma pessoa mantendo tudo: migrations, backup e
restauração precisam ser triviais.

## Decisão

1. **Um banco, um schema, `tenant_id` em toda tabela de negócio.** Cada model de negócio tem
   `tenant = ForeignKey(Tenant, on_delete=PROTECT)`; chaves únicas de negócio são sempre
   compostas com o tenant (`unique_together = [("tenant", "slug")]` etc.).
2. **Tenant vem do host.** O slug do tenant é o primeiro rótulo do host:
   `ryu.<dominio>` → `Tenant(slug="ryu")`. Em dev, `ryu.localhost` (o Django já aceita
   `.localhost` em `ALLOWED_HOSTS`). Um middleware em `tenants` resolve o tenant uma vez por
   requisição; host sem tenant ativo responde **404**, nunca um tenant padrão.
3. **Domínio raiz e rótulos reservados são da plataforma.** O apex (`<dominio>`) e os
   rótulos `www`, `api`, `admin`, `painel`, `hml`, `static`, `media` nunca viram slug de
   tenant (validação no model). Nesses hosts só existem o admin do Django e, depois, o
   cadastro de barbearia. Rotas de negócio exigem tenant.
4. **Tenant corrente em `contextvars`, não só em `request`.** O middleware grava o tenant num
   `ContextVar`; `tenants.current_tenant()` lê de qualquer lugar (views, services, tasks do
   Celery, comandos de gerenciamento). Tasks recebem `tenant_id` explícito e ativam o
   contexto antes de rodar.
5. **Manager padrão filtrado.** Todo model de negócio herda de `TenantModel`, cujo manager
   padrão (`objects`) filtra por `current_tenant()` e recusa operar sem tenant ativo
   (`TenantRequired`). Um segundo manager, `all_tenants`, fica explícito e serve ao admin, a
   migrations de dados e a relatórios da plataforma. `save()` preenche `tenant` com o corrente
   quando vier vazio e recusa gravar em tenant diferente do corrente.
6. **Teste de isolamento obrigatório.** Toda issue que cria model de negócio entrega um teste
   com dois tenants em que um não lê, não altera e não apaga dado do outro.
7. **RLS do Postgres fica como reforço futuro**, não como primeira linha: a aplicação já
   filtra; RLS entraria por `SET LOCAL app.tenant_id` por transação quando houver acesso ao
   banco fora do Django (BI, réplica de leitura).

## Alternativas consideradas

| Alternativa | Por que não |
| --- | --- |
| Schema por tenant (django-tenants) | Migration roda N vezes; backup e restauração por tenant são mais fáceis, mas o custo operacional cresce com cada barbearia nova e o admin da plataforma fica desconfortável. Nosso tenant é pequeno demais para justificar. |
| Banco por tenant | Mesmo problema, maior. Só faria sentido com exigência contratual de isolamento físico. |
| Tenant pelo caminho (`/ryu/...`) | Cookie de sessão não separa por caminho sem truques; link da barbearia fica menos "dela"; domínio próprio depois (Cloudflare for SaaS) é natural com host, não com caminho. |
| Tenant por header (`X-Tenant`) | Serve para API, não para o navegador abrindo o link; o host já carrega a informação. |
| Tenant só em `request.tenant` | Celery, comandos e signals não têm request; o filtro falharia silenciosamente fora do ciclo HTTP. |

## Consequências

- Uma migration, um backup, um `pg_dump` noturno. Restaurar um tenant só exige filtrar por
  `tenant_id` no restore, que é raro e aceitável.
- Código novo precisa pensar em tenant o tempo todo: índices começam por `tenant_id`, uniques
  são compostas, fixtures de teste criam o tenant primeiro. O `TenantModel` e o teste de
  isolamento tornam isso rotina.
- `all_tenants` é um ponto de atenção em revisão: toda ocorrência fora de `admin.py`,
  migrations e `platform/` precisa de justificativa no PR.
- O DNS precisa de wildcard (`*.<dominio>`) e o certificado também (resolvido pela Cloudflare).
  Isso bloqueia a hml da v0.2 até o domínio estar decidido.
- Hosts desconhecidos dão 404 em vez de uma página genérica; o health check (`/api/v1/health`)
  é a exceção e funciona em qualquer host, porque o orquestrador o chama direto no container.
