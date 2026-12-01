"""FKs compostas por tenant na tabela da restrição serviço → profissionais.

O Django não declara FK composta; aqui o banco garante o que o `TenantModel` confere em
Python: um `ServiceProfessional` só liga serviço e profissional da mesma barbearia, mesmo
por SQL direto ou por um manager sem filtro. Os alvos são as constraints únicas
`(id, tenant_id)` criadas na 0001.
"""

from django.db import migrations


def _fk(table: str, name: str, column: str, target: str) -> tuple[str, str]:
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {name} "
        f"FOREIGN KEY ({column}, tenant_id) REFERENCES {target} (id, tenant_id)",
        f"ALTER TABLE {table} DROP CONSTRAINT {name}",
    )


SERVICE_FK = _fk(
    "catalog_serviceprofessional",
    "catalog_sp_service_same_tenant_fk",
    "service_id",
    "catalog_service",
)
PROFESSIONAL_FK = _fk(
    "catalog_serviceprofessional",
    "catalog_sp_professional_same_tenant_fk",
    "professional_id",
    "catalog_professional",
)


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(sql=SERVICE_FK[0], reverse_sql=SERVICE_FK[1]),
        migrations.RunSQL(sql=PROFESSIONAL_FK[0], reverse_sql=PROFESSIONAL_FK[1]),
    ]
