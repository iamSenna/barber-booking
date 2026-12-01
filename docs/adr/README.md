# ADRs

Decisões de arquitetura, uma por arquivo (`NNNN-titulo.md`), no formato curto: contexto,
decisão, alternativas consideradas e consequências. Uma ADR nasce "proposta" e vira "aceita"
quando o PR que a introduz entra na `main`; para mudar uma decisão, escreve-se outra ADR que
substitui a anterior, sem apagar a antiga.

| # | Título | Status |
| --- | --- | --- |
| [0001](0001-stack.md) | Stack: Django + DRF no back, React + Vite + TypeScript no front | proposto |
| [0002](0002-multi-tenant-por-linha.md) | Multi-tenant por linha, com o tenant resolvido pelo host | proposto |
| [0003](0003-conta-e-sessao-por-subdominio.md) | Conta por barbearia e sessão presa ao subdomínio | proposto |
| [0004](0004-operacao-e-escala.md) | Operação e escala: VM atual em containers, PgBouncer e RabbitMQ | proposto |

A visão dos módulos está em [`../architecture.md`](../architecture.md).
