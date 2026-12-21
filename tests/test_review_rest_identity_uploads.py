"""ن-44: الملفات المرفوعة (الأدلة) لا تُقرأ لكل مستخدمي الخادم."""
import os
import shutil
import stat
import tempfile

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase


class UploadPermissionTests(SimpleTestCase):
    def test_uploaded_files_are_not_world_readable(self):
        self.assertEqual(settings.FILE_UPLOAD_PERMISSIONS, 0o640)
        root = tempfile.mkdtemp(prefix="perm-test-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        storage = FileSystemStorage(location=root)
        name = storage.save("evidence/a.txt", ContentFile(b"x"))
        mode = stat.S_IMODE(os.stat(storage.path(name)).st_mode)
        self.assertEqual(mode & 0o007, 0)
