from django import forms
from django.utils.translation import gettext_lazy as _

from apps.universe.models import AuditableEntity


def _descendant_ids(entity):
    ids = set()
    frontier = [entity.id]
    while frontier:
        current = frontier.pop()
        for child_id in AuditableEntity.objects.filter(parent_id=current).values_list("id", flat=True):
            if child_id not in ids:
                ids.add(child_id)
                frontier.append(child_id)
    return ids


class AuditableEntityForm(forms.ModelForm):
    class Meta:
        model = AuditableEntity
        fields = ["name_ar", "name_en", "entity_type", "parent", "description", "last_audit_date"]
        labels = {
            "name_ar": _("الاسم بالعربية"),
            "name_en": _("الاسم بالإنكليزية (اختياري)"),
            "entity_type": _("نوع الكيان"),
            "parent": _("الكيان الأب (اختياري)"),
            "description": _("الوصف (اختياري)"),
            "last_audit_date": _("تاريخ آخر تدقيق (اختياري)"),
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "last_audit_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = AuditableEntity.objects.filter(is_deleted=False)
        if self.instance.pk:
            queryset = queryset.exclude(id__in=_descendant_ids(self.instance) | {self.instance.id})
        self.fields["parent"].queryset = queryset
