# Piloto controlado de agendamento

O ensaio principal acompanha uma única reserva desde a consulta pelo WhatsApp até o cancelamento pelo cliente no site. Use um ambiente isolado, um vínculo novo, uma barbearia de teste, um profissional com acesso ao painel, um serviço ativo e um número pessoal autorizado. Reserve duas vagas livres no mesmo dia para a prova, sem ocupá-las previamente. Escolha horários que deixem pelo menos 30 minutos de folga antes do limite de cancelamento. Não habilite o piloto em uma base compartilhada com clientes.

## Preparação

1. Confirme quem opera o canal, quem testa no aparelho e quem confere o painel. Documente em local privado a autorização, o início, o fim, o descarte dos dados e como suspender o canal. Use um aparelho diferente do conectado à barbearia. Credenciais, contatos, relatórios e capturas reais ficam fora do [repositório público](repo-publico.md).
2. Verifique o ambiente aprovado, a revisão do código nos dois serviços, o domínio do tenant, HTTPS, cookies, encaminhamento dos webhooks e o último teste de restauração. Confira `GET /api/v1/health` pelo domínio do cliente. Exija status 200 e `ok` para banco e cache. Isso não prova que os consumidores estejam funcionando.
3. Configure o [canal dedicado](mensagens.md) e sincronize o vínculo novo conforme o procedimento de implantação do ambiente. O comando de sincronização recebe a lista inteira e revoga conexões omitidas. Use credenciais exclusivas e a mesma `CUSTOMER_CODE_KEY` na API e no consumidor de mensagens. Não misture credenciais de ensaio e de uso real.
4. Use o [agente](agente.md) com `AGENT_TENANTS` contendo só o slug de teste. Para reduzir as variáveis do primeiro ensaio, use `AGENT_MODEL=local-pt` sem chave externa, orçamento financeiro zero e `REMINDERS_ENABLED=0`. Confira os limites de turnos e permita seis mensagens dentro da janela do transporte. Lembretes, link e atendimento humano têm provas separadas.
5. Na API, nos consumidores `agent` e `messaging` e no transporte, configure privadamente `PILOT_PHONE` em E.164, `PILOT_START` e `PILOT_END` em segundos Unix com dez dígitos. Os relógios devem estar sincronizados. A janela inclui o início, exclui o fim e tem duração máxima de 24 horas. Uma hora costuma bastar para a sequência principal. Na aplicação, as três variáveis vazias mantêm o comportamento comum fora do piloto. Uma configuração parcial bloqueia a operação do canal.
6. Confira os processos de API, beat e ambos os consumidores, as filas e a ausência de trabalho antigo. Para o transporte real, exija bloqueio de destinos fora da lista, banco dedicado, recibos verificáveis e ativação separada pelo operador. Mantenha o envio suspenso até a autorização.

## Verificação prévia

Dentro da janela, em `backend` no ambiente da API, o comando de leitura abaixo verifica a configuração da aplicação e produz um JSON assinado. Grave somente em pasta privada já criada, fora do checkout.

```sh
umask 077
python manage.py pilot_check preflight > "$PRIVATE_DIR/preflight.json"
```

O comando verifica configuração, credenciais sincronizadas, isolamento da conexão, telefone, existência de equipe ativa, disponibilidade nos próximos 15 dias, migrações, cache e filas. As consultas passivas exigem consumidores em `agent` e `messaging` e nenhuma mensagem pronta nessas filas ou em `dead`. Essa leitura não testa a execução do beat, não detecta todas as tarefas em andamento e não consulta o aparelho. Confira esses pontos à parte. Valide o JSON também no transporte antes de habilitar qualquer envio.

Use `--rehearsal` somente com simulador HTTP em `127.0.0.1`. O modo normal exige configuração de produção e transporte HTTPS. Nenhum dos comandos `pilot_check` faz envio, sincroniza vínculos ou autoriza o uso real.

## Roteiro no telefone e no painel

O roteiro abaixo é estrito para permitir conferir os recibos. Substitua os exemplos pelo serviço, profissional, data e vagas do ensaio. Aguarde a chegada de cada resposta. Cada interação gera uma mensagem do canal.

| Etapa | Ação e resultado esperado |
|---|---|
| 1. Vagas | Envie “Horários de corte com Guile em DD/MM/AAAA”. Confira duas vagas no fuso da barbearia. |
| 2. Proposta | Envie a primeira hora, como “09:00”. Confira serviço, profissional, preço, data e hora. A agenda deve continuar livre. |
| 3. Reserva | Responda `SIM` com a referência recebida. Confira a resposta no telefone. No painel, selecione o dia, abra a ficha e confira origem WhatsApp, profissional e hora. Deve existir uma única reserva ativa. |
| 4. Nova proposta | Envie “Remarcar DD/MM/AAAA 10h” com o segundo horário. Confira origem e destino. A primeira reserva ainda deve estar ativa. |
| 5. Remarcação | Confirme com a nova referência. Confira a nova hora no telefone e atualize o painel. Só ela deve estar ativa. |
| 6. Código | Abra `/meus-horarios` em sessão nova, peça o código para o número autorizado e use-o no site. Confira o horário remarcado. Não envie o código no chat e não o registre na evidência. |
| Encerramento | Cancele pelo portal, confirme e confira o histórico e a ausência de reservas ativas no painel. Não envie pedido adicional no chat. |

A primeira confirmação pode criar o cliente sem nome. O painel indica a origem da reserva. Na conta de teste, evite mensagens extras, saudações, reenvios e lembretes durante a prova. Uma tentativa divergente exige conciliação antes de uma nova execução isolada.

## Evidência e parada

Aguarde os recibos e a conclusão dos callbacks. Depois do encerramento da janela, uma nova mensagem em trânsito recebe 409 para permanecer pendente de revisão no transporte. Recibos e repetições de eventos já persistidos continuam sendo reconhecidos. Execute, no mesmo ambiente privado, mantendo as variáveis da janela.

```sh
umask 077
python manage.py pilot_check evidence > "$PRIVATE_DIR/evidence.json"
```

O comando exige os seis envios entregues, a mesma cadeia de criação e remarcação, código de acesso consumido pelo titular e cancelamento autenticado posterior. O relatório contém referências HMAC e uma assinatura, sem telefone, código, texto ou IDs brutos. Confronte-o com os recibos do transporte. Guarde também as verificações manuais em registro privado. O JSON sozinho não prova o que apareceu no aparelho ou no painel. A assinatura usa um segredo compartilhado entre serviços e não substitui revisão independente.

**Interrompa** se aparecer outro destinatário, reserva duplicada, troca de barbearia, preço ou horário divergente, entrega incerta, falha de autenticação ou custo inesperado. Suspenda o transporte e os consumidores da automação, preserve as evidências e confira a reserva no painel antes de qualquer repetição. Não recrie uma reserva por falta de resposta. Mensagens já submetidas ao provedor não podem ser recolhidas.

Ao terminar, suspenda o transporte, encerre as sessões de teste, desabilite o agente e revogue o vínculo conforme o procedimento do ambiente. Concilie pendências antes de restaurar serviços. O prazo do piloto limita o canal e o acesso das sessões de cliente à área do piloto. Ele não encerra a conta da equipe, não invalida links assinados existentes e não apaga históricos ou backups. Limpar as três variáveis na aplicação retira a restrição. Só faça isso depois de desativar o canal e encerrar os acessos de teste.
