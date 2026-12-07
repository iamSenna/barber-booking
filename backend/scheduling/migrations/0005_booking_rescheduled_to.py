"""`Booking.rescheduled_to` (#17, decisão de 07/12): a reserva cancelada por uma remarcação
aponta para a que a substituiu, e o link antigo do cliente segue essa cadeia.

Como nas migrations 0002 e 0004: além da FK do Django, uma FK composta `(rescheduled_to_id,
tenant_id)` garante no banco que a cadeia nunca cruza barbearias, apontando para a constraint
única `(id, tenant_id)` criada aqui. A check `rescheduled_only_cancelled` só deixa reserva
cancelada apontar para outra, e nunca para si mesma.
"""

import django.db.models.deletion
from django.db import migrations, models

RESCHEDULED_FK = (
    "ALTER TABLE scheduling_booking ADD CONSTRAINT scheduling_booking_rescheduled_same_tenant_fk "
    "FOREIGN KEY (rescheduled_to_id, tenant_id) REFERENCES scheduling_booking (id, tenant_id)",
    "ALTER TABLE scheduling_booking DROP CONSTRAINT scheduling_booking_rescheduled_same_tenant_fk",
)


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
        migrations.RunSQL(sql=RESCHEDULED_FK[0], reverse_sql=RESCHEDULED_FK[1]),
    ]
