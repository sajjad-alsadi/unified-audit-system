"""نظام أعمدة الجداول (P1-ج، tasks/plan-ui-foundation.md): أصناف col-* على الرؤوس والخلايا، ووسم sort_header يحملها."""
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase


class SortHeaderClassTests(SimpleTestCase):
    def render(self, tpl, path="/x/?page=3&q=a"):
        request = RequestFactory().get(path)
        return Template("{% load ui %}" + tpl).render(Context({"request": request}))

    def test_class_is_added_to_the_header(self):
        html = self.render('{% sort_header "created_at" "التاريخ" cls="col-date" %}')
        self.assertIn('<th scope="col" class="col-date">', html)

    def test_class_is_kept_with_the_active_sort_state(self):
        html = self.render('{% sort_header "created_at" "التاريخ" cls="col-date" %}', "/x/?sort=created_at&dir=asc")
        self.assertIn('class="col-date"', html)
        self.assertIn('aria-sort="ascending"', html)

    def test_without_a_class_the_markup_is_unchanged(self):
        html = self.render('{% sort_header "created_at" "التاريخ" %}')
        self.assertIn('<th scope="col">', html)
        self.assertNotIn("class=", html.split("<a")[0])

    def test_class_is_kept_without_a_request(self):
        html = Template('{% load ui %}{% sort_header "f" "x" cls="col-id" %}').render(Context({}))
        self.assertIn('<th scope="col" class="col-id">x</th>', html)
