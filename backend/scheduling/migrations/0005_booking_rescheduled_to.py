"""`Booking.rescheduled_to` (#17, decisão de 07/12): a reserva cancelada por uma remarcação
aponta para a que a substituiu, e o link antigo do cliente segue essa cadeia.

Como nas migrations 0002 e 0004: além da FK do Django, duas FKs compostas garantem no banco o
que o token depois confia: `(rescheduled_to_id, tenant_id)` impede a cadeia de cruzar barbearias
e `(rescheduled_to_id, customer_id)` impede que ela leve a reserva de outro cliente (o link
antigo seguiria até ela). Os alvos são as constraints únicas `(id, tenant_id)` e
`(id, customer_id)` criadas aqui. A check `rescheduled_only_cancelled` só deixa reserva
cancelada apontar para outra, e nunca para si mesma.
"""

import django.db.models.deletion
from django.db import migrations, models


def _fk(name: str, column: str) -> tuple[str, str]:
    return (
        f"ALTER TABLE scheduling_booking ADD CONSTRAINT {name} "
        f"FOREIGN KEY (rescheduled_to_id, {column}) REFERENCES scheduling_booking (id, {column})",
        f"ALTER TABLE scheduling_booking DROP CONSTRAINT {name}",
    )


SAME_TENANT_FK = _fk("scheduling_booking_rescheduled_same_tenant_fk", "tenant_id")
SAME_CUSTOMER_FK = _fk("scheduling_booking_rescheduled_same_customer_fk", "customer_id")


class Migration(migrations.Migration):
    dependencies = [
        ("scheduling", "0004_booking_same_tenant_links"),
    ]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="rescheduled_to",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="rescheduled_from",
                to="scheduling.booking",
                verbose_name="remarcada para",
            ),
        ),
        migrations.AddConstraint(
            model_name="booking",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("rescheduled_to__isnull", True),
                    models.Q(
                        ("status", "cancelled"),
                        models.Q(("rescheduled_to", models.F("id")), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="scheduling_booking_rescheduled_only_cancelled",
            ),
        ),
        migrations.AddConstraint(
            model_name="booking",
            constraint=models.UniqueConstraint(
                fields=("id", "tenant"), name="scheduling_booking_id_tenant"
            ),
        ),
        migrations.AddConstraint(
            model_name="booking",
            constraint=models.UniqueConstraint(
                fields=("id", "customer"), name="scheduling_booking_id_customer"
            ),
        ),
        migrations.RunSQL(sql=SAME_TENANT_FK[0], reverse_sql=SAME_TENANT_FK[1]),
        migrations.RunSQL(sql=SAME_CUSTOMER_FK[0], reverse_sql=SAME_CUSTOMER_FK[1]),
    ]
