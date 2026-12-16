# Canal de mensagens da barbearia

Por padrão o painel oferece o link manual. Com um canal ativo, **Reenviar link** mostra também **Enviar pela barbearia**. Essa ação exige sessão da equipe. O dono vê todas as reservas do tenant e cada profissional vê as da própria agenda. O cliente também pode solicitar o link na própria área após verificar o telefone.

O canal acompanha mensagens e recebe texto assinado. Somente barbearias habilitadas no [agente conversacional](agente.md) processam os novos pedidos automaticamente. Use apenas dados sintéticos até validar consentimento, retenção, descarte e o provedor escolhido.

## Área do cliente

Em produção e homologação, o site exige verificação antes da primeira reserva. Enquanto a sessão estiver válida o cliente pode reservar novamente para o mesmo número. A equipe mantém o fluxo do painel. A demonstração de desenvolvimento sem canal e sem chave aceita o fluxo manual anterior. O campo `customer_verification` de `GET /api/v1/tenant` indica o fluxo da tela. A API valida a exigência independentemente do navegador.

`/meus-horarios` permite entrar com o número e o código, ver próximos horários e histórico, remarcar, cancelar, pedir um link e escolher se quer lembretes. O link assinado antigo continua restrito à cadeia de uma reserva. Ele não dá acesso à área do cliente.

| Rota na API `/api/v1` | Uso |
|---|---|
| `POST /auth/code` | Com CSRF, `phone` em E.164 e `purpose` igual a `first_booking` ou `customer_login`. Retorna 202 com o UUID `challenge`. A resposta não confirma que o número existe. |
| `POST /auth/code/verify` | Mesmos campos, `challenge` e `code` com seis dígitos. Em `first_booking`, `name` preenche o nome de uma conta nova ou de uma conta existente sem nome. Um nome já cadastrado é preservado. A sessão abre após validação. O site pede uma confirmação separada para gravar a reserva. |
| `GET /bookings/me` | `group=upcoming` ou `group=history`, dez reservas por página. Mostra o último horário de cada cadeia. Os nomes do serviço e do profissional são preservados na criação. Reservas antigas usam os nomes disponíveis na migração. Um horário passado com status confirmado não comprova atendimento. |
| `POST /bookings/me/{id}/cancel` e `POST /bookings/me/{id}/reschedule` | Confirmação, CSRF e `Idempotency-Key` UUID por intenção. Só a remarcação recebe `start` com fuso. Aplicam-se o prazo do cliente e a disponibilidade da agenda. |
| `POST /bookings/me/{id}/send-link` | Mesmas proteções, sem corpo. O servidor escolhe o destino cadastrado. Até três solicitações em 15 minutos por cliente. |
| `GET /me/reminders` e `POST /me/reminders` | A leitura informa `available` e `enabled`. A escrita recebe `enabled` booleano. Cada mudança registra a escolha, finalidade, versão, origem, número protegido e horário. |

### Operação e privacidade

- Configure `CUSTOMER_CODE_KEY` como uma chave Fernet independente da chave Django, igual na API e no consumidor de mensagens. Gere uma vez por ambiente, preserve-a nos reinícios e guarde-a fora do Git. A troca exige encerrar ou deixar expirar os desafios pendentes. Canal ou chave indisponível resulta em 503 na solicitação. Em produção a falta de configuração impede novos agendamentos públicos.
- O código expira em cinco minutos. Um reenvio autorizado substitui o anterior. São cinco erros por desafio e pelo menos 60 segundos entre emissões. Em 15 minutos, por barbearia, são permitidos três pedidos por número, 15 por IP e 120 no total. O PostgreSQL guarda os limites mesmo sem Redis. Configure `NUM_PROXIES` conforme os proxies confiáveis.
- O banco guarda o verificador protegido e um envelope cifrado para recuperação, com telefone e código. O envelope é limpo após o resultado do envio, substituição, encerramento ou expiração. O verificador é apagado ao consumir ou encerrar. A manutenção roda a cada minuto e remove também o identificador de IP após a janela de limitação. Sem consumidor, o descarte físico da linha ou dos campos pode atrasar. A validação de prazo independe do consumidor. O histórico de operações e os backups precisam de política própria de retenção.
- A sessão dura 12 horas. Uma nova sessão exige outro código. Desativar uma conta ou mudar o número, papel ou barbearia invalida sessões e códigos anteriores dessa conta, inclusive após reativação. O PostgreSQL incrementa a revisão da conta nessas alterações. A primeira verificação para reserva cria uma conta de cliente sem senha, mesmo que a pessoa saia antes da confirmação. Um pedido de acesso a conta inexistente pela área do cliente não abre cadastro.
- `REMINDERS_ENABLED=1` ativa a rotina no ambiente. A autorização individual começa desligada. O pedido de código e o reenvio de um link autorizam somente aquelas mensagens. O lembrete é único por reserva e janela de duas horas. O envio previsto e a tentativa efetiva devem cair entre 08h inclusive e 20h exclusive no fuso da barbearia. A recuperação admite até dez minutos de atraso dentro da faixa. Fora dela, a mensagem é descartada. O consumidor confere novamente a reserva, a preferência, o número e o vínculo antes de transmitir. Uma mensagem já submetida ao provedor não pode ser recolhida.
- Os envios `login_code` e `reminder` usam o mesmo contrato de transporte, com corpo transitório. A aplicação mantém a pendência recuperável e o transporte registra a tentativa antes de chamar o provedor. A validade máxima no transporte é de 300 e 600 segundos, respectivamente. Um resultado incerto não dispara outra tentativa no provedor.

## Demonstração local sem provedor

No diretório `backend`, com as dependências de desenvolvimento, PostgreSQL e Redis configurados, execute `pytest -q tests/test_messaging.py tests/test_portal.py`. A suíte cria duas barbearias, inicia o simulador em loopback e verifica o envio e a entrada assinada. Não requer RabbitMQ ou credenciais de terceiros.

Para testar pelo painel, use processos locais no mesmo host, uma barbearia de demonstração `ryu` com reserva futura e um RabbitMQ isolado configurado em `CELERY_BROKER_URL`. O Compose básico de desenvolvimento não traz o broker. Gere a configuração uma única vez e passe o mesmo ambiente aos processos locais. Nunca cole segredos em logs ou no repositório.

```sh
export DJANGO_SETTINGS_MODULE=config.settings.dev
export CUSTOMER_CODE_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export REMINDERS_ENABLED=1
export MESSAGING_URL=http://127.0.0.1:8790
export MESSAGING_CHANNELS_SECRET="$(python -c '
import json, secrets, uuid
print(json.dumps([dict(tenant="ryu", project="demo", connection_id=str(uuid.uuid4()),
    generation=1, token=secrets.token_urlsafe(), webhook_secret=secrets.token_urlsafe())]))')"
python manage.py migrate
python manage.py sync_channels --actor demo
```

Execute cada processo em separado com as mesmas variáveis e a aplicação web de desenvolvimento.

```sh
python manage.py runserver 127.0.0.1:8000
python manage.py simulate_channel --state delivered --show-code
celery -A config worker -Q messaging -n messaging@%h
celery -A config beat -s /tmp/booking-demo-beat
```

Na página de agendamento, escolha um horário e peça o código para um telefone fictício. O simulador com `--show-code` exibe o código sintético somente em terminal interativo de desenvolvimento. Use um terminal privado sem captura. Sem essa opção, nenhum código é exibido. Verifique o número, confirme a reserva e abra **Meus horários**.

No painel, abra a reserva, solicite o envio e clique em **Atualizar envio**. O simulador aceita `delivered`, `accepted`, `failed` ou `unknown`. Ele guarda resultados em memória, não envia WhatsApp e perde os IDs ao reiniciar. Para inserir um texto de teste assinado, rode `python manage.py simulate_channel --incoming ryu`. O recibo HTTP confirma a persistência. O comando só funciona com `DEBUG` em loopback. O texto do link usa HTTPS e o primeiro item de `TENANT_BASE_DOMAINS`, sem depender do Host recebido. O endereço de demonstração não é um link para o servidor Vite.

## Vínculos e recuperação

- `MESSAGING_CHANNELS_SECRET` é a lista **completa** de vínculos. Em ambiente externo, use uma origem HTTPS em `MESSAGING_URL` e duas chaves aleatórias distintas por conexão. A API e o consumidor de mensagens precisam da mesma configuração. O banco armazena somente resumos das chaves.
- Aplique `sync_channels --actor <responsável>` antes de retomar o consumo. Remover uma entrada revoga o vínculo e suspende os envios pendentes dele. A lista vazia exige `--allow-empty`. Para trocar as chaves, aumente a geração, gere ambas novamente e sincronize os dois lados. Coordene a pausa nos dois serviços e aguarde requisições em curso. Revogar não recolhe mensagens já aceitas.
- O banco impede duas conexões vigentes para a mesma barbearia e dois vínculos vigentes para a mesma conexão. O histórico permanece auditável. A API recusa configuração que diverge da versão persistida.
- O PostgreSQL guarda cada pedido. Após o commit, só o ID do tenant e o ID do pedido vão ao Celery. A cada 15 segundos, o beat pede nova verificação de até 100 pendências. O prazo de posse é 60 segundos. São até 12 consultas ou tentativas, com intervalo progressivo de até 300 segundos. Para investigar atrasos, examine `due`, `attempts`, `state` e a fila `dead`, sem imprimir conteúdo do cliente.
- Se a resposta do transporte se perder, consulte primeiro a chave original. Um envio incerto bloqueia nova solicitação pelo painel até reconciliação. `accepted` indica aceite do provedor. Somente `delivered` confirma entrega. O recebimento de um status atrasado não desfaz uma entrega.
- Durante restauração, pare também o transporte externo. O alvo `make restore` deixa `worker-messaging` e `worker-agent` parados. Confira o vínculo, os IDs do transporte, as operações posteriores ao backup e a idade das pendências antes de retomar. Não reenvie às cegas nem reative automaticamente uma configuração antiga.

## Contrato HTTP v1

| Chamada | Resposta e escopo |
|---|---|
| `GET /api/v1/bookings/{id}/send-link` | Sessão da equipe, `enabled` e último `state` da reserva. |
| `POST /api/v1/bookings/{id}/send-link` | Sessão, CSRF e `Idempotency-Key` UUID. Sem corpo. Retorna 202 com estado. A API monta o conteúdo, o destino e o prazo de envio de até dez minutos, limitado pelo fim da reserva. O prazo do próprio link segue as regras da agenda. |
| `POST /v1/messages` | Transporte autenticado com `Authorization: Bearer <token>`. JSON com `project`, `connection_id` UUID, `generation` inteira positiva, `key` UUID, `recipient` E.164, `purpose` `booking_link`, `login_code`, `reminder` ou `agent_reply`, `text` e `expires_at` em segundos Unix. Responde 202 com `message_id` UUID, `key` e `state`. Repetição equivalente preserva o ID, divergência retorna 409 e excesso de quota retorna 429. |
| `GET /v1/messages/{message_id}` ou `GET /v1/messages/by-key/{key}` | Mesma autenticação, escopo de conexão e geração. Retorna 200 com os três campos ou 404. |
| `POST /api/v1/messaging/events` | JSON UTF-8 de até 65.536 bytes. Depois da gravação, retorna 200 com `event_id`. Recusa assinatura ou vínculo inválido com 403, colisão com 409 e indisponibilidade do banco no receptor com 503. |

Para cada tentativa de webhook, use `X-Timestamp` com segundos Unix atuais e `X-Signature` com o hexadecimal minúsculo do HMAC-SHA256 sobre `timestamp ASCII + "." + corpo bruto`, usando `webhook_secret`. Tolerância de cinco minutos. Reenvie o evento original com assinatura e relógio renovados. O host pode ser da plataforma ou da própria barbearia.

Todo evento inclui `version` igual a 1, `project`, `connection_id`, `generation`, `event_id` UUID, `timestamp` original em segundos Unix e `kind`. Para `message`, inclua `external_id`, `sender` E.164 e `text` de até 4096 caracteres. Para `status`, inclua `key`, `message_id` e `state` entre `accepted`, `delivered`, `unknown`, `expired` e `failed`. O transporte pode retornar também `queued` e `sending` na consulta. `pending` e `revoked` são estados locais. Nunca inclua slug, credenciais do provedor ou dados de sessão no evento.
