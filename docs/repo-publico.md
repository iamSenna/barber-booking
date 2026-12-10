# Repositório público: o que não entra aqui

Este repositório é público e vai continuar público. Tudo o que é commitado, escrito em
issue, PR, comentário ou print fica visível para qualquer pessoa, e o GitHub guarda o
histórico de edições de comentários e de commits. A regra é simples: **o que não puder
aparecer numa busca do Google não entra em lugar nenhum do repositório.**

## Nunca entra

- **Segredos**: `SECRET_KEY`, senhas de banco, token do Cloudflare Tunnel, credenciais do
  R2, token do GHCR, chaves e segredos de webhook do provedor de pagamento, tokens de API do
  WhatsApp. Só por variável de ambiente; os arquivos `hml.env` e `prod.env` (ADR 0004) e o
  `.env` de dev ficam fora do git (`*.env` está no `.gitignore`; só o `.env.example` entra, e
  ele só tem valores de dev).
- **Dados reais de pessoas**: telefone, nome, e-mail ou foto de cliente, barbeiro ou dono de
  barbearia. Vale para código, fixtures, testes, migrations de dados, prints e descrições de
  issue e PR. Nos testes e exemplos usam-se telefones inventados com padrão óbvio
  (`+5511999999999`, `+5511988880001`…), nunca copiados de uma pessoa, e nomes inventados
  (os slugs de exemplo são personagens de jogo: `ryu`, `ken`).
- **Nome e dados da barbearia piloto** ou de qualquer cliente da plataforma, inclusive o
  slug real do tenant. Nas issues ela é "a barbearia piloto".
- **Infra real**: domínio de produção (`<dominio>` no texto), IPs, hostnames, nomes de
  túnel, buckets, nomes de máquina ou de quem opera a máquina. A ADR 0004 descreve a VM pelo
  tamanho, não pelo dono.
- **Links assinados e tokens de exemplo colados de um ambiente real.** O caminho
  `/api/v1/bookings/r/<token>` é a chave do cliente para a reserva: um print ou log com esse
  caminho inteiro entrega a reserva a quem o ler. Desde o #20 o log de acesso do proxy
  (`infra/caddy/Caddyfile`) e todo log da api (`core.logs.RedigeToken`, no gunicorn e no
  Django) gravam `/api/v1/bookings/r/<redigido>` em vez do token; a redação é testada em
  `backend/tests/test_operacao.py`. Mesmo assim, logs de um ambiente real não entram em
  issue, PR ou wiki sem conferir.
- **Preços, margens, comparação de provedores e condições comerciais** da plataforma.
  Isso fica no planejamento fora do repositório; nas issues entra só o que o código precisa
  (nome do campo, regra de cálculo, não o valor).
- **Ferramentas internas de quem desenvolve**: nomes de assistentes, automações, fluxos de
  aprovação ou de revisão interna, nas mensagens de commit, títulos e descrições de PR e
  comentários. A autoria dos commits é a lista de `.github/allowed-authors.txt` e o CI
  (`autoria`) barra o que estiver fora dela.

## Como se protege

- `gitleaks` roda no histórico inteiro em todo PR e é check obrigatório. Um segredo que
  escapou é segredo vazado: **trocar primeiro, limpar o histórico depois**, nunca só
  apagar o arquivo.
- Prints e vídeos de demonstração saem só de um ambiente de dev com dados semeados, nunca
  da hml ou da prod.
- Fixtures de webhook de pagamento vêm dos exemplos da documentação do provedor, com ids
  e valores de teste, nunca de um evento real.
- Antes de abrir PR ou comentar em issue, reler o texto procurando telefone, nome de
  pessoa, domínio, token ou nome de ferramenta interna. Na dúvida, generalizar.
- Edição de comentário não apaga o que foi escrito: o histórico fica público. O que
  precisar sumir de verdade exige apagar o comentário (e o conteúdo pode já ter sido
  indexado).

## Onde cada coisa fica

| O que | Onde |
| --- | --- |
| Código, testes, ADRs, documentação de uso | este repositório |
| Issues e PRs: o que fazer, regra de negócio, decisão técnica, prova em dev | este repositório |
| Segredos e arquivos de ambiente | só na máquina que roda, fora do git |
| Preços, provedor escolhido, metas comerciais, dados do piloto | planejamento privado, fora do repositório |
