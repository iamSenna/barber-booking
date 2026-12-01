"""FK composta por tenant de disponibilidade e exceção para o profissional.

O Django não declara FK composta; aqui o banco garante o que o `TenantModel` confere em
Python: a agenda só aponta para profissional da mesma barbearia, mesmo por SQL direto ou por
um manager sem filtro. O alvo é a constraint única `(id, tenant_id)` de `catalog_professional`.
"""

from django.db import migrations


def _fk(table: str, name: str) -> tuple[str, str]:
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {name} "
        f"FOREIGN KEY (professional_id, tenant_id) REFERENCES catalog_professional (id, tenant_id)",
        f"ALTER TABLE {table} DROP CONSTRAINT {name}",
    )


AVAILABILITY_FK = _fk("scheduling_availability", "scheduling_availability_same_tenant_fk")
EXCEPTION_FK = _fk("scheduling_availabilityexception", "scheduling_exception_same_tenant_fk")


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0002_same_tenant_links"),
        ("scheduling", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(sql=AVAILABILITY_FK[0], reverse_sql=AVAILABILITY_FK[1]),
        migrations.RunSQL(sql=EXCEPTION_FK[0], reverse_sql=EXCEPTION_FK[1]),
    ]
