"""حذف ما كُتب على التخزين وتراجع صفه: ملف كل صف رسمي جديد يُكتب قبل ثبات معاملته."""
from contextlib import contextmanager
from contextvars import ContextVar

from django.core.files.storage import default_storage
from django.db import OperationalError, transaction


class _WrittenNames(list):
    """أسماء الملفات المكتوبة، ومعها اتصال القاعدة الذي كُتبت صفوفها به."""

    connection = None


class StoredFileGuard:
    """حارس ملفات نموذج واحد حقل ملفه `file`؛ يُنشأ مرة في الوحدة التي تكتبها."""

    def __init__(self, model, logger):
        self.model, self.logger = model, logger
        # أسماء ما كُتب داخل أقرب `discard_on_failure`؛ None خارجه
        self._written = ContextVar(f"written_files_{model._meta.label_lower}", default=None)

    @property
    def is_active(self) -> bool:
        return self._written.get() is not None

    def save(self, name, content) -> str:
        """يكتب الملف ويعيد اسمه المخزَّن. يُستدعى داخل `discard_on_failure` وحده."""
        written = self._written.get()
        if written is None:
            raise RuntimeError("stored files must be written inside discard_on_failure()")
        # يُسجَّل الاسم قبل الكتابة، فيُزال أيضاً ملف انقطعت كتابته
        written.connection = transaction.get_connection().connection
        written.append(name)
        written[-1] = default_storage.save(name, content)
        return written[-1]

    @contextmanager
    def discard_on_failure(self):
        """يحذف ما كُتب داخله وتراجع صفه إن فشل ما بداخله، ثم يعيد رفع الخطأ نفسه.

        الخطأ لا يعني التراجع: خطاف `on_commit` يعمل بعد COMMIT وقبل الخروج من المعاملة، فإن رفع خطأً مرّ من هنا
        والصفوف محفوظة. لذلك يُسأل الجدول عن كل ملف، وما لم تُعرف نتيجته يبقى: الملف اليتيم يُنظَّف، والمفقود لا يُستعاد.
        وأسماء السياق المتداخل الباقية تنتقل إلى الخارجي، فإن تراجعت معاملته حُذفت معها.

        يوضع خارج `transaction.atomic` التي تحفظ الملفات. ولا يغطي قتل العملية (SIGKILL) أو انقطاع الخادم بين
        الكتابة وCOMMIT: يبقى ملف يتيم بلا صف، كما في رفع الأدلة.
        """
        outer = self._written.get()
        names = _WrittenNames()
        token = self._written.set(names)
        try:
            yield names
        except BaseException:  # ومنه SystemExit عند مهلة العامل
            self._discard_rolled_back(names)
            raise
        finally:
            self._written.reset(token)
            if outer is not None:
                outer.extend(names)
                outer.connection = outer.connection or names.connection

    def _discard_rolled_back(self, names):
        """يحذف ما لا صف له ويُخرجه من القائمة، ولا يرفع خطأً يحجب الأصلي. الأسماء بلا بيانات فتصلح للسجل."""
        if not names:
            return
        try:
            # انقطاع الاتصال أثناء COMMIT: يعيد Django الاتصال، وقد لا يرى الاتصال الجديد الصف بعد
            if transaction.get_connection().connection is not names.connection:
                raise OperationalError("connection lost: the commit outcome is unknown")
            saved = set(self.model.objects.filter(file__in=names).values_list("file", flat=True))
        except Exception:
            self.logger.exception("stored files: outcome unknown, files kept: %s", names)
            return
        for name in [name for name in names if name not in saved]:
            try:
                default_storage.delete(name)
            except Exception:
                self.logger.exception("stored files: failed to delete uncommitted file %s", name)
            else:
                names.remove(name)
