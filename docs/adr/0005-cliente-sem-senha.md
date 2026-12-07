# ADR 0005 · Cliente sem senha: a identidade do cliente é o telefone

- Status: aceito (PR #29, 2026-12-02); item 3 ajustado em 2026-12-03 (repetição sem token novo);
  itens 4 e 5 ajustados em 2026-12-07 (link antigo segue a remarcação; Turnstile fora do piloto)
- Data: 2026-12-02
- Decide: iamSenna
- Relacionadas: ADR 0003 (conta por barbearia; substitui parte do item 6), issues #16 e #17

## Contexto

A ADR 0003 previa login por telefone **e senha** para toda conta, e a #17 descrevia o cadastro
do cliente no fim do agendamento como "telefone já preenchido, só define senha". Na revisão
macro de 02/12/2026 isso foi questionado: o cliente agenda uma vez a cada duas ou três semanas,
no celular, pelo link que o barbeiro mandou no WhatsApp. Uma senha nesse ponto é atrito que
não protege nada de valor (a reserva não é segredo nem tem pagamento na v0.2) e vira "esqueci
a senha" para o barbeiro resolver, porque a recuperação por WhatsApp só chega na v0.3.

A senha continua fazendo sentido para quem opera a barbearia (dono e profissionais), que
entram no painel todo dia e mexem na agenda dos outros.

## Decisão

1. **Conta de cliente não tem senha.** `role=client` **de barbearia** (`tenant` preenchido)
   nasce com `set_unusable_password()` e nunca recebe uma. O `TenantPhoneBackend` recusa login
   por senha para essas contas mesmo que alguém defina uma pelo admin: a rota
   `POST /api/v1/auth/login` é só de dono e profissional. Contas da plataforma (`tenant` nulo,
   as do admin e do `createsuperuser`) ficam fora dessa regra e continuam entrando por senha,
   qualquer que seja o `role` (hoje o `createsuperuser` deixa o padrão `client`).
2. **A identidade do cliente é o telefone na barbearia.** O que já existe continua valendo:
   `UniqueConstraint(tenant, phone)`, um `User` por telefone por barbearia, histórico preso à
   barbearia. Não há verificação do telefone na v0.2 (aceito no piloto, como a ADR 0003 já
   aceitava para a senha).
3. **Cadastro no fim do agendamento, sem conta "aberta".** `POST /api/v1/bookings` (#16)
   recebe `phone` e `name` junto com serviço, profissional e horário; o service acha ou cria o
   `User` cliente e grava a reserva na mesma transação. A resposta **não** abre sessão: quem
   diz um telefone não passa a ver as reservas daquele telefone. A criação é **idempotente**:
   repetir o mesmo pedido (mesmo telefone, profissional, serviço e horário, reserva ainda ativa)
   devolve a reserva já feita (200) em vez de "horário indisponível", **sem** um token novo
   (decisão de 03/12/2026, na #16): um pedido público não prova que controla o telefone, então
   não ganha outro link; quem perdeu o link recebe de novo pelo WhatsApp na v0.3. Pelo mesmo
   motivo esse 200 traz só `id`, horário e `token` nulo, sem `customer` (decisão de 05/12/2026,
   revisão do PR #32): repetir o pedido não dá direito ao nome gravado na primeira vez.
4. **"Meu horário" por link assinado na v0.2.** A resposta da reserva traz um token assinado
   (`django.core.signing`, com `booking_id` e `tenant_id`) e a tela de confirmação mostra o
   link `/r/<token>`, que o cliente guarda ou recebe pelo WhatsApp do barbeiro.
   `GET /api/v1/bookings/r/<token>`, `POST …/cancel` e `POST …/reschedule` aceitam esse token
   no lugar da sessão e só alcançam aquela reserva. Remarcar é cancelar e criar outra (#16), e
   a cancelada guarda `rescheduled_to`; **o link antigo continua valendo** (decisão de
   07/12/2026, revisão da parte B): o token segue essa cadeia até a reserva vigente, então o
   link que ficou no WhatsApp do cliente abre, cancela e remarca o horário atual, quantas vezes
   ele remarcar. A validade por isso não vai assinada no token: é o fim do horário da reserva
   em que a cadeia termina. A resposta de remarcar ainda traz um token novo (aponta direto para
   a nova), mas a tela não precisa trocar o link. Na v0.3 o código no WhatsApp verifica o
   telefone e aí abre uma sessão de cliente com todas as reservas dele; o link assinado
   continua valendo como atalho.
5. **Sem senha, a proteção contra abuso vai para a criação da reserva:** rate limit por IP e
   por telefone em `POST /api/v1/bookings` (já previsto na #17 para o cadastro; passa a ser
   obrigatório ali). O Turnstile (anti-robô da Cloudflare) **fica fora do piloto v0.2**
   (decisão de 07/12/2026): entra só se o rate limit se mostrar insuficiente no uso real.
   `AUTH_LOGIN_RATE` segue só para o painel. O contador é um
   `INCR` por janela fixa no Redis (atômico); com o Redis fora do ar o limite deixa passar e
   registra aviso, porque o lock e a constraint do banco já impedem duplicidade e um 503
   pararia a barbearia inteira por causa do cache (decisão de 05/12/2026, revisão do PR #32).
6. **A rota `/` da SPA deixa de ser login.** Ela vira o fluxo de agendamento (#17); a tela de
   login por senha fica em `/painel`. Virar profissional ou dono é o dono definir papel e senha
   pelo painel ou pelo admin; a regra "User não vira cliente enquanto estiver ligado a
   profissional ativo" continua.

## Alternativas consideradas

| Alternativa | Por que não |
| --- | --- |
| Senha no fim do agendamento (como a #17 descrevia) | Atrito na hora de converter, e "esqueci a senha" sem self-service até a v0.3. O que ela protegeria (ver e cancelar a própria reserva) o link assinado protege igual, sem segredo para lembrar. |
| Abrir sessão só com o telefone | Qualquer um que digite um telefone veria e cancelaria as reservas daquele número. |
| Código por SMS já na v0.2 | Custo por mensagem e mais uma integração antes do agente de WhatsApp, que é onde o código vai morar. |
| Link mágico por e-mail | O público não usa e-mail; o telefone já é a identidade no WhatsApp. |
| Decidir depois da #16 | A #16 teria de aceitar os dois modelos; é mais barato fixar agora, antes do primeiro service de reserva. |

## Consequências

- ADR 0003, item 6: `POST /api/v1/auth/login` passa a valer só para dono e profissional; o
  resto da ADR (conta por barbearia, cookie sem `Domain`, defesa no middleware) não muda.
- #16 recebe `phone` e `name` na criação, acha ou cria o cliente na transação, trata a
  repetição do mesmo pedido como idempotente (sem token novo), liga a cancelada à nova ao
  remarcar (`rescheduled_to`, para o link antigo seguir valendo) e expõe as rotas por token
  assinado além das de sessão (dono e profissional). A recusa de senha para cliente
  de barbearia no `TenantPhoneBackend` também entra na #16, com teste de que a conta da
  plataforma continua entrando no admin. `GET /api/v1/bookings/me`
  fica para a v0.3, quando existir sessão de cliente.
- #17 perde a tela de senha; o passo final pede telefone e nome, e a confirmação mostra o link
  "Meu horário". O rate limit fica na criação da reserva; Turnstile só depois do piloto.
- O `LoginPage` atual continua existindo, mas só é usado em `/painel`.
- Uma conta de cliente criada antes desta ADR com senha definida passa a não logar por ela:
  hoje não existe nenhuma fora de dev.
