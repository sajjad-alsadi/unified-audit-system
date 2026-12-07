"""فرز موحَّد للقوائم وفق معاملي sort/dir مع قائمة حقول مسموحة."""

ALLOWED_DIRECTIONS = {"asc", "desc"}


def apply_sort(request, queryset, allowed, default):
    """يرتِّب queryset وفق ?sort=&dir= إذا كان الحقل ضمن allowed (خريطة اسم→حقل)، وإلا يطبّق default."""
    sort = request.GET.get("sort")
    if sort not in allowed:
        return queryset.order_by(*default)
    direction = request.GET.get("dir")
    if direction not in ALLOWED_DIRECTIONS:
        direction = "asc"
    return queryset.order_by(f"-{allowed[sort]}" if direction == "desc" else allowed[sort])
