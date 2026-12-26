"""ترتيب الكلمات غير العربية (الأرقام والمبالغ والملفات والروابط) داخل نص عربي مطبوع، للتقرير والكتاب معاً.

خوارزمية يونيكود تقلب أجزاء كلمة مثل «1,250.50 $» أو «5–10» داخل سطر عربي، وعزل بعض الكلمة يقلب بقيتها. فلا قائمة فواصل هنا:
الكلمة كل ما بين مسافتين بلا حرف عربي، تُعزل كاملة فتُطبع كما كُتبت، ويبقى خارجها ما يخص الجملة: علامات الوقف والأقواس حولها.
والعبارة اللاتينية بكلمات عدة تُعزل واحدةً، وإلا انعكس ترتيب كلماتها («ISO 27001:2022»).
"""
import re
import unicodedata

LRI, PDI, LRO, PDF = "\u2066", "\u2069", "\u202d", "\u202c"
# الحروف العربية والعبرية وحركاتها، دون الأرقام وفواصلها (٪ ٫ ٬)، ومحارف الاتجاه: عندها تنتهي الكلمة
RTL = "\u0590-\u060b\u060d-\u065f\u066d-\u06ef\u06fa-\u08ff\ufb1d-\ufdff\ufe70-\ufefe\U00010800-\U00010fff\U0001e800-\U0001efff"
CONTROLS = "\u200e\u200f\u202a-\u202e\u2066-\u2069"
# الفاصلة العربية والمسافة الثابتة من الكلمة إن فصلتا آلاف الرقم وحدها
WORD = re.compile(rf"(?:[^\s\u060c{RTL}{CONTROLS}]|(?<=\d)[\u060c\u00a0\u202f](?=\d{{3}}(?!\d)))+")
RTL_CHARACTER = re.compile(f"[{RTL}]")
MARKER = re.compile(r"\[U\+[0-9A-F]{4,6}\]")
LAST_MARKER = re.compile(MARKER.pattern + r"\Z")
SENTENCE_END = re.compile(r"[.,;!?…][)\]}»”\"']*\Z")
DIALLING_CODE, DIGITS = re.compile(r"\+\d{1,3}"), re.compile(r"\d+[.,;:!?…)\]»”'\"]*")
BRACKETS = {"(": ")", "[": "]", "{": "}"}


def _leads(text, at):
    """هل الرمز عند `at` من الكلمة التي بعده؟ العملة والإشارة منها، والشرطة الموصولة بكلمة عربية قبلها فاصل لا إشارة."""
    kind = unicodedata.bidirectional(text[at])
    if kind == "ET" or text[at] == "+":
        return True
    if kind != "ES" and text[at] not in "./\\_~@":
        return False
    if at == 0 or not RTL_CHARACTER.match(text[at - 1]):
        return True
    alone = at == 1 or not RTL_CHARACTER.match(text[at - 2])
    return kind == "ES" and alone and text[at - 1] in "وفبكل"  # «و-3%»


def _trails(text, at, end, latin):
    """هل الرمز عند `at` من الكلمة التي قبله؟ النسبة والعملة منها، وعلامة الوقف من الجملة."""
    if unicodedata.bidirectional(text[at]) in ("ET", "NSM", "BN"):
        return True
    return (text[at] in "+_=~" or latin and text[at] in "/\\") and not RTL_CHARACTER.match(text[end : end + 1])


def _core(text, start, end):
    """حدود الكلمة بلا علامات الجملة حولها، أو None إن لم يكن فيها حرف ولا رقم. القوس يبقى إن كان نصفه الآخر داخلها."""
    low = next((at for at in range(start, end) if text[at].isalnum()), None)
    if low is None:
        return None
    high = next(at for at in range(end, low, -1) if text[at - 1].isalnum())
    latin = any(character.isalpha() for character in text[low:high])
    opened = dict.fromkeys(BRACKETS, 0)
    unopened = dict.fromkeys(BRACKETS, 0)
    for character in text[low:high]:
        for left, right in BRACKETS.items():
            if character == left:
                opened[left] += 1
            elif character == right and opened[left]:
                opened[left] -= 1
            elif character == right:
                unopened[left] += 1
    while low > start:
        character = text[low - 1]
        if unopened.get(character):
            unopened[character] -= 1
        elif not _leads(text, low - 1):
            break
        low -= 1
    closing = {BRACKETS[left]: count for left, count in opened.items()}
    while high < end:
        character = text[high]
        if closing.get(character):
            closing[character] -= 1
        elif not _trails(text, high, end, latin):
            break
        high += 1
    return low, high


def _words(text):
    """مواضع الكلمات والعبارات اللاتينية وعلامات الرموز بترتيبها. تُقرأ كل كلمة مرة."""
    phrase = None  # بداية العبارة، ونهايتها، وهل هي رقم هاتف
    tokens = list(WORD.finditer(text))
    for number, token in enumerate(tokens):
        start, end = token.span()
        if phrase and not re.fullmatch(r"[^\S\r\n]+", text[phrase[1] : start]):
            yield phrase[:2]
            phrase = None
        while marker := MARKER.match(text, start, end):
            if phrase:
                yield phrase[:2]
                phrase = None
            yield marker.span()
            start = marker.end()
        markers = []
        while marker := LAST_MARKER.search(text, max(start, end - 10), end):
            markers.append(marker.span())
            end = marker.start()
        if start < end:
            word = text[start:end]
            if phrase and phrase[2] and not DIGITS.fullmatch(word):
                yield phrase[:2]
                phrase = None
            following = [other.group() for other in tokens[number + 1 : number + 3]]
            phone = DIALLING_CODE.fullmatch(word) and len(following) == 2 and all(map(DIGITS.fullmatch, following))
            if phrase:
                phrase = (phrase[0], end, phrase[2])
            elif phone or any(unicodedata.bidirectional(character) == "L" for character in word):
                phrase = (start, end, bool(phone))
            else:
                yield start, end
            if phrase and (markers or SENTENCE_END.search(word[-10:])):
                yield phrase[:2]
                phrase = None
        yield from reversed(markers)
    if phrase:
        yield phrase[:2]


def isolate_words(text):
    """النص وكل كلمة غير عربية فيه معزولة الاتجاه كاملة. ما كله حروف أو أرقام يبقى كما هو: لا ينقلب وحده."""
    parts, done = [], 0
    for start, end in _words(text):
        if not MARKER.fullmatch(text, start, end):
            core = _core(text, start, end)
            if core is None or all(character.isalnum() or character.isspace() for character in text[core[0] : core[1]]):
                continue
            start, end = core
        word = text[start:end]
        # الأرقام العربية الهندية تنعكس حول «-» و«٪» ولو داخل العزل
        if any(unicodedata.bidirectional(character) == "AN" for character in word):
            word = f"{LRO}{word}{PDF}"
        parts += [text[done:start], LRI, word, PDI]
        done = end
    return "".join([*parts, text[done:]])
