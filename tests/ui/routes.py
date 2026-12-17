"""منطق سجل المسارات (G3): تعداد مسارات المشروع وتدقيقها مقابل التصنيف الصريح."""
from dataclasses import dataclass, field

from django.urls import get_resolver
from django.urls.resolvers import URLResolver

# page: صفحة تُعرض بالمتصفح بعد الدخول · auth_page: صفحة ضمن مسار الدخول/الإعداد الأول
# download: ملف يُنزَّل · data: استجابة JSON لا صفحة · debug: صفحة مطوّرين بوضع DEBUG فقط
VALID_KINDS = frozenset({"page", "auth_page", "download", "data", "debug"})
SKIPPED_NAMESPACES = frozenset({"admin"})  # django-admin (DEBUG فقط) خارج نطاق واجهة التطبيق


@dataclass(frozen=True)
class Route:
    key: str  # "namespace:name"
    pattern: str
    post_only: bool


@dataclass
class RegistryAudit:
    unclassified: list = field(default_factory=list)
    stale: list = field(default_factory=list)
    invalid_kind: list = field(default_factory=list)
    inconsistent: list = field(default_factory=list)

    @property
    def ok(self):
        return not (self.unclassified or self.stale or self.invalid_kind or self.inconsistent)


def _is_post_only(callback):
    """يكشف `require_POST`/`require_http_methods(["POST"])` عبر سلسلة __wrapped__."""
    func, depth = callback, 0
    while func is not None and depth < 10:
        names = getattr(getattr(func, "__code__", None), "co_freevars", ())
        cells = getattr(func, "__closure__", None) or ()
        for name, cell in zip(names, cells):
            if name == "request_method_list":
                return list(cell.cell_contents) == ["POST"]
        func, depth = getattr(func, "__wrapped__", None), depth + 1
    return False


def collect_routes():
    routes = []

    def walk(patterns, prefix="", namespace=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                inner = namespace
                if p.namespace:
                    inner = f"{namespace}:{p.namespace}" if namespace else p.namespace
                walk(p.url_patterns, prefix + str(p.pattern), inner)
                continue
            if not p.name or namespace.split(":")[0] in SKIPPED_NAMESPACES:
                continue
            routes.append(Route(key=f"{namespace}:{p.name}", pattern="/" + prefix + str(p.pattern), post_only=_is_post_only(p.callback)))

    walk(get_resolver().url_patterns)
    return sorted(routes, key=lambda r: r.key)


def audit_registry(routes, kinds):
    result = RegistryAudit()
    by_key = {r.key: r for r in routes}
    for key, route in by_key.items():
        if key not in kinds and not route.post_only:
            result.unclassified.append(key)
    for key, kind in kinds.items():
        if key not in by_key:
            result.stale.append(key)
            continue
        if kind not in VALID_KINDS:
            result.invalid_kind.append(f"{key}={kind}")
        elif by_key[key].post_only:
            result.inconsistent.append(key)
    for name in ("unclassified", "stale", "invalid_kind", "inconsistent"):
        getattr(result, name).sort()
    return result
