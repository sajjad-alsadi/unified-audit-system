"""ترقيم صفحات القوائم. الاستخدام: page, querystring = paginate(request, queryset)."""
from django.core.paginator import Paginator

PAGE_SIZE = 25


def paginate(request, items, page_size=PAGE_SIZE):
    """يرجّع (page_obj, querystring) مع حذف معامل page من سلسلة الاستعلام."""
    params = request.GET.copy()
    params.pop("page", None)
    page = Paginator(items, page_size).get_page(request.GET.get("page"))
    return page, params.urlencode()
