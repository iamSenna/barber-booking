# infra: hml e prod

Como a plataforma roda fora do dev, seguindo a [ADR 0004](../docs/adr/0004-operacao-e-escala.md)
(issue #20): uma VM compartilhada, containers rootless, nenhuma porta publicada, entrada só
pelo Cloudflare Tunnel. O compose de dev continua na raiz (`compose.yaml`); aqui fica o de
hml/prod. Nada neste diretório tem valor real: domínios, buckets e tokens vêm do arquivo de
ambiente, que fica fora do git (`*.env` está no `.gitignore`).

```
infra/
  compose.yaml        um arquivo para hml e prod; o projeto compose separa os ambientes
  hml.env.example     todas as variáveis, com placeholders; copie para hml.env / prod.env
  deploy.sh           pull → dependências → migrate → troca da aplicação → health
  caddy/Caddyfile     SPA + proxy para a api; log JSON com o token de reserva redigido
  backup/             imagem do backup: pg_dump → age → rclone (R2); restore.sh; loop noturno
```

## Topologia

```
internet → Cloudflare (TLS, WAF) → cloudflared ─edge─ caddy ─app─ api (gunicorn)
                                                              ├─ worker (celery -Q default)
                                                              ├─ beat
                                                              ├─ redis (cache/locks/rate limit)
                                                              ├─ rabbitmq (broker)
                                                              └─ pgbouncer ─db─ postgres ─ backup
```

Três redes: `edge` (só cloudflared e caddy), `app` (caddy, api, worker, beat, redis, rabbitmq,
pgbouncer) e `db` (pgbouncer, postgres, backup). Api e worker não alcançam o postgres, só o
PgBouncer em `transaction` pooling (por isso `DJANGO_CONN_MAX_AGE=0` e sem cursores do lado do
servidor em `prod.py`). Cada serviço tem health check e limite de memória; `restart:
unless-stopped` em tudo. O compose de hml e o de prod são o mesmo arquivo com
`COMPOSE_PROJECT_NAME` diferente (`barber-hml`, `barber-prod`), então volumes, redes e nomes de
container nunca colidem.

Hosts: `TENANT_BASE_DOMAINS=<dominio>` faz `<slug>.<dominio>` virar o tenant e `<dominio>` a
plataforma. **Atenção ao TLS da Cloudflare**: o certificado Universal cobre `<dominio>` e
`*.<dominio>`, um nível só. Se a hml for um subdomínio do domínio de prod
(`<slug>.hml.<dominio>`), esse segundo nível precisa de certificado avançado (pago) na
Cloudflare; a alternativa é um domínio próprio para a hml. O código não se importa: tudo é
variável.

## Primeira subida (hml)

Na VM, com docker/podman + compose e o repositório clonado:

1. **Túnel**: no Zero Trust crie um túnel, anote o token e configure os hostnames públicos
   `<dominio>` e `*.<dominio>` apontando para `http://caddy:80`. O cloudflared roda dentro do
   compose e resolve `caddy` pela rede `edge`.
2. **R2**: crie um bucket privado e um token de API do R2 com leitura/escrita de objetos só
   nesse bucket. Gere o par de chaves do backup com `age-keygen`: a chave pública vai em
   `BACKUP_AGE_RECIPIENT`; a privada **não fica na VM** (gestor de senhas), só é montada na
   hora de restaurar.
3. **GHCR**: as imagens são publicadas pelo workflow `Imagens` a cada push na `main` e a cada
   tag `v*`. Se o pacote for privado, faça `docker login ghcr.io` na VM com um token de
   leitura de pacotes (`read:packages`).
4. `cp infra/hml.env.example infra/hml.env` e preencha tudo (`openssl rand -base64 48` para
   os segredos). `DJANGO_ALLOWED_HOSTS=.<dominio>`,
   `DJANGO_CSRF_TRUSTED_ORIGINS=https://*.<dominio>,https://<dominio>`.
5. `make deploy ENV=hml TAG=sha-<7>` (o sha de um commit na `main`) ou `TAG=v0.2.0`. O script
   faz pull, sobe postgres/pgbouncer/redis/rabbitmq esperando os health checks, roda
   `migrate` num container descartável (pelo PgBouncer, como a aplicação) e só então sobe
   api, worker, beat, caddy, cloudflared e backup com `--wait`. Falhou a migration: a versão
   antiga continua de pé.
6. Primeiro tenant e dono: `make infra-shell ENV=hml` e, no shell do Django,
   `Tenant.objects.create(slug="<slug>", name="<nome>")` seguido de `createsuperuser`
   (`docker compose … exec api python manage.py createsuperuser`) ou do fluxo de owner da
   aplicação. Depois `https://<slug>.<dominio>/` responde a SPA e
   `https://<slug>.<dominio>/api/v1/health` o health.
7. **`NUM_PROXIES`**: o exemplo traz `2` (Cloudflare e cloudflared; o caddy confia nos IPs
   privados e preserva o `X-Forwarded-For` que recebe). Confira na hml: faça uma requisição
   de fora e compare o IP que a api registra com o seu. Se todos os clientes aparecem com o
   mesmo IP ou o IP de rede interna, o número está errado e os limites por IP não valem nada.
8. **Uptime Kuma** (ou qualquer monitor HTTP): `https://<dominio>/api/v1/health` a cada
   minuto, alerta após 2 falhas. É o único endpoint isento de tenant.

Dia a dia: `make infra-ps`, `make infra-logs SVC=api`, `make infra-down` (para tudo, mantém
volumes). Novo deploy é só `make deploy ENV=hml TAG=…` de novo; rollback é o mesmo comando
com a tag anterior (migrations para trás não são automáticas: só avance com migrations
reversíveis ou aditivas).

## Logs

Tudo vai para stdout em JSON, uma linha por evento, e fica no journald/docker da VM
(`make infra-logs`). O token da reserva (`/api/v1/bookings/r/<token>`, também o atalho
`/r/<token>` da SPA) é a chave do cliente para a reserva, então nenhum log pode gravá-lo
inteiro:

- **caddy**: o filtro de log em `caddy/Caddyfile` reescreve `request>uri` para
  `/api/v1/bookings/r/<redigido>` e apaga `Cookie`, `Authorization`, `Referer` e
  `Set-Cookie`.
- **api**: `core.logs.RedigeToken` é filtro em todo handler do Django (`LOGGING` em
  `base.py`) e do gunicorn (`gunicorn.conf.py`, acesso e erro), e `core.logs.FormatadorJson`
  redige o JSON pronto, traceback incluído. `backend/tests/test_operacao.py` prova a
  redação, o formato de uma linha e que o filtro nunca descarta um registro.
- **worker/beat**: o Celery não toma o logger raiz (`CELERY_WORKER_HIJACK_ROOT_LOGGER=False`),
  então os logs de task passam pelo mesmo `LOGGING`.

Ainda assim, antes de colar um log de ambiente real em issue ou PR, confira
[`docs/repo-publico.md`](../docs/repo-publico.md).

## Filas (Celery)

Broker RabbitMQ (`CELERY_BROKER_URL` montada pelo compose), sem result backend. Filas quorum
duráveis `default`, `messaging` e `agent` (declaradas pelo worker a partir de
`CELERY_TASK_QUEUES`), `acks_late`, `reject_on_worker_lost`, `prefetch 1`, limite de
entregas (`CELERY_TASK_DELIVERY_LIMIT`, padrão 5) e, estourado o limite, a mensagem cai na
fila `dead` (declarada por `config/celery.py` quando o worker sobe). Hoje só a `default` tem
worker e uma única task (`core.ping`, prova de vida); `messaging` e `agent` ganham o próprio
serviço na v0.3 copiando o `worker` do compose e trocando `-Q` e `-n`. Para inspecionar:
`docker compose … exec worker celery -A config inspect active` e a UI do RabbitMQ não está
publicada de propósito (`rabbitmqctl list_queues -p barber` dentro do container).

## Backup e restore

O container `backup` dorme até `BACKUP_HOUR_UTC` (padrão 6h UTC, 3h em Brasília), roda
`pg_dump --format=custom`, criptografa com `age` para `BACKUP_AGE_RECIPIENT`, envia para
`r2:<bucket>/<projeto>/<db>-<data>.dump.age` e apaga do bucket o que passou de
`BACKUP_RETENTION_DAYS` (30). Redis e RabbitMQ não entram: são efêmeros por decisão da ADR.

- Agora, fora de hora: `make backup ENV=hml`. Listar: `make backups ENV=hml`.
- Restaurar: `make restore ENV=hml FILE=barber-20261210T060000Z.dump.age KEY=/caminho/da/chave`.
  Para api, worker e beat, baixa o arquivo, decifra com a chave privada montada só nessa
  execução, valida com `pg_restore --list`, restaura com `--clean --if-exists
  --single-transaction` direto no postgres e sobe a aplicação de novo. Restaurar na hml um
  backup da hml a cada release é o teste do backup: um backup que nunca foi restaurado não
  existe.

## O que a CI prova e o que só a hml prova

A CI (`infra` em `ci.yml`) resolve o compose com `hml.env.example`, valida o Caddyfile e
builda as três imagens; o workflow `Imagens` publica. Não há ambiente efêmero com túnel, R2 e
RabbitMQ na CI: **a primeira subida real da hml é a prova** de `NUM_PROXIES`, dos health
checks dentro do podman rootless da VM, do backup/restore contra o R2 e do TLS dos
subdomínios. Registre o resultado na issue da hml.
