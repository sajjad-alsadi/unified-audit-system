from django.core.management.base import BaseCommand

from apps.accounts.models import Permission, Role, RolePermission

ADMIN_PERMISSIONS = ("users.manage", "mfa.reset", "settings.edit", "system.health_view")

ROLES = [
    ("head", "مدير القسم ومعاونه", "Head of Department"),
    ("supervisor", "مسؤول شعبة", "Division Supervisor"),
    ("auditor", "مدقق", "Auditor"),
    ("viewer", "مطّلع (قراءة فقط)", "Viewer"),
    ("sysadmin", "مدير التطبيق", "System Administrator"),
    ("auditee", "عميل التدقيق", "Auditee"),
]

PERMISSIONS = [
    ("users.manage", "إدارة المستخدمين والأدوار", "Manage users and roles"),
    ("mfa.reset", "إعادة ضبط المصادقة الثنائية", "Reset MFA"),
    ("settings.edit", "الترجمات والإعدادات", "Edit settings"),
    ("auditlog.view", "عرض سجل تدقيق النظام", "View audit log"),
    ("universe.manage", "إدارة عالم التدقيق وتقييم المخاطر", "Manage audit universe"),
    ("universe.view", "عرض عالم التدقيق", "View audit universe"),
    ("plan.manage", "إدارة الخطة السنوية وتعديل الملحق التشغيلي", "Manage annual plan"),
    ("plan.view", "عرض الخطة السنوية", "View annual plan"),
    ("engagement.create", "إنشاء مهمة تدقيق وإسنادها", "Create engagements"),
    ("task.assign", "إسناد المهام الفرعية وإدارتها", "Assign sub-tasks"),
    ("task.execute", "تنفيذ المهام الفرعية", "Execute sub-tasks"),
    ("engagement.view_all", "عرض كل مهام التدقيق", "View all engagements"),
    ("engagement.export_bundle", "تصدير حزمة ملفات مهمة تدقيق ضمن نطاقه", "Export engagement evidence bundle within scope"),
    ("engagement.bundle_full", "تصدير الحزمة الكاملة لمهام التدقيق", "Export full engagement evidence bundles"),
    ("workpaper.execute", "تنفيذ أوراق العمل ورفع الأدلة", "Execute workpapers"),
    ("workpaper.review", "مراجعة أوراق العمل", "Review workpapers"),
    ("workpaper.approve", "اعتماد برامج العمل وأوراق العمل", "Approve workpapers"),
    ("finding.write", "كتابة الملاحظات والتوصيات", "Write findings"),
    ("finding.approve", "اعتماد الملاحظات", "Approve findings"),
    ("finding.send_to_auditee", "الإرسال الرسمي لعميل التدقيق", "Send finding to auditee"),
    ("tolerance.approve", "اعتماد علامة تجاوز حد التحمل", "Approve risk tolerance flag"),
    ("report.approve", "اعتماد التقرير النهائي", "Approve final report"),
    ("reports.view_all", "الاطلاع على التقارير والملاحظات", "View reports and findings"),
    ("report.create", "إعداد التقارير الدورية", "Create periodic reports"),
    ("report.review", "مراجعة التقارير من الشعبة", "Review reports"),
    ("report.issue", "إصدار التقارير", "Issue reports"),
    ("report.distribute", "توزيع التقارير وتسجيله", "Distribute reports"),
    ("report.texts_manage", "إدارة النصوص الثابتة للتقارير", "Manage report fixed texts"),
    ("report.import_run", "ترحيل بيانات Excel للتقارير", "Run Excel data import"),
    ("advance.view", "عرض السلف وتصديرها", "View and export advances"),
    ("advance.approve_note", "اعتماد ملاحظة سلفة", "Approve advance note"),
    ("advance.send_note", "إرسال ملاحظة سلفة", "Send advance note"),
    ("advance.approve_closure", "اعتماد إغلاق سلفة", "Approve advance closure"),
    ("periodic_review.write", "إدارة سجل الأعمال الرقابية الدورية", "Manage periodic review register"),
    ("followup.update", "تحديث حالة المتابعة", "Update follow-up"),
    ("retention.review", "مراجعة سجل الاحتفاظ", "Review retention register"),
    ("retention.approve_destruction", "اعتماد الإتلاف بعد انتهاء الاحتفاظ", "Approve destruction after retention expiry"),
    ("rcm.author", "إنشاء قوالب برامج العمل (RCM)", "Author RCM templates"),
    ("rcm.review", "مراجعة قوالب برامج العمل (RCM)", "Review RCM templates"),
    ("rcm.approve", "اعتماد قوالب برامج العمل (RCM)", "Approve RCM templates"),
    ("sampling.execute", "تنفيذ العينات", "Execute sampling"),
    ("dashboard.view", "لوحات المؤشرات والتقارير", "View dashboards"),
    ("system.health_view", "عرض الصحة التشغيلية للنظام", "View system operational health"),
]

MATRIX = {
    "head": [p for p, _, _ in PERMISSIONS if p not in ADMIN_PERMISSIONS],  # يشمل engagement.bundle_full
    "supervisor": [
        "auditlog.view", "universe.manage", "universe.view", "plan.manage", "plan.view",
        "engagement.create", "engagement.view_all", "engagement.export_bundle", "workpaper.execute", "workpaper.review",
        "workpaper.approve", "finding.write", "finding.approve", "finding.send_to_auditee",
        "reports.view_all", "report.review", "followup.update", "dashboard.view",
        "task.assign", "task.execute", "periodic_review.write", "retention.review",
        "rcm.author", "rcm.review", "sampling.execute",
        "advance.view", "advance.approve_note", "advance.send_note", "advance.approve_closure",
    ],
    "auditor": [
        "advance.view",
        "universe.view", "engagement.view_all", "engagement.export_bundle", "workpaper.execute",
        "finding.write", "reports.view_all", "report.create", "followup.update",
        "dashboard.view", "task.execute", "periodic_review.write", "retention.review",
        "sampling.execute",
    ],
    "viewer": [
        "universe.view", "plan.view", "engagement.view_all", "reports.view_all", "dashboard.view",
    ],
    "sysadmin": ["users.manage", "mfa.reset", "settings.edit", "auditlog.view", "system.health_view"],
    "auditee": [],
}


class Command(BaseCommand):
    help = "زرع الأدوار الست والصلاحيات ومصفوفة الصلاحيات المعتمدة حرفياً"

    def handle(self, *args, **options):
        for code, name_ar, name_en in ROLES:
            Role.objects.update_or_create(code=code, defaults={"name_ar": name_ar, "name_en": name_en})
        for code, name_ar, name_en in PERMISSIONS:
            Permission.objects.update_or_create(code=code, defaults={"name_ar": name_ar, "name_en": name_en})
        Permission.objects.exclude(code__in=[item[0] for item in PERMISSIONS]).delete()
        count = 0
        revoked = 0
        for role_code, perm_codes in MATRIX.items():
            role = Role.objects.get(code=role_code)
            for perm_code in perm_codes:
                permission = Permission.objects.get(code=perm_code)
                _, created = RolePermission.objects.get_or_create(role=role, permission=permission)
                count += 1 if created else 0
            revoked += RolePermission.objects.filter(role=role).exclude(
                permission__code__in=perm_codes
            ).delete()[0]
        self.stdout.write(self.style.SUCCESS(f"تم زرع {len(ROLES)} أدولاً و{len(PERMISSIONS)} صلاحية ({count} منحة جديدة، {revoked} منحة مسحوبة)."))
