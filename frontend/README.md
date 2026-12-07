# frontend

SPA React 19 + Vite 7 + TypeScript. Duas superfícies no mesmo app: cliente em `/` e painel do barbeiro em `/painel` (ADR 0001).

```sh
npm ci
npm run dev        # http://ryu.localhost:5173, com a api do compose em 127.0.0.1:8000
npm run lint       # eslint
npm run typecheck  # tsc -b
npm run build      # dist/
npm run api:types  # regenera src/api/schema.d.ts a partir de openapi.json
```

`VITE_API_PROXY` muda o destino do proxy de `/api` (no compose: `http://api:8000`). O proxy mantém o header Host, porque o tenant é resolvido pelo subdomínio e o cookie de sessão não tem `Domain`.

## Como está organizado

```
src/
  api/        client.ts (openapi-fetch + X-CSRFToken), schema.d.ts (gerado, não editar)
  theme/      tokens.css (variáveis com valor padrão), applyTheme.ts (theme do tenant → variáveis)
  tenant/     TenantProvider: GET /api/v1/tenant no boot; 404 `platform_host` = plataforma,
              404 `tenant_not_found` = barbearia inexistente/inativa, resto = erro com retry
  auth/       SessionProvider: GET /auth/me, login (csrf + POST), logout; phone.ts normaliza E.164
  components/ Shell: cabeçalho com o nome da barbearia, Painel e Sair
  booking/    fluxo do cliente (#17): api.ts (catálogo, slots, reservas e mensagens por `code`),
              format.ts (datas no fuso do tenant, preço, duração), useLoader.ts (carrega/retry/
              replace sem setState em efeito), useCatalog.ts, SlotPicker (dia + horários por
              período), Steps (barra "Passo N de M")
  pages/      BookingPage (/: serviço → profissional → horário → dados → confirmação),
              MyBookingPage (/r/:token: ver, cancelar, remarcar), PainelPage (/painel),
              LoginPage, PlatformPage
```

Regras:

- Componente nenhum usa cor, fonte ou raio fixos: só `var(--…)` de `tokens.css`. O `theme` do tenant (JSON) sobrescreve essas variáveis no `<html>`; chave aninhada vira nome com hífen (`color.primary` → `--color-primary`). Chave válida: `[a-z0-9]+` com hífen simples entre partes (`on-primary`, `2xl`); valor até 200 caracteres sem `;`, `{`, `}`, `<`, `>`, `\\`, `url(`, `expression(`, `@import` ou `javascript:`; no máximo 4 níveis. O resto é ignorado em silêncio.
- Toda chamada à API tem timeout de 15 s (`REQUEST_TIMEOUT_MS`); `GET /auth/me` que falha por rede ou 5xx vira estado `error` com "tentar de novo", nunca "sem sessão" (só 403/401 é anônimo). Ao voltar para a aba, a sessão é relida.
- O cliente da API é tipado pelo OpenAPI commitado em `openapi.json`. Mudou a API, roda `make openapi` na raiz (regenera o JSON e o `schema.d.ts`) e commita os dois; um teste do backend compara o arquivo com o schema gerado.
- Nada é desenhado antes de `GET /api/v1/tenant` responder, para o tema não piscar.
- Fluxo do cliente (ADR 0005): sem conta nem senha; nome e WhatsApp só no último passo. Com um profissional só para o serviço, a tela "Com quem?" não aparece; com mais de um, há a opção "Qualquer profissional" (slots sem `professional=`, e o `professional` de cada slot vai no `POST /bookings`). Toda data é formatada com `Intl` no `timezone` do tenant, nunca no do aparelho.
- "Meu horário" (`/r/:token`) mostra a reserva que o servidor devolve para o token; depois de remarcar, a mesma URL já mostra a nova reserva (o backend segue `rescheduled_to`), então a página só troca o dado em memória (`replace`). `token_invalido` vira a tela "Link sem reserva"; outro erro, "tentar de novo".
- Mensagens de erro vêm do `code` da API (`horario_indisponivel`, `servico_nao_atendido`, `telefone_de_equipe`, …) em `booking/api.ts`; sem `code` conhecido, mostra o `detail` que a API mandou. 429 vira "muitos pedidos em pouco tempo".
