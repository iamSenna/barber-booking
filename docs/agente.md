# Agente de agendamento pelo WhatsApp

A automação começa desligada. Cada barbearia habilitada usa uma conexão exclusiva do [canal de mensagens](mensagens.md). A equipe continua usando a agenda do painel. A verificação por código no site permanece separada do atendimento pelo chat.

## Conversa

| Mensagem de exemplo | Ação do servidor |
|---|---|
| “Quais serviços vocês oferecem?” | Lista até 15 serviços ativos com preço e duração. |
| “Tem vaga amanhã para corte?” | Pergunta o que faltar, resolve a data no fuso da loja e mostra até 12 vagas por vez. |
| “Marcar corte com Guile segunda às 9h” | Propõe uma reserva com nome do serviço, profissional, preço, data e hora local. |
| “Meus horários” | Mostra até dez reservas ativas futuras do remetente. |
| “Remarcar #42 para 10/02 às 10h” | Compara a reserva de origem com o destino. |
| “Cancelar #42” | Pede confirmação da reserva selecionada. |
| “Quero falar com o barbeiro” | Pausa a automação e sinaliza o pedido na aba **Conversas**. |

Use a referência como aparece na mensagem, inclusive os separadores em números longos (por exemplo, #100_001). É possível indicar diretamente uma reserva sua mesmo fora das dez primeiras. Sequências de seis dígitos sem separadores são protegidas pelo filtro de códigos.

Para alterar a agenda, o cliente responde com `SIM` seguido da referência exibida, por exemplo `SIM A12BC3`. A proposta vale cinco minutos. `NÃO` descarta o pedido. A referência identifica a proposta e não serve para login. Um “sim” isolado não grava uma alteração. Ao mudar os dados, confira o novo resumo. O preço é o do catálogo atual. O aceite de uma proposta pelo transporte é necessário para executar a confirmação.

A aplicação obtém a barbearia da conexão autenticada e a identidade do remetente do evento assinado. Exige número pessoal válido, recusa contas inativas e de equipe e consulta reservas somente do titular. A primeira reserva por esse canal pode criar uma conta de cliente sem senha e sem nome. O cliente não altera o número pelo texto. Para trocar de titularidade, procure a equipe.

**Atendimento humano.** Donos e profissionais acessam `/painel?tab=conversas`. Use **Atualizar** para consultar as mensagens mais recentes, o estado do envio e os pedidos de atendimento. **Assumir conversa** interrompe a automação. A equipe responde pelo WhatsApp conectado da barbearia. **Devolver ao agente** descarta propostas anteriores e só permite processar novas mensagens. Mensagens atrasadas com horário de entrada no canal anterior ou igual ao segundo da devolução ficam no histórico manual. Não há retomada por tempo. Uma mensagem já submetida ao provedor não pode ser recolhida. A API da equipe usa `GET /api/v1/conversations` e `POST /api/v1/conversations/{id}/control` com sessão, CSRF, `action` (`take` ou `resume`) e `revision`. Uma versão desatualizada recebe 409.

## Demonstração local

Prepare a [demonstração do canal](mensagens.md#demonstração-local-sem-provedor), com dados sintéticos. Antes de iniciar os processos, defina `AGENT_TENANTS=ryu` e `AGENT_MODEL=local-pt`. Inicie também o consumidor de conversas em outro terminal com o mesmo ambiente.

```sh
celery -A config worker -Q agent -n agent@%h
```

Em `backend`, envie eventos ao simulador local. Confira as respostas em **Conversas**. Ajuste o serviço e a data ao catálogo de demonstração. Para confirmar, use a referência que apareceu na resposta.

```sh
python manage.py simulate_channel --incoming ryu --text 'serviços'
python manage.py simulate_channel --incoming ryu --text 'marcar corte amanhã 10h'
python manage.py simulate_channel --incoming ryu --text 'não'
python manage.py simulate_channel --incoming ryu --text 'falar com o barbeiro'
```

A suíte `pytest tests/test_agent.py` usa PostgreSQL, Redis e relógio fixo. Substitui o HTTP do modelo e do transporte, preservando as ferramentas reais e o webhook assinado. Não requer chave, modelo externo nem RabbitMQ. O consumidor adicional exige RabbitMQ na demonstração.

## Configuração e custos

- `AGENT_TENANTS` contém os slugs separados por vírgula. A API e os consumidores `agent` e `messaging` precisam da mesma lista e da mesma configuração do canal. Uma lista vazia impede novas conversas automáticas. Eventos anteriores à ativação não são importados.
- `AGENT_MODEL=local-pt` seleciona o interpretador local por regras para português. Aceita hoje, amanhã, dia da semana, DD/MM, DD/MM/AAAA e horas no formato 9h ou 09:00. Ele tem vocabulário limitado. O catálogo e o contexto do pedido ficam no servidor. O rascunho vale 15 minutos.
- Para usar um classificador compatível com Chat Completions, defina no `worker-agent` o nome do modelo em `AGENT_MODEL`, a URL HTTPS completa em `AGENT_ENDPOINT` e a chave em `AGENT_API_KEY`. O contrato exige `max_tokens`, resposta `json_object`, `finish_reason=stop` e contadores `prompt_tokens` e `completion_tokens`. A única saída aceita do modelo é um objeto com `action`, `day` e `hour`. Ele não decide identidade, referência da reserva, texto da resposta ou confirmação.
- `AGENT_CHAT_TURNS` e `AGENT_SHOP_TURNS` começam em 30 e 1000 turnos processados por janela móvel de 24 horas. O limite do número inclui trocas de conexão na mesma loja. Também se aplica ao modo local e aos turnos de controle. Atender manualmente não consome esses limites.
- `AGENT_INPUT_RATE` e `AGENT_OUTPUT_RATE` são inteiros em milionésimos da moeda do contrato por token. Arredonde para cima. `AGENT_CHAT_BUDGET` e `AGENT_SHOP_BUDGET` usam a mesma unidade por janela de 24 horas. Os quatro valores começam em zero, impedindo chamadas pagas. Os tetos são aplicados separadamente a cada loja e número, com valores comuns ao ambiente.
- A reserva por chamada é `4096 × AGENT_INPUT_RATE + 128 × AGENT_OUTPUT_RATE`. O texto admitido tem até 800 caracteres e até 2400 bytes no conector. O servidor solicita no máximo 128 tokens de saída. Só reduz a reserva após receber uso válido. Verifique se os limites, a tokenização, as tarifas e eventuais encargos do provedor cabem nesse cálculo antes de habilitá-lo. Configure também o teto na conta do provedor. Os contadores locais não medem a fatura externa.
- O conector recebe a instrução de classificação, a data local e a mensagem atual. Não recebe o histórico, perfil, telefone de roteamento nem segredos da agenda. O filtro retira mensagens com padrões conhecidos de códigos, números longos e links. Texto livre ainda pode conter dados pessoais. Valide privacidade, retenção e autorização para tratamento externo antes de ativar o conector.

## Recuperação e auditoria

O webhook cria o evento e o turno na mesma transação. O broker recebe IDs. `agent.sweep` verifica pendências a cada dez segundos. A execução respeita a ordem de entrada da conversa e aguarda o resultado do envio anterior. A reserva de orçamento é serializada pelo canal ativo no PostgreSQL. A chamada ao modelo acontece sem transação aberta. Ao retornar, o servidor confere canal, revisão, cliente, proposta, disponibilidade e regras da agenda.

A gravação, o resultado rastreável no turno e a pendência de resposta são atômicos. O turno registra ferramenta, ator quando identificado, reserva, modelo, uso, custo reservado ou apurado e duração. Em cancelamentos, a origem da reserva original é preservada e o turno registra a ação de WhatsApp. O envio `agent_reply` usa a mesma chave em toda a recuperação. O contrato aceita até dez minutos, a aplicação usa cinco.

Limite esgotado, modelo indisponível, inferência abandonada por 45 segundos, entrada com mais de dez minutos ou entrega incerta suspendem a automação para revisão. Antes de devolver uma conversa, confira a agenda e os recibos. Uma entrega incerta não autoriza repetir a operação. Na restauração, deixe os dois consumidores parados até conciliar os eventos com o transporte e invalidar pendências antigas.

Os registros de entrada e as respostas da agenda podem conter informações dos clientes. Defina os prazos de descarte de eventos, turnos, filas, cópias de segurança e dados do provedor antes de usar dados reais.
