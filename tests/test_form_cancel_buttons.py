"""حارس ازدواج زر الإلغاء في النماذج.

يفشل الاختبار عند أي قالب يحوي أكثر من رابط إلغاء واحد (`<a>` نصه «إلغاء»):
ازدواج الزر بنفس الوجهة شوشة بصرية ولا معنى تفاعلياً له (ناتج تدقيق الواجهة).
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
CANCEL_ANCHOR = re.compile(r">\s*\{%\s*translate\s+[\"']إلغاء[\"']\s*%\}\s*</a>")


def template_files():
    files = list((ROOT / "templates").rglob("*.html"))
    files += [p for p in (ROOT / "apps").rglob("*.html")]
    return sorted(files)


class CancelButtonDuplicationTests(SimpleTestCase):
    def test_no_duplicate_cancel_anchors(self):
        duplicated = {}
        for path in template_files():
            text = path.read_text(encoding="utf-8")
            count = len(CANCEL_ANCHOR.findall(text))
            if count > 1:
                duplicated[path.relative_to(ROOT).as_posix()] = count
        self.assertEqual(duplicated, {})
