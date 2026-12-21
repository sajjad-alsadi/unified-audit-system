"""سياسة Content-Security-Policy على كل استجابة، مع hash للسكربت المضمّن الوحيد ونمط htmx المضمّن (م-08)."""
import base64
import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

from django.urls import reverse

from tests.base import BaseUserTestCase

ROOT = Path(__file__).resolve().parent.parent


def _sha(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


def _directives(header):
    return {part.split()[0]: part.split()[1:] for part in (p.strip() for p in header.split(";")) if part}



class _InlineScriptCollector(HTMLParser):
    """يجمع نص كل <script> بلا src بمحلّل HTML لا بتعبير نمطي (تنبيه CodeQL)."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.bodies = []
        self._current = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and not any(name == "src" for name, _value in attrs):
            self._current = []

    def handle_data(self, data):
        if self._current is not None:
            self._current.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._current is not None:
            self.bodies.append("".join(self._current))
            self._current = None


def _inline_scripts(source):
    collector = _InlineScriptCollector()
    collector.feed(source)
    collector.close()
    return collector.bodies

class CspHeaderTests(BaseUserTestCase):
    def _policy(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertIn("Content-Security-Policy", response.headers)
        return _directives(response.headers["Content-Security-Policy"])

    def test_restrictive_defaults(self):
        policy = self._policy()
        self.assertEqual(policy["default-src"], ["'self'"])
        self.assertEqual(policy["frame-ancestors"], ["'none'"])
        self.assertEqual(policy["object-src"], ["'none'"])
        self.assertNotIn("'unsafe-inline'", policy["script-src"])
        self.assertNotIn("'unsafe-eval'", policy["script-src"])
        self.assertNotIn("'unsafe-inline'", policy["style-src"])

    def test_every_inline_script_in_templates_is_hashed(self):
        allowed = self._policy()["script-src"]
        found = 0
        for path in list((ROOT / "templates").rglob("*.html")):
            for body in _inline_scripts(path.read_text(encoding="utf-8")):
                if "{%" in body or "{{" in body:
                    self.fail(f"{path}: inline script with template tags cannot be hashed")
                self.assertIn(_sha(body), allowed, path)
                found += 1
        self.assertGreater(found, 0)

    def test_htmx_indicator_style_is_hashed(self):
        source = (ROOT / "static" / "vendor" / "htmx.min.js").read_text(encoding="utf-8")
        match = re.search(r'"<style>(.*?)</style>"', source, re.S)
        self.assertIsNotNone(match)
        style = re.sub(r'"\+\w+\.config\.indicatorClass\+"', "htmx-indicator", match.group(1))
        style = re.sub(r'"\+\w+\.config\.requestClass\+"', "htmx-request", style)
        self.assertIn(_sha(style), self._policy()["style-src"])

    def test_view_specific_policy_is_not_overridden(self):
        from django.http import HttpResponse
        from django.test import RequestFactory

        from apps.accounts.middleware import ContentSecurityPolicyMiddleware

        def view(request):
            response = HttpResponse("x")
            response["Content-Security-Policy"] = "default-src 'none'"
            return response

        response = ContentSecurityPolicyMiddleware(view)(RequestFactory().get("/"))
        self.assertEqual(response["Content-Security-Policy"], "default-src 'none'")
