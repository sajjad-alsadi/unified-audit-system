"""إحالات الوارد وإحالته القائمة، وحمايتها في القاعدة (docs/specs/correspondence.md §8.2 و§10 و§14).

الصفوف القائمة تأخذ إحالة NULL، فلا يمس الترحيل قيداً مرقّماً. ويُفحص عند الرجوع ما يمحوه من بيانات هذه المرحلة قبل أي تغيير.
ولا يُفحص ما يمنع رجوع 0004–0006: الرجوع إلى 0006 وحدها رجوع إلى 0.29.0، ومن تجاوزها فحصته 0006 نفسها.
"""
import uuid
from importlib import import_module

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from apps.core.app_role import revoke_from_app_role

base = import_module("apps.correspondence.migrations.0003_register_protection")
letters = import_module("apps.correspondence.migrations.0005_composed_letters")

TRANSITIONS = {
    **base.TRANSITIONS,
    "registered": ("referred", "closed"),
    "referred": ("closed",),
    "closed": ("registered", "referred"),
}
_MOVES = ", ".join(f"('{old}', '{new}')" for old, allowed in TRANSITIONS.items() for new in allowed)
# دالة 0005 كما هي بانتقالات الحالة الجديدة وحدها
ENTRY_FUNCTION_SQL = letters.ENTRY_FUNCTION_SQL.replace(base._MOVES, _MOVES)

# للمرقّم وغيره. القفل غير لازم: صف الإحالة لا يتغير ولا يُحذف
RELATION_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION correspondence_entry_relations() RETURNS trigger AS $$
BEGIN
    IF NEW.current_referral_id IS NULL THEN
        IF TG_OP = 'UPDATE' AND OLD.current_referral_id IS NOT NULL THEN
            RAISE EXCEPTION 'correspondence_entry: the current referral cannot be cleared';
        END IF;
    ELSIF NOT EXISTS (SELECT 1 FROM public.correspondence_referral
                      WHERE id = NEW.current_referral_id AND entry_id = NEW.id) THEN
        RAISE EXCEPTION 'correspondence_entry: the current referral belongs to another entry';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""

ENTRY, REFERRAL = "correspondence_entry", "correspondence_referral"
TRIGGERS = (
    ("correspondence_entry_relations_trg", "INSERT OR UPDATE", ENTRY, "correspondence_entry_relations"),
    ("correspondence_referral_append_only_trg", "UPDATE OR DELETE", REFERRAL, "correspondence_append_only"),
)
REVOKED = {REFERRAL: ("UPDATE", "DELETE", "TRUNCATE", "TRIGGER")}


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for function_sql in (ENTRY_FUNCTION_SQL, RELATION_FUNCTION_SQL):
        schema_editor.execute(function_sql)
    for name, event, table, function in TRIGGERS:
        schema_editor.execute(f"CREATE TRIGGER {name} BEFORE {event} ON {table} FOR EACH ROW EXECUTE FUNCTION {function}();")


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for name, _event, table, _function in TRIGGERS:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table};")
    schema_editor.execute("DROP FUNCTION IF EXISTS correspondence_entry_relations();")
    schema_editor.execute(letters.ENTRY_FUNCTION_SQL)


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


def refuse_if_used(apps, schema_editor):
    if apps.get_model("correspondence", "Referral").objects.exists():
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0007: في السجل إحالات، والتراجع يمحوها. استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("correspondence", "0006_letter_gaps"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Referral",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "division",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("financial_audit", "شعبة التدقيق المالي"),
                            ("control", "شعبة الرقابة"),
                            (
                                "settlements_reconciliation",
                                "شعبة تدقيق ومطابقة التسويات والمصارف",
                            ),
                            (
                                "it_payment_systems",
                                "شعبة تدقيق تقنية المعلومات وأنظمة الدفع الإلكتروني",
                            ),
                        ],
                        max_length=32,
                    ),
                ),
                (
                    "instructions",
                    models.TextField(
                        blank=True,
                        validators=[django.core.validators.MaxLengthValidator(1000)],
                    ),
                ),
                ("due_on", models.DateField(blank=True, null=True)),
                ("referred_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "ordering": ["entry", "-referred_at"],
            },
        ),
        migrations.RemoveConstraint(
            model_name="entry",
            name="chk_correspondence_status_direction",
        ),
        migrations.AlterField(
            model_name="entry",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "مسودة"),
                    ("pending", "قيد الاعتماد"),
                    ("approved", "معتمد"),
                    ("issued", "صادر"),
                    ("cancelled", "ملغى"),
                    ("registered", "مسجّل"),
                    ("referred", "محال"),
                    ("closed", "مغلق"),
                ],
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="referral",
            name="assignee",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="referral",
            name="entry",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="referrals",
                to="correspondence.entry",
            ),
        ),
        migrations.AddField(
            model_name="referral",
            name="referred_by",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="entry",
            name="current_referral",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="correspondence.referral",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("direction", "outgoing"),
                        (
                            "status__in",
                            ["draft", "pending", "approved", "issued", "cancelled"],
                        ),
                    ),
                    models.Q(
                        ("direction", "incoming"),
                        ("status__in", ["registered", "referred", "closed"]),
                    ),
                    _connector="OR",
                ),
                name="chk_correspondence_status_direction",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("current_referral__isnull", True), ("direction", "outgoing")
                    ),
                    models.Q(
                        ("current_referral__isnull", True),
                        ("direction", "incoming"),
                        ("status", "registered"),
                    ),
                    models.Q(
                        ("current_referral__isnull", False),
                        ("direction", "incoming"),
                        ("status", "referred"),
                    ),
                    models.Q(("direction", "incoming"), ("status", "closed")),
                    _connector="OR",
                ),
                name="chk_correspondence_referral_status",
            ),
        ),
        migrations.RunPython(create_triggers, drop_triggers),
        # لا تُعاد الصلاحيات عند التراجع، كما في 0003
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
