"""حاجز G4: تدقيق متصفح لكل صفحة في مصفوفة التغطية (ratchet).

لكل (نمط عرض × صفحة) يُشغَّل فاحص الصفحة بأعلى دور يراها. النتائج تُقارَن بخط الأساس
tests/ui_browser_baseline.json: لا زيادة في المخالفات، والنقصان يُحدَّث:
    UPDATE_UI_BROWSER_BASELINE=1 python manage.py test tests.ui.browser.test_matrix
"""
import json
import os
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import override_settings

from tests.ui.browser.audit import audit_counts, run_audit
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie
from tests.ui.fixtures import build_demo_dataset
from tests.ui.matrix import ROLE_ORDER, matrix_plan

BASELINE = Path(__file__).resolve().parents[2] / "ui_browser_baseline.json"
FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])

VARIANTS = {
    "desktop-ar": dict(width=1440, height=900, locale="ar", dark=False, mobile=False, axe=True),
    "mobile-ar": dict(width=390, height=800, locale="ar", dark=False, mobile=True, axe=True),
    "desktop-en": dict(width=1440, height=900, locale="en", dark=False, mobile=False, axe=False),
    "desktop-dark": dict(width=1440, height=900, locale="ar", dark=True, mobile=False, axe=True),
}
ANON_PAGES = {"accounts:login": "/login/", "accounts:forgot_password": "/password/forgot/", "accounts:password_reset": "/password/reset/invalid-token/"}


@FAST_HASHER
class CoverageMatrixTests(BrowserTestCase):
    def setUp(self):
        self.d = build_demo_dataset()
        users = get_user_model().objects
        self.cookies = {name: session_cookie(users.get(username=name), self.live_server_url) for name in ROLE_ORDER}
        self.items = [(item.key, item.route_key, item.path) for item in matrix_plan(self.d)]
        self.items += [(f"{k}#0", k, path) for k, path in ANON_PAGES.items()]
        only = os.environ.get("UI_MATRIX_ONLY")  # للتشخيص فقط: مفاتيح مفصولة بفواصل
        if only:
            self.items = [i for i in self.items if any(i[1].startswith(p) for p in only.split(","))]

    def _open(self, page, base, path, variant):
        prefix = "/en" if VARIANTS[variant]["locale"] == "en" else ""
        response = page.goto(f"{base}{prefix}{path}", wait_until="networkidle")
        page.evaluate("document.fonts.ready.then(() => true)")
        page.wait_for_timeout(150)
        return response.status if response else 0

    def _run_variant(self, variant, roles):
        cfg = VARIANTS[variant]
        contexts, pages, errors = {}, {}, {}

        def page_for(role):
            if role not in pages:
                cookies = [self.cookies[role]] if role in self.cookies else None
                ctx = self.new_context(width=cfg["width"], height=cfg["height"], locale=cfg["locale"], dark=cfg["dark"], cookies=cookies)
                contexts[role] = ctx
                pg = ctx.new_page()
                errors[role] = []
                pg.on("pageerror", lambda e, r=role: errors[r].append(f"pageerror:{str(e)[:80]}"))
                pg.on("console", lambda m, r=role: errors[r].append(f"console:{m.text[:80]}") if m.type == "error" and "Failed to load resource" not in m.text else None)
                pages[role] = pg
            return pages[role]

        results = {}
        for key, route_key, path in self.items:
            if key in roles:
                role_choices = [roles[key]]
            elif route_key in ANON_PAGES:
                role_choices = ["anonymous"]
            else:
                role_choices = list(ROLE_ORDER)
            outcome, statuses = None, []
            for role in role_choices:
                pg = page_for(role)
                errors[role].clear()
                status = self._open(pg, self.live_server_url, path, variant)
                if status == 200:
                    roles[key] = role
                    result = run_audit(pg, mobile=cfg["mobile"], axe=cfg["axe"])
                    counts = audit_counts(result)
                    if os.environ.get("UI_MATRIX_VERBOSE"):
                        for check, items in result.checks.items():
                            if not check.startswith("axe:") or os.environ["UI_MATRIX_VERBOSE"] == "axe":
                                print(f"    - {check}: {items[:3]}", flush=True)
                    if errors[role]:
                        counts["js_error"] = len(errors[role])
                    outcome = {"role": role, "checks": counts}
                    break
                statuses.append(status)
                outcome = {"status": max(statuses)}  # الأسوأ بين الأدوار (500 يغلب 403) كي لا يُخفى خطأ خادم
            if os.environ.get("UI_MATRIX_VERBOSE") and outcome and "checks" in outcome:
                print(f"\n[{variant}] {key} ({outcome['role']})", {c: n for c, n in outcome["checks"].items()}, flush=True)
            results[key] = outcome
        return results

    def test_coverage_matrix_against_baseline(self):
        roles, current = {}, {}
        variants = os.environ.get("UI_MATRIX_VARIANTS", "").split(",") if os.environ.get("UI_MATRIX_VARIANTS") else list(VARIANTS)
        for variant in variants:
            current[variant] = self._run_variant(variant, roles)
        if os.environ.get("UI_MATRIX_ONLY") or os.environ.get("UI_MATRIX_VARIANTS"):
            return  # تشخيص جزئي: لا مقارنة ولا كتابة للخط الأساس
        if os.environ.get("UPDATE_UI_BROWSER_BASELINE"):
            BASELINE.write_text(json.dumps(current, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            return
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        worse, better = [], []
        for variant in current.keys() | base.keys():
            cur, old = current.get(variant, {}), base.get(variant, {})
            for key in cur.keys() | old.keys():
                c, o = cur.get(key), old.get(key)
                if c is None or o is None:
                    (worse if o is None else better).append(f"{variant} {key}: {'صفحة جديدة غير مسجَّلة في الخط الأساس' if o is None else 'صفحة لم تعد في المصفوفة'}")
                    continue
                if ("status" in c) != ("status" in o):
                    (worse if "status" in c else better).append(f"{variant} {key}: {'أصبحت غير متاحة' if 'status' in c else 'صارت متاحة'} ({o.get('status', 200)} → {c.get('status', 200)})")
                    continue
                if "status" in c:
                    continue
                for check in c["checks"].keys() | o["checks"].keys():
                    a, b = c["checks"].get(check, 0), o["checks"].get(check, 0)
                    if a > b:
                        worse.append(f"{variant} {key} {check}: {b} ← {a}")
                    elif a < b:
                        better.append(f"{variant} {key} {check}: {b} → {a}")
        self.assertFalse(worse, "مخالفات واجهة جديدة في مصفوفة التغطية (tasks/plan-ui-reimagine.md §1.3):\n" + "\n".join(sorted(worse)))
        self.assertFalse(better, "انخفضت المخالفات؛ حدّث الخط الأساس بتشغيل UPDATE_UI_BROWSER_BASELINE=1:\n" + "\n".join(sorted(better)))
