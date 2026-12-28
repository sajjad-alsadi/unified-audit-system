"""ترتيب الكلمات غير العربية (الأرقام والمبالغ والملفات والروابط) داخل نص عربي مطبوع، للتقرير والكتاب معاً.

خوارزمية يونيكود تقلب أجزاء كلمة مثل «1,250.50 $» أو «5–10» داخل سطر عربي، وعزل بعض الكلمة يقلب بقيتها. فلا قائمة فواصل هنا:
الكلمة كل ما بين مسافتين بلا حرف عربي، تُعزل كاملة فتُطبع كما كُتبت، ويبقى خارجها ما يخص الجملة: علامات الوقف والأقواس حولها.
والعبارة اللاتينية بكلمات عدة تُعزل واحدةً، وإلا انعكس ترتيب كلماتها («ISO 27001:2022»).
"""
import re
import unicodedata

LRI, PDI, LRO, PDF, LRM, NBSP, JOINER = "\u2066", "\u2069", "\u202d", "\u202c", "\u200e", "\u00a0", "\u2060"
# الحروف العربية والعبرية وحركاتها، دون الأرقام وفواصلها (٪ ٫ ٬)، ومحارف الاتجاه: عندها تنتهي الكلمة
RTL = "\u0590-\u060b\u060d-\u065f\u066d-\u06ef\u06fa-\u08ff\ufb1d-\ufdff\ufe70-\ufefe\U00010800-\U00010fff\U0001e800-\U0001efff"
CONTROLS = "\u200e\u200f\u202a-\u202e\u2066-\u2069"
# أرقام بينها مسافة واحدة كلمة واحدة أياً كان طولها: «1 250 000»، و«0770 123 4567»، و«4111 11** **** 1111».
# وقائمة أرقام بلا فواصل تُقرأ إذن من اليسار كما كُتبت. وكذلك رمز العملة ومبلغه: «$ 1,250.50»
SPACE = "[ \u00a0\u202f\u2009]"
CURRENCY = "[$¢-¥\u20a0-\u20cf]"
WORD = re.compile(
    rf"(?:[^\s\u060c{RTL}{CONTROLS}]"
    rf"|(?:(?<=\d)|(?<=[\d*]\*)){SPACE}(?=\d|\*[\d*]|{CURRENCY}(?![-+−±]?\d))"
    rf"|(?<={CURRENCY}){SPACE}(?=[-+−±]?\d)"
    # والفاصلة العربية إن فصلت آلاف الرقم وحدها
    r"|(?<=\d)\u060c(?=\d{3}(?!\d)))+"
)
# سطر يبدأ من داخل العزل يُخطَّط بلا فتحه. فالوحدة القصيرة (رقم بمجموعاته، ومبلغ بعملته) لا تنقسم، وما زاد على هذا الطول ينقسم
# كي لا يخرج شيء عن خانته، وتحفظ LRM بعد كل مسافة فيه ترتيبه
UNIT_LENGTH = 24
AMOUNT = r"[^\w\s]{0,3}\d[^\sA-Za-z]*"
UNIT = re.compile(
    rf"(?<!\S)(?:[A-Z]{{3}}{SPACE})?(?:{CURRENCY}{SPACE})?{AMOUNT}(?:{SPACE}[\d*][^\sA-Za-z]*)*+(?:{SPACE}(?:[A-Z]{{3}}|{CURRENCY}))?(?!\S)"
    rf"|(?<!\S)\*[\d*]+(?:{SPACE}[\d*]+)++(?!\S)"
)
RTL_CHARACTER = re.compile(f"[{RTL}]")
MARKER = re.compile(r"\[U\+[0-9A-F]{4,6}\]")
LAST_MARKER = re.compile(MARKER.pattern + r"\Z")
SENTENCE_END = re.compile(r"[.,;!?…][)\]}»”\"']*\Z")
BRACKETS = {"(": ")", "[": "]", "{": "}"}


def _leads(text, at):
    """هل الرمز عند `at` من الكلمة التي بعده؟ العملة والإشارة منها، والشرطة الموصولة بكلمة عربية قبلها فاصل لا إشارة."""
    kind = unicodedata.bidirectional(text[at])
    if text[at].isspace():  # «$ 5» و«** 1111»
        return bool(re.search(rf"(?:{CURRENCY}|\*\*)\Z", text[max(at - 2, 0) : at]))
    if text[at] == "*":
        return "**" in text[max(at - 1, 0) : at + 2]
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
    if text[at].isspace():  # «5 $»
        return bool(re.match(CURRENCY, text[at + 1 : min(at + 2, end)]))
    if unicodedata.bidirectional(text[at]) in ("ET", "NSM", "BN"):
        return True
    return (text[at] in "+_=~*" or latin and text[at] in "/\\") and not RTL_CHARACTER.match(text[end : end + 1])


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
    start = end = latin = None  # ما لم يُغلق بعد: عبارة لاتينية، أو رقم قد تتبعه
    for token in WORD.finditer(text):
        low, high = token.span()
        head = []
        while marker := MARKER.match(text, low, high):
            head.append(marker.span())
            low = marker.end()
        tail = []
        while marker := LAST_MARKER.search(text, max(low, high - 10), high):
            tail.append(marker.span())
            high = marker.start()
        has_latin = any(unicodedata.bidirectional(character) == "L" for character in text[low:high])
        joins = start is not None and not head and (latin or has_latin) and re.fullmatch(r"[^\S\r\n]+", text[end : token.start()])
        if start is not None and not joins:
            yield start, end
            start = None
        yield from head
        if low < high:
            start, end, latin = (start if joins else low), high, has_latin or bool(joins)
            # «1-» و«(1)» و«5.» ليست أول العبارة، وعلامة الوقف آخرها
            number = text[high - 1].isdigit() or unicodedata.bidirectional(text[high - 1]) == "ET" or text[high - 1] in "*+"
            if tail or SENTENCE_END.search(text[max(low, high - 10) : high]) or not (latin or number):
                yield start, end
                start = None
        yield from reversed(tail)
    if start is not None:
        yield start, end


def _unit(match):
    unit = match.group()
    if len(unit) > UNIT_LENGTH:
        return unit
    return re.sub(rf"(?<!\w)[-−](?={CURRENCY})", rf"\g<0>{JOINER}", re.sub("[ \u2009]", NBSP, unit))  # السطر يُقطع بعد الشرطة قبل «$»


def isolate_words(text):
    """النص وكل كلمة غير عربية فيه معزولة الاتجاه كاملة. ما كله حروف أو أرقام يبقى كما هو: لا ينقلب وحده."""
    parts, done = [], 0
    for start, end in _words(text):
        if not MARKER.fullmatch(text, start, end):
            core = _core(text, start, end)
            if core is None:
                continue
            word = text[core[0] : core[1]]
            if word.isalnum() or word[0].isalpha() and re.fullmatch(r"[^\W\d_]+(?:\s+[^\W\d_]+)*+", word):
                continue
            start, end = core
        word = UNIT.sub(_unit, text[start:end])
        if re.search(r"[^\S\u00a0\u202f]", word):
            word = re.sub(r"[^\S\u00a0\u202f]+", rf"\g<0>{LRM}", word) + LRM
        # الأرقام العربية الهندية تنعكس حول «-» و«٪» ولو داخل العزل
        if any(unicodedata.bidirectional(character) == "AN" for character in word):
            word = f"{LRO}{word}{PDF}"
        parts += [text[done:start], LRI, word, PDI]
        done = end
    return "".join([*parts, text[done:]])
