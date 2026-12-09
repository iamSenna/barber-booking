# ADR 0004 · Operação e escala: VM atual em containers, PgBouncer e RabbitMQ

- Status: aceito (PR #21, 2026-12-01)
- Data: 2026-12-01
- Decide: iamSenna

## Contexto

Uma pessoa opera o produto. A única máquina disponível hoje é uma VM compartilhada com
outros trabalhos (8 vCPUs e 15,6 GB no total), podman rootless emulando docker, compose
2.26, sem sudo, portas só acima de 1024, e containers não voltam no reboot sem política de
restart. A carga prevista para os próximos 12 a 18 meses é de dezenas a
algumas centenas de barbearias pequenas (poucas dezenas de reservas por dia cada). O
gargalo esperado não é o banco, é o agente de IA da v0.3 (latência e custo de LLM).

Três coisas precisam ser decididas antes da hml (#20), porque mudar depois obriga a revisar
código: onde roda, como a aplicação fala com o Postgres e qual é o broker da fila.

## Decisão

1. **Hml e prod rodam na VM atual, em containers, até existir outro host.** Dois projetos
   compose separados (`barber-hml`, `barber-prod`), cada um com seu Postgres, PgBouncer,
   RabbitMQ, Redis, api, worker, beat, proxy e cloudflared. Nada publicado fora de
   `127.0.0.1`; a entrada é só pelo Cloudflare Tunnel. Como a VM é compartilhada, todo
   serviço tem limite de memória no compose e `restart: unless-stopped`.
2. **Tudo preparado para trocar de host sem reescrever nada.** Um só
   `infra/compose.yaml`, com um arquivo de ambiente por projeto (`hml.env`, `prod.env`, fora
   do git). Configuração apenas por variável de ambiente, volumes nomeados, nenhum caminho
   do host, imagens publicadas no GHCR pelo CI com a tag da release e puxadas pela VM.
   Um alvo `make deploy ENV=hml TAG=v0.2.0` faz pull, `migrate`, `up -d` e espera o health
   check. Migrar de máquina é: restaurar o dump, copiar o `.env`, trocar o token do túnel.
3. **PgBouncer desde o início, em `transaction` pooling.** `api`, `worker` e `beat` só
   conhecem o PgBouncer; o Postgres não aceita conexão de mais ninguém. No Django:
   `CONN_MAX_AGE=0`, `DISABLE_SERVER_SIDE_CURSORS=True`, nenhum `SET` de sessão nem
   advisory lock fora de transação. O RLS futuro (ADR 0002) usa `SET LOCAL` dentro da
   transação, compatível com esse modo.
4. **RabbitMQ como broker do Celery.** Filas duráveis e nomeadas (`default`, `messaging`,
   `agent`), um processo de worker por fila para a lentidão de uma não travar as outras,
   `acks_late=True` e `task_reject_on_worker_lost=True` (uma task do agente de 20 s não se
   perde quando o worker morre), dead-letter para o que falha repetido. Sem result backend
   do Celery: o estado de qualquer job vive no Postgres, com o negócio. Toda task é
   idempotente e recebe `tenant_id` explícito (ADR 0002).
5. **Redis fica para cache, locks e rate limit**, não para fila.
6. **Observabilidade mínima na hml:** health check em todo serviço, Uptime Kuma olhando
   `/api/v1/health` por fora do túnel, logs em JSON no stdout. GlitchTip entra quando houver
   erro de produção para olhar (previsto para a v0.3).
7. **Backup:** `pg_dump` noturno criptografado para o Cloudflare R2, retenção de 30 dias,
   restauração testada ao menos uma vez por mês e documentada. RabbitMQ e Redis não entram
   no backup: fila e cache são efêmeros e as tasks são idempotentes.
8. **Critérios para mudar este desenho** (qualquer um dispara a revisão): p95 da API acima
   de 500 ms sustentado por uma semana; banco acima de 20 GB; CPU média da VM acima de 60 %;
   ou um segundo produto precisando da mesma VM. A ordem de saída é: Postgres gerenciado
   primeiro, depois worker em host separado, só então réplicas da `api` atrás do proxy.

## Alternativas consideradas

| Alternativa | Por que não |
| --- | --- |
| Redis como broker | Sem ack real: entrega depende de `visibility_timeout`, que dá problema exatamente com as tasks longas do agente; sem dead-letter nativa; roteamento por fila mais fraco. Mais simples para um MVP, e por isso fica como opção revisitável, mas trocar depois obriga a reconfigurar filas e workers em produção. |
| Sem PgBouncer, `CONN_MAX_AGE` curto | `api` + `worker` + `beat` × réplicas estoura `max_connections` cedo; pôr o pooler depois obriga a caçar código que assume sessão (cursores, `SET`, locks). |
| VPS dedicado agora | Custo mensal antes de ter barbeiro piloto. O desenho já permite migrar quando fizer sentido. |
| Postgres gerenciado agora | Mesmo motivo; é o primeiro passo de saída, não o começo. |
| Kubernetes | Uma pessoa operando; compose cobre o tamanho previsto e é o que roda na VM atual. |

## Consequências

- Dois containers a mais (PgBouncer e RabbitMQ, cerca de 250 MB juntos) e dois serviços a
  mais para monitorar.
- Código nunca depende de estado de sessão do Postgres; isso é regra de revisão, não
  configuração.
- O CI não sobe RabbitMQ: tasks são testadas chamando a função diretamente ou com
  `task_always_eager`. Teste de integração da fila fica para a hml.
- Risco aceito: VM única e compartilhada é ponto único de falha. Mitigam o backup fora da
  VM, os limites por serviço e o caminho de migração descrito acima.
- Este repositório é público: nada aqui nomeia a máquina, o domínio real, os túneis ou as
  credenciais usadas na operação (o dono do repositório, sim; ele é público de qualquer
  forma). A primeira versão deste texto dizia de quem era a VM e continua no histórico do
  git; é dado já publicado e aceito como tal. Ver `docs/repo-publico.md`.
- Supera a frase da ADR 0001 que previa Redis como broker; a ADR 0001 foi corrigida no mesmo
  PR porque ainda estava "proposta".
