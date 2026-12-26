"""قوالب الكتب ونسخها: الجداول وحمايتها ونصوصها الأولى (docs/specs/correspondence.md §7.2 و§7.4 و§14).

ما غادر المسودة لا يُحذف ولا يتغير منه إلا أرشفة المفعّلة، على نمط 0003. وTRUNCATE لا يراه محفِّز الصف، فتُسحب صلاحيته
من دور التطبيق، ومعها ما يمحو من عدّل النسخة لأن عليه يقوم منع التفعيل. ويبقى UPDATE على القالب لأن قفل صفه يحتاجه.

الزرع آخر خطوة، فيبدأ به التراجع: يُرفض قبل أي تغيير إن أنشأ أحد نسخة، لأن إسقاط الجداول يمحوها.
الأعمدة منسوخة من النموذج عند كتابة الهجرة، واختبار يحرس اتفاقهما. وعلى غير PostgreSQL لا يعمل المحفِّز ولا السحب.
"""
import uuid

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils import timezone

from apps.core.app_role import revoke_from_app_role

START_ADDRESSEE, START_SUBJECT = "{المخاطَب}", "تدقيق أعمال {صفة_الجهة}."
START_BODY = (
    "نود إعلامكم بأن فريقنا سيباشر أعمال التدقيق الميداني والمكتبي على {صفة_الجهة_الموقرة}.\n"
    "تأتي هذه المهمة تفعيلاً للصلاحيات الممنوحة لنا بموجب ميثاق التدقيق الداخلي (البند ثامناً)، وتهدف إلى تقييم كفاية وفعالية إجراءات الامتثال والضوابط الرقابية.\n"
    "يرجى التفضل بالعلم وتوجيه كوادركم لتسهيل مهمة فريق التدقيق وتوفير البيانات والمستندات اللازمة عند الطلب، تحقيقاً لمصلحة العمل."
)
END_ADDRESSEE, END_SUBJECT = "السيد المدير المفوض المحترم", "انتهاء مهمة تدقيقية."
END_BODY = (
    "وبالإشارة إلى كتابنا ذي العدد ({عدد_كتاب_البدء}) بتاريخ ({تاريخ_كتاب_البدء})، نود إعلامكم بانتهاء أعمال المهمة التدقيقية الخاصة بـ {اسم_الجهة}.\n"
    "وقد تم تنفيذ إجراءات التدقيق المخططة ضمن نطاق المهمة، والاطلاع على الوثائق والبيانات والمعلومات المتاحة ذات العلاقة، بما ينسجم مع أهداف المهمة التدقيقية المعتمدة.\n"
    "وعليه، تم إعداد التقرير النهائي الخاص بالمهمة ذي العدد ({عدد_التقرير}) بتاريخ ({تاريخ_التقرير})، متضمناً أهم الملاحظات والنتائج والتوصيات، لغرض الاطلاع واتخاذ ما ترونه مناسباً بشأنها، والتوجيه بما يلزم لمعالجة الملاحظات الواردة فيه ضمن التوقيتات الزمنية المحددة."
)
COMMISSION = "استناداً إلى التكليف ذي المرجع ({مرجع_التكليف})، "
# المفتاح ← (إلى، الموضوع، النص). «إلى/» و«م/» والتحية والخاتمة تطبعها الورقة
TEXTS = {
    "start_scheduled": (
        START_ADDRESSEE,
        START_SUBJECT,
        "استناداً إلى خطة التدقيق الداخلي السنوية المعتمدة لعام {سنة_الخطة}، وإشارة إلى المهمة المجدولة برقم ({رقم_المهمة})، " + START_BODY,
    ),
    "start_unscheduled": (
        START_ADDRESSEE,
        START_SUBJECT,
        COMMISSION + "وإشارة إلى المهمة غير المجدولة برقم ({رقم_المهمة})، " + START_BODY,
    ),
    "end_scheduled": (
        END_ADDRESSEE,
        END_SUBJECT,
        "استناداً إلى الخطة السنوية لقسم الرقابة والتدقيق الداخلي لعام ({سنة_الخطة})، " + END_BODY,
    ),
    "end_unscheduled": (END_ADDRESSEE, END_SUBJECT, COMMISSION + END_BODY),
}

FROZEN = (
    "id",
    "template_id",
    "version_no",
    "addressee",
    "subject",
    "body",
    "created_by_id",
    "created_at",
    "previewed_at",
    "activated_by_id",
    "activated_at",
)
_CHANGED = "\n       OR ".join(f"NEW.{column} IS DISTINCT FROM OLD.{column}" for column in FROZEN)
FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION correspondence_template_version_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'draft' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'correspondence_templateversion is not a draft: DELETE blocked';
    END IF;
    IF OLD.status <> 'active' OR NEW.status <> 'archived'
       OR {_CHANGED} THEN
        RAISE EXCEPTION 'correspondence_templateversion is not a draft: only archiving the active version is allowed';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""
TRIGGER = "correspondence_template_version_frozen_trg"
REVOKED = {
    "correspondence_lettertemplate": ("DELETE", "TRUNCATE", "TRIGGER"),
    "correspondence_templateversion": ("DELETE", "TRUNCATE", "TRIGGER"),
    "correspondence_templateeditor": ("UPDATE", "DELETE", "TRUNCATE", "TRIGGER"),
}


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(FUNCTION_SQL)
    schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON correspondence_templateversion;")
    schema_editor.execute(
        f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE OR DELETE ON correspondence_templateversion "
        "FOR EACH ROW EXECUTE FUNCTION correspondence_template_version_frozen();"
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON correspondence_templateversion;")
    schema_editor.execute("DROP FUNCTION IF EXISTS correspondence_template_version_frozen();")


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


def seed(apps, schema_editor):
    """نسخة أولى مفعّلة لكل قالب، بلا منشئ ولا مفعِّل: اعتماد المواصفة اعتماد لها."""
    LetterTemplate = apps.get_model("correspondence", "LetterTemplate")
    TemplateVersion = apps.get_model("correspondence", "TemplateVersion")
    for key, (addressee, subject, body) in TEXTS.items():
        TemplateVersion.objects.create(
            template=LetterTemplate.objects.create(key=key),
            version_no=1,
            status="active",
            addressee=addressee,
            subject=subject,
            body=body,
            activated_at=timezone.now(),
        )


def refuse_if_used(apps, schema_editor):
    TemplateVersion = apps.get_model("correspondence", "TemplateVersion")
    if TemplateVersion.objects.exclude(version_no=1, created_by=None).exists():
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0004: في القوالب نسخ أنشأها المستخدمون، والتراجع يمحوها. استعد القاعدة من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("correspondence", "0003_register_protection"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LetterTemplate",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "key",
                    models.CharField(
                        choices=[
                            ("start_scheduled", "كتاب بدء مهمة مجدولة"),
                            ("start_unscheduled", "كتاب بدء مهمة غير مجدولة"),
                            ("end_scheduled", "كتاب انتهاء مهمة مجدولة"),
                            ("end_unscheduled", "كتاب انتهاء مهمة غير مجدولة"),
                        ],
                        max_length=32,
                        unique=True,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="TemplateVersion",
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
                ("version_no", models.PositiveIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "مسودة"),
                            ("active", "مفعّلة"),
                            ("archived", "مؤرشفة"),
                            ("discarded", "مهملة"),
                        ],
                        default="draft",
                        max_length=16,
                    ),
                ),
                ("addressee", models.CharField(max_length=500)),
                ("subject", models.CharField(max_length=500)),
                (
                    "body",
                    models.TextField(
                        validators=[django.core.validators.MaxLengthValidator(10000)]
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("previewed_at", models.DateTimeField(blank=True, null=True)),
                ("activated_at", models.DateTimeField(blank=True, null=True)),
                (
                    "activated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "template",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="versions",
                        to="correspondence.lettertemplate",
                    ),
                ),
            ],
            options={
                "ordering": ["template", "-version_no"],
            },
        ),
        migrations.CreateModel(
            name="TemplateEditor",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "version",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="editors",
                        to="correspondence.templateversion",
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="templateversion",
            constraint=models.UniqueConstraint(
                fields=("template", "version_no"),
                name="uniq_letter_template_version_no",
            ),
        ),
        migrations.AddConstraint(
            model_name="templateversion",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "active")),
                fields=("template",),
                name="uniq_letter_template_active",
            ),
        ),
        migrations.AddConstraint(
            model_name="templateversion",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "draft")),
                fields=("template",),
                name="uniq_letter_template_draft",
            ),
        ),
        migrations.AddConstraint(
            model_name="templateeditor",
            constraint=models.UniqueConstraint(
                fields=("version", "user"), name="uniq_letter_template_editor"
            ),
        ),
        migrations.RunPython(create_trigger, drop_trigger),
        # لا تُعاد الصلاحيات عند التراجع، كما في 0003
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
        migrations.RunPython(seed, refuse_if_used),
    ]
