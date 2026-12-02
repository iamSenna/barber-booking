# ADR 0003 · Conta por barbearia e sessão presa ao subdomínio

- Status: aceito (PR #21, 2026-12-01); item 6 parcialmente substituído pela ADR 0005 (cliente sem senha, 2026-12-02)
- Data: 2026-12-01
- Decide: iamSenna
- Relacionadas: ADR 0002 (tenant pelo host), ADR 0005 (cliente sem senha)

## Contexto

Decidido em 28/11: **uma conta por barbearia**. O mesmo telefone em duas barbearias são duas
contas independentes, com senhas e históricos separados; o cliente não "pertence" à plataforma,
pertence à barbearia que ele usa. Login é por telefone e senha, porque o barbeiro e o cliente
já se falam por WhatsApp e ninguém lembra e-mail.

Restrições do Django: `USERNAME_FIELD` precisa ser único na tabela; `authenticate()` recebe
credenciais, não o host; o admin e `createsuperuser` esperam um User "normal".

## Decisão

1. **Custom User em `accounts` desde a primeira migration** (`AUTH_USER_MODEL =
   "accounts.User"`), com:
   - `tenant = ForeignKey(Tenant, null=True, on_delete=PROTECT)`: nulo só para contas da
     plataforma (iamSenna, suporte), que existem apenas no admin;
   - `phone` em E.164 (`+5511999999999`), `name`, `password` com **argon2**
     (`argon2-cffi`, primeiro em `PASSWORD_HASHERS`), `is_active`, `created_at`;
   - `login_key` = `"<tenant_id>:<phone>"` para contas de tenant e `"platform:<phone>"` para
     contas da plataforma, campo interno, único, preenchido em `save()`, usado como
     `USERNAME_FIELD`. É só uma chave técnica: nenhuma tela mostra isso;
   - `UniqueConstraint(tenant, phone)` como regra de negócio explícita, além do `login_key`;
   - `role` ∈ {`client`, `professional`, `owner`} no próprio User (um papel por conta, por
     tenant; um barbeiro que atende em duas barbearias tem duas contas). Permissões finas do
     Django (`is_staff`, grupos) ficam só para contas da plataforma.
2. **Backend de autenticação pelo host.** `accounts.backends.TenantPhoneBackend` recebe
   `phone` e `password`, lê `tenants.current_tenant()` (ADR 0002), monta o `login_key` e
   delega a checagem de senha ao `ModelBackend`. Sem tenant ativo, só o `login_key` da
   plataforma é aceito, e apenas em hosts da plataforma (admin). `createsuperuser` pede
   `phone` e cria conta de plataforma.
3. **Sessão no cookie, sem `Domain`.** Web usa sessão do Django em cookie `httpOnly`,
   `SameSite=Lax`, `Secure` fora de dev, e **nunca** define `SESSION_COOKIE_DOMAIN` nem
   `CSRF_COOKIE_DOMAIN`. Com isso o navegador prende o cookie ao host exato: a sessão de
   `ryu.<dominio>` não é enviada para `outra.<dominio>`.
4. **Defesa em profundidade na requisição.** Mesmo que um cookie chegue ao host errado, o
   middleware de `accounts` compara `request.user.tenant_id` com o tenant do host e, se não
   bater, encerra a sessão e trata como anônimo. Conta de plataforma só é válida em hosts da
   plataforma.
5. **CSRF ligado** para a SPA: o front lê o cookie `csrftoken` e manda `X-CSRFToken`; a API
   expõe `GET /api/v1/auth/csrf` para iniciar. `CSRF_TRUSTED_ORIGINS` recebe o wildcard do
   domínio em hml/prod.
6. **Rotas de auth na v0.1:** `POST /api/v1/auth/login` (`phone`, `password`),
   `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`. Cadastro do cliente no fim do
   agendamento (v0.2) e recuperação de senha por código no WhatsApp (v0.3) ficam fora.
7. **App nativo (depois):** token (access curto + refresh rotativo) carregando `tenant_id`;
   a API recusa token de tenant diferente do host. Não entra agora, mas a decisão de prender
   identidade ao tenant já vale para ele.

## Alternativas consideradas

| Alternativa | Por que não |
| --- | --- |
| Conta global com vínculo N:N a barbearias | Contraria a decisão de 28/11; cliente de uma barbearia apareceria como "já cadastrado" na concorrente, e a senha vazaria de contexto. |
| Login por e-mail | Público não usa e-mail no dia a dia; telefone já é a identidade no WhatsApp. |
| JWT no navegador | Precisa de armazenamento em JS (XSS) ou de cookie mesmo assim; sessão do Django já dá CSRF, revogação e admin. JWT fica para o app nativo. |
| Cookie com `Domain=.<dominio>` + checagem de tenant | Funciona, mas depende de nunca esquecer a checagem; sem `Domain` o navegador faz o isolamento por nós, e a checagem vira segunda linha. |
| Tabela `Membership` (User × Tenant × Role) | Mais flexível, porém a conta já é por tenant; um papel direto no User é mais simples e cobre autônomo e equipe. Revisitar se surgir "um login, várias barbearias" para donos de rede. |

## Consequências

- Duas contas para a mesma pessoa em duas barbearias é comportamento esperado; o suporte
  precisa saber disso.
- Até a v0.3 não há verificação do telefone nem "esqueci minha senha" self-service: quem
  esquecer depende do barbeiro ou do admin. Aceito no piloto, registrado no plano.
- Custom User no início evita a migração dolorosa depois; o custo é um pouco mais de código
  na #5 (manager, forms do admin, `createsuperuser`).
- Testes obrigatórios na #5: mesmo telefone em dois tenants gera duas contas; login em
  `ryu.localhost` funciona e a mesma sessão é recusada em `outra.localhost`; conta de
  plataforma não loga em host de tenant.
