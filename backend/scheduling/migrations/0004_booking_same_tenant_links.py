"""FKs compostas por tenant da reserva: profissional, serviço e cliente da mesma barbearia.

Como nas migrations 0002 do catálogo e da agenda: o Django não declara FK composta, o banco
garante o que o `TenantModel`/`clean()` confere em Python, também por SQL direto ou por um
manager sem filtro. Os alvos são as constraints únicas `(id, tenant_id)` de cada tabela
(`accounts_user_id_tenant` entra na 0002 de accounts).
"""

from django.db import migrations


def _fk(name: str, column: str, target: str) -> tuple[str, str]:
    return (
        f"ALTER TABLE scheduling_booking ADD CONSTRAINT {name} "
        f"FOREIGN KEY ({column}, tenant_id) REFERENCES {target} (id, tenant_id)",
        f"ALTER TABLE scheduling_booking DROP CONSTRAINT {name}",
    )


PROFESSIONAL_FK = _fk(
    "scheduling_booking_professional_same_tenant_fk", "professional_id", "catalog_professional"
)
SERVICE_FK = _fk("scheduling_booking_service_same_tenant_fk", "service_id", "catalog_service")
CUSTOMER_FK = _fk("scheduling_booking_customer_same_tenant_fk", "customer_id", "accounts_user")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_user_id_tenant"),
        ("scheduling", "0003_booking"),
    ]

    operations = [
        migrations.RunSQL(sql=PROFESSIONAL_FK[0], reverse_sql=PROFESSIONAL_FK[1]),
        migrations.RunSQL(sql=SERVICE_FK[0], reverse_sql=SERVICE_FK[1]),
        migrations.RunSQL(sql=CUSTOMER_FK[0], reverse_sql=CUSTOMER_FK[1]),
    ]
