"""تبويب تفاصيل المهمة (P4-أ، PRD س5.2 بند 3): قيم `?tab=` المسموحة وروابط العودة إلى تبويب بعينه.

`tab` يأتي من الطلب فهو غير موثوق: يُقبل من قائمة بيضاء تحدّها صلاحيات الدور في `engagement_detail`.
"""
from django.urls import reverse


def tab_url(pk, tab):
    """رابط تفاصيل المهمة عند تبويب (يحمل بادئة اللغة الحالية عبر reverse)."""
    return f"{reverse('engagements:engagement_detail', args=[pk])}?tab={tab}"
