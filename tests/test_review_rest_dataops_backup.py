"""إصلاحات المراجعة (الجولة الباقية) — محور dataops: النسخ الاحتياطي.

م-31: لا محتوى نصياً واضحاً على القرص، وتعطيل التشفير فشل لا نسخة «ناجحة» غير مشفرة.
م-32: عبارات المرور من ملفات مقيّدة لا من crontab، ومفتاح مستقل للقاعدة وآخر للأدلة، وتشفير مصادَق عليه
(OpenPGP مع MDC) يكشف أي تعديل عند الاستعادة (POL-IS06، PRD 8.1).

الاختبارات الوظيفية تشغّل السكربت فعلياً مع بديل لأمر docker يخرج بيانات اصطناعية.
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest

from django.test import SimpleTestCase

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP = os.path.join(REPO_ROOT, "scripts", "backup.sh")
RESTORE = os.path.join(REPO_ROOT, "scripts", "restore_test.sh")
DUMP_MARKER = "CREATE TABLE synthetic_marker_table"
MEDIA_MARKER = "synthetic evidence content"

FAKE_DOCKER = r"""#!/usr/bin/env bash
# بديل اختباري لأمر docker: يحاكي docker compose exec لحاويتي db وweb فقط.
args="$*"
case "$args" in
  *"pg_dump"*) printf '%s\n' "__DUMP__" ;;
  *"test -d /app/media"*) exit 0 ;;
  *"tar -C /app -cf - media"*)
    d="$(mktemp -d)"; mkdir -p "$d/media"; printf '%s\n' "__MEDIA__" > "$d/media/evidence.txt"
    tar -C "$d" -cf - media; rm -rf "$d" ;;
  *"record_ops_status"*) exit 0 ;;
  *) exit 0 ;;
esac
"""


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class BackupScriptStaticTests(SimpleTestCase):
    def setUp(self):
        self.script = _read(BACKUP)

    def test_uses_pipefail_in_bash(self):
        self.assertTrue(self.script.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", self.script)

    def test_no_plaintext_intermediate_files(self):
        self.assertNotIn(".sql.part", self.script)
        self.assertNotIn(".media.part", self.script)
        self.assertNotIn('gzip -c "$', self.script)

    def test_passphrase_comes_from_key_files_not_environment(self):
        self.assertIn("--passphrase-file", self.script)
        self.assertIn("BACKUP_DB_KEY_FILE", self.script)
        self.assertIn("BACKUP_MEDIA_KEY_FILE", self.script)
        self.assertNotIn("env:BACKUP_PASSPHRASE", self.script)

    def test_deployment_docs_do_not_put_passphrase_in_crontab(self):
        docs = _read(os.path.join(REPO_ROOT, "docs", "deployment.md"))
        self.assertNotIn("BACKUP_PASSPHRASE='", docs)
        self.assertIn("BACKUP_DB_KEY_FILE", docs)
        self.assertIn("BACKUP_MEDIA_KEY_FILE", docs)


@unittest.skipUnless(shutil.which("bash") and shutil.which("gpg"), "bash/gpg غير متاحين")
class BackupScriptBehaviourTests(SimpleTestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="uas-backup-test-")
        self.addCleanup(shutil.rmtree, self.work, True)
        self.bin = os.path.join(self.work, "bin")
        os.mkdir(self.bin)
        fake = os.path.join(self.bin, "docker")
        with open(fake, "w", encoding="utf-8") as handle:
            handle.write(FAKE_DOCKER.replace("__DUMP__", DUMP_MARKER).replace("__MEDIA__", MEDIA_MARKER))
        os.chmod(fake, 0o755)
        self.backups = os.path.join(self.work, "backups")
        self.db_key = self._key("db.key", "db-passphrase-synthetic-0001")
        self.media_key = self._key("media.key", "media-passphrase-synthetic-0002")

    def _key(self, name, content, mode=0o600):
        path = os.path.join(self.work, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(path, mode)
        return path

    def _run(self, **extra):
        env = {
            "PATH": f"{self.bin}:{os.environ.get('PATH', '')}",
            "HOME": self.work,
            "TMPDIR": self.work,
            "BACKUP_DIR": self.backups,
            "COMPOSE_FILE": os.path.join(self.work, "docker-compose.yml"),
            "BACKUP_DB_KEY_FILE": self.db_key,
            "BACKUP_MEDIA_KEY_FILE": self.media_key,
        }
        env.update(extra)
        return subprocess.run(["bash", BACKUP], env=env, capture_output=True, text=True, timeout=120)

    def _decrypt(self, path, key):
        home = tempfile.mkdtemp(dir=self.work)
        return subprocess.run(
            ["gpg", "--homedir", home, "--batch", "--quiet", "--pinentry-mode", "loopback",
             "--passphrase-file", key, "--decrypt", path],
            capture_output=True, timeout=60,
        )

    def _artifacts(self):
        return sorted(os.listdir(self.backups)) if os.path.isdir(self.backups) else []

    def test_backup_writes_only_authenticated_ciphertext(self):
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        names = self._artifacts()
        self.assertEqual(len(names), 3, names)
        self.assertTrue(any(n.endswith(".sql.gz.gpg") for n in names))
        self.assertTrue(any(n.endswith(".media.tar.gz.gpg") for n in names))
        self.assertTrue(any(n.endswith(".sha256") for n in names))
        for name in names:
            path = os.path.join(self.backups, name)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o077, 0, name)
            raw = open(path, "rb").read()
            self.assertNotIn(DUMP_MARKER.encode(), raw)
            self.assertNotIn(MEDIA_MARKER.encode(), raw)
        db_file = os.path.join(self.backups, next(n for n in names if n.endswith(".sql.gz.gpg")))
        media_file = os.path.join(self.backups, next(n for n in names if n.endswith(".media.tar.gz.gpg")))
        decrypted = self._decrypt(db_file, self.db_key)
        self.assertEqual(decrypted.returncode, 0, decrypted.stderr)
        import gzip

        self.assertIn(DUMP_MARKER, gzip.decompress(decrypted.stdout).decode())
        # مفتاح القاعدة لا يفك أرشيف الأدلة (فصل المفاتيح)
        self.assertNotEqual(self._decrypt(media_file, self.db_key).returncode, 0)
        self.assertEqual(self._decrypt(media_file, self.media_key).returncode, 0)

    def test_tampered_ciphertext_is_rejected_on_decrypt(self):
        self.assertEqual(self._run().returncode, 0)
        db_file = os.path.join(self.backups, next(n for n in self._artifacts() if n.endswith(".sql.gz.gpg")))
        data = bytearray(open(db_file, "rb").read())
        data[-5] ^= 0x01
        with open(db_file, "wb") as handle:
            handle.write(bytes(data))
        self.assertNotEqual(self._decrypt(db_file, self.db_key).returncode, 0)

    def test_disabling_encryption_fails(self):
        result = self._run(BACKUP_ENCRYPT="0")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([n for n in self._artifacts() if n.startswith("uas-")], [])

    def test_passphrase_in_environment_is_refused(self):
        result = self._run(BACKUP_PASSPHRASE="from-crontab")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([n for n in self._artifacts() if n.startswith("uas-")], [])

    def test_group_readable_key_file_is_refused(self):
        os.chmod(self.db_key, 0o640)
        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([n for n in self._artifacts() if n.startswith("uas-")], [])

    def test_same_passphrase_for_db_and_media_is_refused(self):
        same = self._key("same.key", "db-passphrase-synthetic-0001")
        result = self._run(BACKUP_MEDIA_KEY_FILE=same)
        self.assertNotEqual(result.returncode, 0)

    def test_dump_failure_leaves_no_backup(self):
        with open(os.path.join(self.bin, "docker"), "w", encoding="utf-8") as handle:
            handle.write('#!/usr/bin/env bash\ncase "$*" in *pg_dump*) echo partial; exit 3;; esac\nexit 0\n')
        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        # لا نسخة نهائية ولا ملف جزئي متبقٍ
        self.assertEqual(self._artifacts(), [])


class RestoreScriptKeyFileTests(SimpleTestCase):
    def test_restore_reads_separate_key_files_for_new_backups(self):
        script = _read(RESTORE)
        self.assertIn("BACKUP_DB_KEY_FILE", script)
        self.assertIn("BACKUP_MEDIA_KEY_FILE", script)
        self.assertIn(".sql.gz.gpg", script)
        self.assertIn(".media.tar.gz.gpg", script)
        self.assertIn("--passphrase-file", script)
