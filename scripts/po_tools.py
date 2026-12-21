"""أدوات الترجمة بلا gettext: استخراج النصوص وتوليد ملفات .mo.

الخادم المحجوب جوّياً لا يتوفر فيه GNU gettext، لذا يعتمد المشروع
على هذه البايثون الخالصة لتوليد ملفات الترجمة (po → mo).

الاستخدام:
    python scripts/po_tools.py compile locale/en/LC_MESSAGES/django.po
"""

import json
import struct
import sys
from pathlib import Path


def parse_po(path):
    """يقرأ .po ويعيد قائمة (مفتاح، ترجمة) بمفاتيح ملف .mo مع تجاهل التعليقات.

    msgctxt يُضمَّن في المفتاح بصيغة gettext «السياق\x04النص»، والجمع «المفرد\x00الجمع» وترجماته msgstr[n]
    مفصولة بـ \x00 (ج-08). مدخل جمع ناقص الصيغ أو فارغ يُترك فيعود Django إلى النص الأصلي.
    """
    entries = []
    current = {}
    state = None

    def flush():
        if "id" not in current:
            return
        key = current["id"]
        if "plural" in current:
            forms = current.get("forms", {})
            value = "\x00".join(forms[i] for i in sorted(forms)) if forms and all(forms.values()) else ""
            key += "\x00" + current["plural"]
        else:
            value = current.get("str")
            if value is None:
                return
        if "ctxt" in current:
            key = current["ctxt"] + "\x04" + key
        entries.append((key, value))

    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgctxt "):
            flush()
            current = {"ctxt": _unquote(line[len("msgctxt "):])}
            state = "ctxt"
        elif line.startswith("msgid_plural "):
            current["plural"] = _unquote(line[len("msgid_plural "):])
            state = "plural"
        elif line.startswith("msgid "):
            if state != "ctxt":
                flush()
                current = {}
            current["id"] = _unquote(line[len("msgid "):])
            state = "id"
        elif line.startswith("msgstr["):
            index, _, rest = line[len("msgstr["):].partition("]")
            state = ("form", int(index))
            current.setdefault("forms", {})[state[1]] = _unquote(rest)
        elif line.startswith("msgstr "):
            current["str"] = _unquote(line[len("msgstr "):])
            state = "str"
        elif line.startswith('"') and state:
            value = _unquote(line)
            if isinstance(state, tuple):
                current["forms"][state[1]] += value
            else:
                current[state] = current.get(state, "") + value
    flush()
    return entries


def _unquote(text):
    text = text.strip()
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1]
    return json.loads('"' + text + '"')


def write_mo(entries, dest):
    """يكتب .mo بصيغة GNU gettext الخالصة."""
    catalog = {}
    for msgid, msgstr in entries:
        if msgstr:
            catalog[msgid] = msgstr
    keys = sorted(catalog)
    offsets = []
    ids = b""
    strs = b""
    for key in keys:
        value = catalog[key]
        id_bytes = key.encode("utf-8")
        str_bytes = value.encode("utf-8")
        offsets.append((len(ids), len(id_bytes), len(strs), len(str_bytes)))
        ids += id_bytes + b"\x00"
        strs += str_bytes + b"\x00"
    keystart = 7 * 4 + 16 * len(keys)
    valuestart = keystart + len(ids)
    koffsets = []
    voffsets = []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]
    output = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys), 7 * 4, 7 * 4 + len(keys) * 8, 0, 0)
    output += struct.pack(f"<{len(keys) * 2}i", *koffsets)
    output += struct.pack(f"<{len(keys) * 2}i", *voffsets)
    output += ids + strs
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(output)
    print(f"كُتب {dest} ({len(keys)} مدخلاً)")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "compile":
        print(__doc__)
        sys.exit(1)
    po = Path(sys.argv[2])
    mo = po.with_suffix(".mo")
    write_mo(parse_po(po), mo)
