"""سياسة الإصدار الصارمة (docs/release-policy.md).

كل تغيير يصل إلى المنتَج يرفع `APP_VERSION` (SemVer) ويُسجَّل في CHANGELOG بقسم مرقّم؛ ويفرضه CI.

    python scripts/release_policy.py check                     # حالة المستودع (الإصدار ↔ CHANGELOG)
    python scripts/release_policy.py bump-check --base origin/main   # مقارنة الفرع بقاعدته (CI على PR)
"""
import argparse
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
VERSION_LINE = re.compile(r'^APP_VERSION\s*=\s*"([^"]*)"\s*$', re.M)
HEADING = re.compile(r"^## \[(?P<v>[^\]]+)\](?:\s*[—-]\s*(?P<d>\S+))?\s*$", re.M)

# مسارات لا تصل إلى المنتَج: تغييرها وحدها لا يوجب رفع الإصدار.
NON_SHIPPING_PREFIXES = ("docs/", "tasks/", "tests/", "mockups/", "design-system/", ".github/", "auditee-response/", "findings/", "workpapers/")
NON_SHIPPING_FILES = {"README.md", "DESIGN.md", "PRODUCT.md", "CONSTRAINTS.md", "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "CHANGELOG.md",
                      "requirements-dev.in", "requirements-dev.txt", "mypy.ini", ".gitignore", ".dockerignore"}


def parse_semver(text):
    m = SEMVER.match(text or "")
    if not m:
        raise ValueError(f"إصدار غير صالح (المطلوب MAJOR.MINOR.PATCH بلا أصفار بادئة): {text!r}")
    return tuple(int(x) for x in m.groups())


def read_version(settings_source):
    m = VERSION_LINE.search(settings_source)
    if not m:
        raise ValueError("لم يوجد APP_VERSION في config/settings.py")
    return m.group(1)


LEGACY = re.compile(r"^\d{4}-\d{2}-\d{2}$")  # أقسام تاريخية سابقة لسياسة الإصدار: `## [2026-12-03] — …`


def changelog_versions(text):
    """[(الإصدار، التاريخ)] بترتيب ظهورها في الملف، دون الأقسام التاريخية المعنونة بتاريخ."""
    return [(m.group("v"), m.group("d")) for m in HEADING.finditer(text) if not LEGACY.match(m.group("v").strip())]


def _top_section_body(text):
    matches = [m for m in HEADING.finditer(text) if not LEGACY.match(m.group("v").strip())]
    if not matches:
        return ""
    end = matches[1].start() if len(matches) > 1 else len(text)
    return text[matches[0].end():end].strip()


def check_changelog(version, text):
    errors = []
    entries = changelog_versions(text)
    if not entries:
        return ["CHANGELOG بلا أي قسم مرقّم `## [x.y.z] — YYYY-MM-DD`"]
    if any(v.strip() == "غير منشور" for v, _d in entries):
        errors.append("قسم «[غير منشور]» غير مسموح: كل تغيير يُسجَّل تحت إصداره المرقّم")
        entries = [(v, d) for v, d in entries if v.strip() != "غير منشور"]
        if not entries:
            return errors
    parsed = []
    for v, d in entries:
        try:
            parsed.append(parse_semver(v))
        except ValueError as exc:
            errors.append(str(exc))
            continue
        try:
            date.fromisoformat(d or "")
        except ValueError:
            errors.append(f"تاريخ غير صالح للإصدار {v}: {d!r} (المطلوب YYYY-MM-DD)")
    if any(a <= b for a, b in zip(parsed, parsed[1:])):
        errors.append("إصدارات CHANGELOG يجب أن تتناقص بصرامة من الأحدث إلى الأقدم بلا تكرار")
    if entries[0][0] != version:
        errors.append(f"أول قسم في CHANGELOG هو [{entries[0][0]}] لا الإصدار الحالي [{version}]")
    elif not _top_section_body(text):
        errors.append(f"قسم الإصدار [{version}] في CHANGELOG فارغ")
    return errors


def _is_shipping(path):
    if path in NON_SHIPPING_FILES:
        return False
    return not path.startswith(NON_SHIPPING_PREFIXES)


def check_bump(base_version, head_version, changed_files):
    """يقارن إصدار الفرع بقاعدته بحسب الملفات المتغيّرة؛ يعيد قائمة أخطاء (فارغة = سليم)."""
    errors = []
    base, head = parse_semver(base_version), parse_semver(head_version)
    shipping = [f for f in changed_files if _is_shipping(f)]
    if not shipping:
        return errors  # توثيق/اختبارات/CI فقط
    if head <= base:
        errors.append(f"تغييرات تصل إلى المنتَج ({shipping[0]}…) دون رفع APP_VERSION: {base_version} ← {head_version}")
        return errors
    if "CHANGELOG.md" not in changed_files:
        errors.append("رُفع الإصدار دون قسم جديد في CHANGELOG.md")
    if any(re.search(r"/migrations/\d+_[^/]*\.py$", f) for f in changed_files) and (head[0], head[1]) == (base[0], base[1]):
        errors.append("ترحيل جديد (تغيير مخطط) يستلزم رفع MINOR على الأقل، لا PATCH")
    return errors


def check_repo(root=ROOT):
    root = Path(root)
    version = read_version((root / "config/settings.py").read_text(encoding="utf-8"))
    try:
        parse_semver(version)
    except ValueError as exc:
        return [str(exc)]
    return check_changelog(version, (root / "CHANGELOG.md").read_text(encoding="utf-8"))


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def bump_check(base_ref):
    base_version = read_version(_git("show", f"{base_ref}:config/settings.py"))
    head_version = read_version((ROOT / "config/settings.py").read_text(encoding="utf-8"))
    files = [f for f in _git("diff", "--name-only", f"{base_ref}...HEAD").splitlines() if f]
    errors = check_bump(base_version, head_version, files)
    if not errors:
        errors = check_repo(ROOT) if any(_is_shipping(f) for f in files) else []
    return base_version, head_version, files, errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    bump = sub.add_parser("bump-check")
    bump.add_argument("--base", required=True, help="مرجع القاعدة، مثل origin/main")
    args = parser.parse_args(argv)
    if args.cmd == "check":
        errors = check_repo()
        print("سياسة الإصدار: سليمة" if not errors else "\n".join(f"✗ {e}" for e in errors))
        return 1 if errors else 0
    base_v, head_v, files, errors = bump_check(args.base)
    print(f"الإصدار: {base_v} ← {head_v} ({len(files)} ملفاً متغيّراً)")
    for e in errors:
        print(f"✗ {e}")
    if not errors:
        print("✓ سياسة الإصدار مستوفاة")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
