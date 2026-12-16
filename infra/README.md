# infra: hml e prod

Como a plataforma roda fora do dev, seguindo a [ADR 0004](../docs/adr/0004-operacao-e-escala.md)
(issue #20): um host apto a containers rootless, nenhuma porta publicada, entrada só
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
                                                              ├─ worker-messaging (celery -Q messaging)
                                                              ├─ worker-agent (celery -Q agent)
                                                              ├─ beat
                                                              ├─ redis (cache/locks/rate limit)
                                                              ├─ rabbitmq (broker)
                                                              └─ pgbouncer ─db─ postgres ─ backup
```

Três redes: `edge` (só cloudflared e caddy), `app` (caddy, api, worker, worker-messaging, worker-agent, beat, redis, rabbitmq,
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

## Ambiente único da issue #45

Até entrar o primeiro cliente real, use apenas o projeto `barber-hml` fora da VM dos agentes. A [issue #45](https://github.com/iamSenna/barber-booking/issues/45) atualiza a escolha de host e a separação temporal dos ambientes da ADR 0004. Antes de receber clientes reais, separe produção e homologação, inclusive bancos, tokens, buckets, domínios e chaves. Não renomeie o projeto Compose sobre dados existentes.

### Preparar sem publicar

1. Selecione Linux amd64 para as imagens atuais da CI. Instale Docker com Compose que suporte `--wait-timeout` e `start_interval`, Python 3.10+, Make, Bash e `flock`. Se usar Podman, valide a compatibilidade da CLI `docker`, das sondas e do Compose. O usuário rootless precisa de intervalos em `/etc/subuid` e `/etc/subgid` e do serviço ativo após reinício. Um único UID mapeado já impediu a subida na VM anterior. O host deve comportar os limites de memória dos serviços, o sistema e a folga para pulls e backups.
2. Planeje túnel com host base e curinga de primeiro nível apontando para `http://caddy:80`, preservando o Host. Confirme TLS e redirecionamento para HTTPS na borda. Restrinja o acesso ao ensaio, mantenha o canal desligado e reserve um bucket R2 privado com acesso de objetos limitado a esse bucket. A geração de credenciais e a criação de recursos reais pertencem à operação autorizada.
3. No computador do operador, gere uma identidade com `age-keygen` em local privado fora do repositório e guarde-a no cofre. Só o destinatário público `age1…` vai para o host. Nunca coloque a chave privada no checkout, na VM ou no arquivo de ambiente.
4. Na raiz do checkout escolhido, com `DOMAIN` definido como o domínio base, execute `make infra-init ENV=hml DOMAIN="$DOMAIN"`. O comando cria `infra/hml.env` com permissão 0600 e segredos independentes para Django, Postgres e RabbitMQ. Um arquivo existente é preservado. Se partir do exemplo manualmente, gere os três segredos e aplique `chmod 600 infra/hml.env`. Guarde uma cópia privada segura para recuperação.
5. Preencha em privado `TUNNEL_TOKEN`, `R2_BUCKET`, `R2_ENDPOINT`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` e `BACKUP_AGE_RECIPIENT`. Fixe `TAG=sha-` seguido dos sete dígitos hexadecimais da revisão aprovada que inclua `seed_ryu`. A tag histórica da issue é anterior a esse comando. As imagens são publicadas no GHCR pelo workflow Imagens. Confira o resultado da CI e o SHA completo antes de escolher a versão.
6. Rode `make infra-check ENV=hml` e `make infra-host ENV=hml`. A primeira verificação usa `docker compose config` em memória, sem mostrar segredos, e recusa sobreposições vindas do shell, exceto a tag. A segunda consulta o motor e confere a arquitetura. Ambas dispensam pull e criação de containers. O arquivo deve conter o domínio base, `DJANGO_ALLOWED_HOSTS=.<dominio>,localhost` e as origens HTTPS do domínio e curinga. Não publique a saída bruta de `compose config`.
7. Se as imagens já estiverem no host, `make infra-images ENV=hml` compara as três revisões e executa sondas descartáveis sem rede, sem pull e sem volumes de dados. Confere o usuário da API, o comando de cadastro e a chave pública com a imagem de backup. Esses testes não autenticam o túnel ou o R2.

### Primeira execução após aprovação de deploy

1. Com `TAG` igual à revisão validada, execute `make deploy ENV=hml TAG="$TAG" FIRST_INSTALL=1`. A opção de primeira instalação recusa canal ativo e exige a imagem com `seed_ryu`. O script valida o ambiente, faz pull, testa as imagens e roda `check --deploy` antes de iniciar dependências e migrar via PgBouncer. Só depois da migração troca a aplicação. `--wait` tem prazo finito. Em caso de falha, confira `make infra-ps` e os logs antes de repetir. Os passos já concluídos não são revertidos automaticamente.
2. Execute `make infra-seed ENV=hml` em terminal privado e informe o telefone do dono em E.164 e a senha nos campos ocultos. Use telefone diferente do participante. O comando `seed_ryu` cria em transação a Barbearia do Ryu, Guile como dono e profissional, Corte de 30 min a R$ 40 e agenda de segunda a sábado das 9h às 18h, no fuso de São Paulo. São dados de demonstração. Repetir com as mesmas credenciais preserva o cadastro. Outras barbearias ou credenciais divergentes interrompem a operação. `createsuperuser` serve para a administração da plataforma.
3. Fora do host, execute `python3 infra/smoke.py "$DOMAIN"`. São consultas de leitura por HTTPS ao domínio base, a `ryu` e a um subdomínio ausente. Confira os certificados, saúde do banco e cache, separação por host, catálogo, dias de atendimento, verificação de cliente e rotas da SPA. No computador e em um celular real, abra a agenda pública, escolha Corte, confira horários, entre no painel como dono, confira Catálogo e saia. Confira que o cookie é seguro e exclusivo do host. A primeira reserva pelo site exige código e deve aguardar a [ativação separada do piloto](../docs/piloto.md).
4. Valide `NUM_PROXIES` com tráfego controlado de duas redes diferentes. Confira o endereço efetivo usado pelo limitador, pois o IP da conexão registrado pelo Gunicorn pode ser o do proxy. Monitore `/api/v1/health` a cada minuto com alerta após duas falhas. Verifique consumidores, beat, reconexão do túnel e retorno dos serviços após um reinício controlado.
5. Execute `make backup ENV=hml` e `make backups ENV=hml`. Confirme tamanho e data no R2. Baixe o arquivo cifrado pelo acesso privado do operador ao bucket. No computador do operador, usando um motor Docker local, execute `make verify-backup FILE="$ARQUIVO" KEY="$IDENTIDADE"`. A chave fica com o age local. O dump segue por pipe para um PostgreSQL 16 temporário, sem rede, sem volumes da aplicação e com dados em memória. O teste exige migrações, tenant, dono, profissional, serviço e disponibilidade. Reserve memória suficiente. Para esta prova, use apenas o arquivo recém-produzido em fonte confiável.
6. Registre a revisão, horário, resultado das verificações e responsável em evidência privada. Interrompa se houver erro de isolamento, autenticação, backup ou restauração. Mantenha o transporte desligado até a aprovação específica do teste com WhatsApp. A janela do piloto e a conferência dos recibos estão no [roteiro de aceitação](../docs/piloto.md).

Dia a dia: `make infra-ps`, `make infra-logs SVC=api`, `make infra-down` (para tudo, mantém
volumes). Novo deploy é só `make deploy ENV=hml TAG=…` de novo; rollback é o mesmo comando
com a tag anterior (migrations para trás não são automáticas: só avance com migrations
reversíveis ou aditivas). O `deploy.sh` segura uma trava por ambiente
(`infra/.deploy-<env>.lock`): um segundo deploy ao mesmo tempo falha na hora em vez de
entrelaçar com o primeiro.

### Trocar senhas depois da primeira subida

`POSTGRES_PASSWORD` e `RABBITMQ_PASSWORD` só são lidas pelo postgres e pelo RabbitMQ na
criação do volume; mudar o `.env` depois troca o que os clientes (PgBouncer, backup, api,
worker) enviam, mas não o que o servidor guarda, e tudo para de autenticar. A ordem é
servidor primeiro, clientes depois:

1. Postgres: `docker compose … exec postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c
   "ALTER USER <usuario> PASSWORD '<nova>'"`. Depois edite `POSTGRES_PASSWORD` no `.env` e
   `docker compose … up -d pgbouncer backup api worker worker-messaging worker-agent beat` (recria quem usa a senha).
2. RabbitMQ: `docker compose … exec rabbitmq rabbitmqctl change_password <usuario> '<nova>'`,
   edite `RABBITMQ_PASSWORD` e `docker compose … up -d api worker worker-messaging worker-agent beat`.

Entre o passo do servidor e o `up -d`, a aplicação fica sem banco ou sem broker por alguns
segundos: faça fora do horário de atendimento.

## Logs

Tudo vai para stdout em JSON, uma linha por evento, e fica no journald/docker da VM
(`make infra-logs`). O token da reserva (`/api/v1/bookings/r/<token>`, também o atalho
`/r/<token>` da SPA) é a chave do cliente para a reserva, então nenhum log pode gravá-lo
inteiro:

- **caddy**: o log de acesso é ligado dentro do site `:80` em `caddy/Caddyfile` (o bloco
  global só cuida dos logs do próprio Caddy) e seu filtro reescreve `request>uri` para
  `/api/v1/bookings/r/<redigido>` e apaga `Cookie`, `Authorization`, `Referer` e
  `Set-Cookie`.
- **api**: `core.logs.RedigeToken` é filtro em todo handler do Django (`LOGGING` em
  `base.py`) e do gunicorn (`gunicorn.conf.py`, acesso e erro): redige a mensagem, o
  traceback e o stack do registro, então também o formatador de texto do dev sai limpo.
  `core.logs.FormatadorJson` redige cada campo antes de serializar.
  `backend/tests/test_operacao.py` prova a redação nos dois formatadores, o JSON de uma linha
  e que o filtro nunca descarta um registro.
- **worker/beat**: o Celery não toma o logger raiz (`CELERY_WORKER_HIJACK_ROOT_LOGGER=False`),
  então os logs de task passam pelo mesmo `LOGGING`.

Ainda assim, antes de colar um log de ambiente real em issue ou PR, confira
[`docs/repo-publico.md`](../docs/repo-publico.md).

## Validação antes do piloto

Consulte o [roteiro controlado](../docs/piloto.md) para a janela de teste, a conferência das filas e a conciliação dos recibos. As variáveis do piloto estão vazias no exemplo de ambiente.

## Filas (Celery)

Broker RabbitMQ (`CELERY_BROKER_URL` montada em `base.py` a partir de `RABBITMQ_*`, com as
credenciais percent-encoded), sem result backend. Filas quorum
duráveis `default`, `messaging` e `agent` (declaradas pelo worker a partir de
`CELERY_TASK_QUEUES`), `acks_late`, `reject_on_worker_lost`, `prefetch 1`, limite de
entregas (`CELERY_TASK_DELIVERY_LIMIT`, padrão 5) e, estourado o limite, a mensagem cai na
fila `dead` (declarada por `config/celery.py` quando o worker sobe). A fila `default` recebe `core.ping`.
O serviço `worker-agent` consome `agent` e verifica [conversas pendentes](../docs/agente.md) a cada dez segundos por solicitação do beat.
O serviço `worker-messaging` consome `messaging` e o beat varre as pendências
a cada 15 segundos. Veja [a configuração do canal](../docs/mensagens.md). Para inspecionar:
`docker compose … exec worker celery -A config inspect active` e a UI do RabbitMQ não está
publicada de propósito (`rabbitmqctl list_queues -p barber` dentro do container).

## Saúde do banco

A sonda interna da API usa `localhost`, inclusive em ambientes já existentes.
Mantenha esse nome em `DJANGO_ALLOWED_HOSTS`. A API limita a abertura da conexão a 3 s.
O PgBouncer já pode ter aceitado a conexão quando o PostgreSQL fica indisponível.
Por isso, [`query_wait_timeout`](https://www.pgbouncer.org/config.html#query_wait_timeout)
limita a espera por uma conexão livre a 3 s em todo o pool. O prazo de execução da
consulta permanece inalterado. Se ajustar `PGBOUNCER_QUERY_WAIT_TIMEOUT`, revise o
prazo de 5 s do healthcheck. Depois da volta do banco, uma primeira tentativa pode
ainda receber 503 enquanto o pool reconecta. Verifique a próxima sonda.

## Backup e restore

O container `backup` dorme até `BACKUP_HOUR_UTC` (padrão 6h UTC, 3h em Brasília), roda
`pg_dump --format=custom`, criptografa com `age` para `BACKUP_AGE_RECIPIENT`, envia para
`r2:<bucket>/<projeto>/<db>-<data>.dump.age` e remove nesse prefixo os dumps do banco que passaram de
`BACKUP_RETENTION_DAYS` (30). Redis e RabbitMQ não entram: são efêmeros por decisão da ADR.

- Agora, fora de hora: `make backup ENV=hml`. Listar: `make backups ENV=hml`.
- Restaurar: `make restore ENV=hml FILE=barber-20261210T060000Z.dump.age KEY=/caminho/da/chave`.
  Para api, worker, worker-messaging, worker-agent e beat, baixa o arquivo, decifra com a chave privada (entra pelo stdin do
  container, nunca fica na VM), valida com `pg_restore --list`, restaura com `--clean
  --if-exists --single-transaction` direto no postgres e sobe API, worker padrão e beat, mesmo se o
  restore falhar. Os serviços `worker-messaging` e `worker-agent` permanecem parados até a [conciliação](../docs/mensagens.md).
  Reserve esse comando para recuperação autorizada. Para ensaiar a restauração use o banco descartável de `make verify-backup`.
- O que o `age` garante é que o arquivo foi cifrado para a nossa chave, não quem o cifrou:
  alguém com o token de escrita do R2 pode trocar um backup, e `pg_restore` executa o que
  estiver no dump. Por isso o token só vale para o bucket do backup, o restore é manual e o
  operador confere `make backups` (data e tamanho) antes de escolher o arquivo. Assinar os
  backups fica para quando houver prod.

## Cobertura da CI e do ambiente

A CI valida as configurações e os scripts, constrói as três imagens e usa um projeto
Compose descartável no runner para testar migrações, API, proxy, trabalhadores, beat,
cadastro, prova HTTP e restauração com chaves efêmeras e armazenamento local.
O ensaio não inicia o túnel nem acessa R2. A prova externa exige o host escolhido,
DNS, TLS, credenciais válidas, um celular real e o aceite do operador.
