# ADRs

Decisões de arquitetura, uma por arquivo (`NNNN-titulo.md`), no formato curto: contexto,
decisão, alternativas consideradas e consequências. Uma ADR entra já como "aceita" no PR que
a introduz, e o merge desse PR na `main` é a aceitação; enquanto o PR está aberto, a ADR está
em discussão. Para mudar uma decisão, escreve-se outra ADR que substitui a anterior, sem apagar
a antiga.

| # | Título | Status |
| --- | --- | --- |
| [0001](0001-stack.md) | Stack: Django + DRF no back, React + Vite + TypeScript no front | aceito |
| [0002](0002-multi-tenant-por-linha.md) | Multi-tenant por linha, com o tenant resolvido pelo host | aceito |
| [0003](0003-conta-e-sessao-por-subdominio.md) | Conta por barbearia e sessão presa ao subdomínio | aceito |
| [0004](0004-operacao-e-escala.md) | Operação e escala: VM atual em containers, PgBouncer e RabbitMQ | aceito |
| [0005](0005-cliente-sem-senha.md) | Cliente sem senha: a identidade do cliente é o telefone | aceito |

A visão dos módulos está em [`../architecture.md`](../architecture.md).
