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
  tenant/     TenantProvider: GET /api/v1/tenant no boot; 404 = host da plataforma
  auth/       SessionProvider: GET /auth/me, login (csrf + POST), logout; phone.ts normaliza E.164
  components/ Shell: cabeçalho com o nome da barbearia, Painel e Sair
  pages/      HomePage (/), PainelPage (/painel), LoginPage, PlatformPage
```

Regras:

- Componente nenhum usa cor, fonte ou raio fixos: só `var(--…)` de `tokens.css`. O `theme` do tenant (JSON) sobrescreve essas variáveis no `<html>`; chave aninhada vira nome com hífen (`color.primary` → `--color-primary`).
- O cliente da API é tipado pelo OpenAPI commitado em `openapi.json`. Mudou a API, roda `make openapi` na raiz (regenera o JSON e o `schema.d.ts`) e commita os dois; um teste do backend compara o arquivo com o schema gerado.
- Nada é desenhado antes de `GET /api/v1/tenant` responder, para o tema não piscar.
