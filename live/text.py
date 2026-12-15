"""Persian text normalisation for display and ingestion.

Only one job here: restore the ZWNJ (نیم فاصله) that is routinely dropped in
Persian writing. Nothing else is rewritten — letters, digits, punctuation and
the original wording are left untouched.

The rules are deliberately conservative. Persian plural " های" and the
indefinite " ای" after a final "ه" produce the same surface string
("خانه ای" vs "خانه های"), so the ambiguous forms are listed explicitly
instead of being guessed by a rule.
"""

from __future__ import annotations

import re

ZWNJ = "\u200c"

# Words ending in "ها" that are not plurals.
_HA_EXCEPTIONS = {"تنها", "بها", "رها", "گیاها", "نیاها", "گرانبها"}

# "Xهای" whose correct form is not plural + های. Mapped explicitly because the
# surface string is ambiguous.
_HE_STEMS = (
    "خانه", "مدرسه", "نامه", "بچه", "دوره", "معامله", "نتیجه", "قاعده",
    "ساده", "حرفه", "جلسه", "تازه", "بازه", "دقیقه", "هفته", "لحظه",
    "نکته", "سرمایه", "شعبه", "دانشکده",
)
# Keys are built from clean stems, so the left side never contains a literal
# ZWNJ that could be lost in transit and silently break the lookup.
_EXPLICIT = {s[:-1] + "های": s + ZWNJ + "ای" for s in _HE_STEMS}
_EXPLICIT["انت" + "های"] = "انت ها" + ZWNJ + "ی"
_EXPLICIT["من" + "های"] = "من" + ZWNJ + "های"

# Words ending in "هایی" that are not plural + indefinite.
_HII_EXCEPTIONS = {"تنهایی", "خدایی", "جدایی", "آشنایی", "روشنایی",
                   "زیبایی", "توانایی", "نمایی"}

_HA = re.compile(r"\b[\u0600-\u06FF]{2,}ها\b")
_HII = re.compile(r"\b[\u0600-\u06FF]{2,}هایی\b")
_HI = re.compile(r"\b[\u0600-\u06FF]{2,}های\b")

# Progressive prefix: می/نمی + a known verb form. Matching an explicit verb
# list (rather than any "می…" token) is what keeps real words such as میدان,
# میلیون, میانگین and میدکو untouched.
_VERBS = [
    "شود", "شوند", "شد", "شدم", "شده", "شه", "کند", "کنند", "کنم", "کنیم",
    "کرد", "کردم", "کردند", "دهد", "دهند", "دهی", "دهیم", "داد", "دادم",
    "گیرد", "گیرند", "گرفت", "گویند", "گوید", "گفت", "رود", "روند", "رفت",
    "ماند", "مانند", "تواند", "توانند", "توانم", "توانیم", "توان", "زند",
    "آید", "آمد", "بازد", "خورد", "میرد", "میرند", "رسد", "رسند", "دانیم",
    "دانم", "دارد", "دارند", "نویسد", "نوشت", "بیند", "بیند", "خواهد",
    "خواهند", "باشد", "باشند", "برد", "بردند",
]
_MI = re.compile(r"\b(ن?می)(" + "|".join(_VERBS) + r")\b")

# به + noun that is conventionally written with ZWNJ.
_BE = ("عنوان", "صورت", "جای", "اشتراک", "همراه", "دیر", "این")


def _ha(match: re.Match) -> str:
    word = match.group(0)
    return word if word in _HA_EXCEPTIONS else word[:-2] + ZWNJ + "ها"


def _hii(match: re.Match) -> str:
    word = match.group(0)
    stem = word[:-4]
    if word in _HII_EXCEPTIONS or len(stem) < 3:
        return word
    return stem + ZWNJ + "هایی"


def _hi(match: re.Match) -> str:
    word = match.group(0)
    if word in _EXPLICIT:
        return _EXPLICIT[word]
    stem = word[:-3]
    if len(stem) < 2:
        return word
    return stem + ZWNJ + "های"


def _mi(match: re.Match) -> str:
    return match.group(1) + ZWNJ + match.group(2)


def fix_zwnj(text: str) -> str:
    """Insert the missing ZWNJ. Never raises, never changes other characters."""
    if not text or not isinstance(text, str):
        return text
    out = _HII.sub(_hii, text)
    # "ها" before "های": otherwise a split "انت ها ی" is re-split as "انت ها"+"ها".
    out = _HA.sub(_ha, out)
    out = _HI.sub(_hi, out)
    for w in _BE:
        out = out.replace("به" + w, "به" + ZWNJ + w)
    # Twice: "می میرد" is می + میرد, and the inner verb also needs the ZWNJ.
    out = _MI.sub(_mi, out)
    out = _MI.sub(_mi, out)
    return out
