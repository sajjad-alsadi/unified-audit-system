"""اسم الملف في المهمة وورقة العمل والرد: لاحقته معزولة بمرشّح `file_name` (المهمة 8ب)، وHTML فيه مهرَّب، والتنزيل يعمل، بالعربية والإنكليزية."""
import shutil
import tempfile

from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from apps.engagements.models import WorkProgram, WorkProgramProcedure
from apps.responses.models import ResponseAttachment
from apps.workpapers.models import EvidenceFile, Workpaper

from tests.test_response_attachments import ResponseAttachmentSetup
from tests.test_responses_views import _login

# .xlsx بلا زر معاينة، فالاسم المعزول لا يأتي إلا من رابط الملف أو خليته.
NAME = "كشف 2026.xlsx"
ISOLATED = '<bdi>كشف <bdi dir="ltr">2026.xlsx</bdi></bdi>'
HTML_NAME = "<img src=x> 2026.xlsx"
HTML_ISOLATED = '<bdi>&lt;<bdi dir="ltr">img src=x&gt; 2026.xlsx</bdi></bdi>'
BODY = b"demo content"


class FileNameDisplayTests(ResponseAttachmentSetup):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp(prefix="file-name-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.response_obj = self._submitted()
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء")
        self.workpaper = Workpaper.objects.create(
            procedure=procedure, title_ar="ورقة", title_en="Workpaper", prepared_by=self.auditor, created_by=self.auditor,
        )
        self.evidence, self.attachments = [], []
        for index, name in enumerate((NAME, HTML_NAME)):
            evidence = EvidenceFile(
                workpaper=self.workpaper, original_filename=name, content_type="application/octet-stream",
                size_bytes=len(BODY), sha256="a" * 64, pan_attestation=True, uploaded_by=self.auditor,
            )
            evidence.file.save(f"evidence-{index}.xlsx", ContentFile(BODY))
            attachment = ResponseAttachment(
                response=self.response_obj, original_name=name, content_type="application/octet-stream",
                size_bytes=len(BODY), sha256="b" * 64, uploaded_by=self.auditee,
            )
            attachment.file.save(f"attachment-{index}.xlsx", ContentFile(BODY))
            self.evidence.append(evidence)
            self.attachments.append(attachment)
        _login(self.client, "chief")

    def _evidence_links(self):
        return [reverse("workpapers:evidence_download", args=[self.workpaper.pk, item.pk]) for item in self.evidence]

    def _attachment_links(self):
        return [reverse("responses:attachment_download", args=[item.pk]) for item in self.attachments]

    def _check_screen(self, view, args, query, links):
        for language in ("ar", "en"):
            with self.subTest(language=language, query=query):
                with translation.override(language):
                    url = reverse(view, args=args) + query
                    hrefs = links()
                response = self.client.get(url)
                self.assertContains(response, ISOLATED)
                self.assertContains(response, HTML_ISOLATED)
                self.assertNotContains(response, "<img src=x")
                for href in hrefs:
                    self.assertContains(response, f'href="{href}"')
                    download = self.client.get(href)
                    self.assertEqual(download.status_code, 200)
                    self.assertEqual(b"".join(download.streaming_content), BODY)

    def test_engagement_workpaper_evidence(self):
        self._check_screen("engagements:engagement_detail", [self.engagement.pk], "?tab=evidence&src=workpapers", self._evidence_links)

    def test_engagement_response_attachments(self):
        self._check_screen("engagements:engagement_detail", [self.engagement.pk], "?tab=evidence&src=responses", self._attachment_links)

    def test_workpaper_evidence(self):
        self._check_screen("workpapers:workpaper_detail", [self.workpaper.pk], "", self._evidence_links)

    def test_response_attachments(self):
        self._check_screen("responses:response_detail", [self.response_obj.pk], "", self._attachment_links)
