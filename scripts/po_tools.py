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
    """يقرأ .po ويعيد قائمة (msgid, msgstr) مع تجاهل التعليقات."""
    entries = []
    msgid = None
    msgstr = None
    state = None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgid "):
            if msgid is not None and msgstr is not None:
                entries.append((msgid, msgstr))
            msgid = _unquote(line[len("msgid "):])
            msgstr = None
            state = "id"
        elif line.startswith("msgstr "):
            msgstr = _unquote(line[len("msgstr "):])
            state = "str"
        elif line.startswith('"') and state:
            value = _unquote(line)
            if state == "id" and msgid is not None:
                msgid += value
            elif state == "str" and msgstr is not None:
                msgstr += value
    if msgid is not None and msgstr is not None:
        entries.append((msgid, msgstr))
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
