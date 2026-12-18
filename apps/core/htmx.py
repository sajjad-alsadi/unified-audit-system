"""مساعدات HTMX للعروض."""


def is_partial_request(request):
    """طلب جزء من الصفحة (مرشح أو ترقيم نتائج) يريد HTML الجزء وحده.

    التنقل المعزَّز (`hx-boost`) يرسل `HX-Request` أيضاً لكنه يريد الصفحة كاملة (ويلتقط العميل `#main` منها)،
    ويتميّز بالترويسة `HX-Boosted`.
    """
    headers = request.headers
    return bool(headers.get("HX-Request")) and not headers.get("HX-Boosted")
