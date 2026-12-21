"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

ن-42: واجهات الإتلاف لا تعرض نص الاستثناء، وقوائمها مرقّمة، وزر الإتلاف يطلب تأكيداً.
"""

from unittest import mock

from django.urls import reverse

from apps.retention import destruction

from tests.test_retention_destruction import DestructionSetup, _login


class RetentionViewsHardeningTests(DestructionSetup):
    """ن-42: لا يُعرض نص الاستثناء الداخلي، والقوائم مرقّمة، وزر الإتلاف يطلب تأكيداً."""

    def test_unexpected_error_text_is_not_shown_to_user(self):
        engagement = self.make_old_completed_engagement()
        _login(self.client, self.auditor)
        with mock.patch.object(
            destruction, "create_batch_request", side_effect=RuntimeError("relation secret_table does not exist")
        ):
            response = self.client.post(
                reverse("retention:request_create", args=[engagement.engagement_number]), follow=True
            )
        self.assertNotContains(response, "secret_table")
        self.assertEqual(response.status_code, 200)

    def test_validation_message_is_still_shown(self):
        engagement = self.make_old_completed_engagement()
        destruction.create_batch_request(engagement, self.auditor)
        _login(self.client, self.supervisor)
        response = self.client.post(
            reverse("retention:request_create", args=[engagement.engagement_number]), follow=True
        )
        self.assertContains(response, "توجد معالجة إتلاف جارية لهذه المهمة.")

    def test_requests_and_records_are_paginated(self):
        _login(self.client, self.auditor)
        for name in ("retention:requests", "retention:records"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200)
            self.assertIn("page_obj", response.context, name)

    def test_execute_button_asks_for_confirmation(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        _login(self.client, self.supervisor)
        response = self.client.get(reverse("retention:requests"))
        execute_url = reverse("retention:request_execute", args=[request.pk])
        content = response.content.decode()
        start = content.index(execute_url)
        form_start = content.rfind("<form", 0, start)
        form_end = content.index("</form>", start)
        self.assertIn("data-confirm", content[form_start:form_end])
