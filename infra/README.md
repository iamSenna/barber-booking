# infra

Infraestrutura além do dev: compose de hml/prod, cloudflared, PgBouncer, RabbitMQ e backup no
R2. Entra na v0.2 (issue #20), seguindo a [ADR 0004](../docs/adr/0004-operacao-e-escala.md):
roda na VM atual em containers, com tudo configurado por ambiente para migrar de host sem
mudar código. O compose de dev fica na raiz (`compose.yaml`).
