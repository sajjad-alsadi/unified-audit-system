"""كل حقل تاريخ في النماذج يحمل التقويم الموحّد، فلا تُفتح نافذة بحقل تاريخ مختلف عن غيره."""
import importlib
import pkgutil

from django import forms
from django.test import SimpleTestCase

import apps
from apps.core.widgets import UasDateInput


class DateFieldTests(SimpleTestCase):
    def test_every_date_field_uses_the_shared_widget(self):
        seen = 0
        for module in pkgutil.walk_packages(apps.__path__, "apps."):
            if ".migrations" in module.name or ".management" in module.name:
                continue
            for item in vars(importlib.import_module(module.name)).values():
                if not (isinstance(item, type) and issubclass(item, forms.BaseForm) and item.__module__ == module.name):
                    continue
                for name, field in getattr(item, "base_fields", {}).items():
                    if type(field) is forms.DateField:
                        seen += 1
                        with self.subTest(form=item.__name__, field=name):
                            self.assertIsInstance(field.widget, UasDateInput)
        self.assertGreater(seen, 5)
