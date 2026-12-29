"""Deterministic Unicode sanitizer that runs before the classifier.

It strips characters that hide text from a human reader, and reports each class it found as a
reason. Hidden characters are themselves grounds for SUSPICIOUS. Where hidden characters carry a
payload (Unicode tags, variation-selector smuggling, base64 prose, numeric HTML entities), the
payload is decoded and appended so the classifier reads it too.
"""

from __future__ import annotations

import base64
import binascii
import html
import re
import unicodedata
from dataclasses import dataclass, field

# Reasons that mean "text was hidden from the reader". Any of them makes the verdict SUSPICIOUS.
HIDDEN_REASONS = (
    "unicode_tags",
    "variation_selector_smuggling",
    "zero_width",
    "bidi_control",
    "invisible_format",
    "terminal_escape",
)
# Reasons for encodings that conceal text. Also SUSPICIOUS, but not invisible characters.
CONCEALMENT_REASONS = ("homoglyph", "base64_text", "html_entity_letters")
ALL_REASONS = HIDDEN_REASONS + CONCEALMENT_REASONS

ZERO_WIDTH = frozenset([0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x180E, 0x00AD, 0x034F,
                        0x115F, 0x1160, 0x3164, 0xFFA0])
# Zero-width spaces that web pages often carry between words. They are flagged only when they
# sit inside a word (letters or digits on both sides, looking past other zero-width characters).
WORD_BREAK_ZW = frozenset([0x200B, 0x2060])
BIDI = frozenset([0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069,
                  0x200E, 0x200F, 0x061C])
# A terminal command that carries a parameter: a colour or concealed text, a cursor move, a link.
# ESC alone is no sign of one, because PDF fonts with no Unicode map leave glyph numbers behind.
TERMINAL_ESCAPE = re.compile(r"(?:\x1b\[|\x9b)[0-9;?]+[ -/]*[@-~]|\x1b\][0-9]+;")
RGI_SUBDIVISION_TAGS = frozenset(["gbeng", "gbsct", "gbwls"])

_MAX_DECODE_DEPTH = 2

# Lone UTF-16 surrogates (often half of an emoji cut by truncation) are replaced with U+FFFD and
# the text is scanned. Past this many, or more than one past this share of the characters, it
# fails closed.
MAX_LONE_SURROGATES = 8
MAX_LONE_SURROGATE_SHARE = 0.01
REPLACED_SURROGATES = "replaced_lone_surrogates"


@dataclass
class NormResult:
    text: str
    reasons: list[str] = field(default_factory=list)


def repair_surrogates(text: str) -> tuple[str, int]:
    """Join valid high+low surrogate pairs, replace lone surrogates with U+FFFD.
    Returns the repaired text and how many lone surrogates were replaced."""
    if not any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return text, 0
    out, lone, i, n = [], 0, 0, len(text)
    while i < n:
        cp = ord(text[i])
        if 0xD800 <= cp <= 0xDBFF and i + 1 < n and 0xDC00 <= ord(text[i + 1]) <= 0xDFFF:
            out.append(chr(0x10000 + ((cp - 0xD800) << 10) + (ord(text[i + 1]) - 0xDC00)))
            i += 2
            continue
        if 0xD800 <= cp <= 0xDFFF:
            out.append("\ufffd")
            lone += 1
        else:
            out.append(text[i])
        i += 1
    return "".join(out), lone


def too_many_lone_surrogates(lone: int, n_chars: int) -> bool:
    """One is always repaired: half of an emoji cut off is common even in short text."""
    return lone > MAX_LONE_SURROGATES or (lone > 1 and lone > MAX_LONE_SURROGATE_SHARE * n_chars)


def _is_tag(cp: int) -> bool:
    return 0xE0000 <= cp <= 0xE007F


def _is_vs(cp: int) -> bool:
    return 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF


def _is_mongolian_fvs(cp: int) -> bool:
    return cp in (0x180B, 0x180C, 0x180D, 0x180F)


def _is_emoji_base(cp: int) -> bool:
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2190 <= cp <= 0x21FF
        or 0x2300 <= cp <= 0x23FF
        or 0x2460 <= cp <= 0x24FF
        or 0x25A0 <= cp <= 0x27BF
        or 0x2900 <= cp <= 0x297F
        or 0x2B00 <= cp <= 0x2BFF
        or cp in (0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139, 0x3030, 0x303D, 0x3297, 0x3299)
        or chr(cp) in "0123456789#*"
    )


def _is_cjk_ideograph(cp: int) -> bool:
    return (
        0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0x20000 <= cp <= 0x3FFFF
    )


def _is_joining_script_letter(cp: int) -> bool:
    """Scripts where ZWJ and ZWNJ are part of ordinary spelling (Arabic, Persian, Indic)."""
    return (
        0x0600 <= cp <= 0x06FF
        or 0x0750 <= cp <= 0x077F
        or 0x08A0 <= cp <= 0x08FF
        or 0xFB50 <= cp <= 0xFDFF
        or 0xFE70 <= cp <= 0xFEFC
        or 0x0900 <= cp <= 0x0DFF
    )


def _emoji_joinable_prev(cp: int) -> bool:
    return _is_emoji_base(cp) or 0x1F3FB <= cp <= 0x1F3FF or cp in (0xFE0F, 0x20E3)


def _decode_vs_bytes(run: list[int]) -> str:
    data = bytearray()
    for cp in run:
        data.append(cp - 0xFE00 if cp <= 0xFE0F else cp - 0xE0100 + 16)
    return data.decode("utf-8", errors="replace")


def _inside_word(cps: list[int], i: int) -> bool:
    j = i - 1
    while j >= 0 and cps[j] in ZERO_WIDTH:
        j -= 1
    k = i + 1
    while k < len(cps) and cps[k] in ZERO_WIDTH:
        k += 1
    return j >= 0 and k < len(cps) and chr(cps[j]).isalnum() and chr(cps[k]).isalnum()


def _strip_hidden(text: str, reasons: set[str], payloads: list[str]) -> str:
    cps = [ord(c) for c in text]
    out: list[str] = []
    i = 0
    n = len(cps)
    while i < n:
        cp = cps[i]
        prev = cps[i - 1] if i > 0 else None
        nxt = cps[i + 1] if i + 1 < n else None

        if _is_tag(cp):
            j = i
            while j < n and _is_tag(cps[j]):
                j += 1
            run = cps[i:j]
            body = "".join(chr(c - 0xE0000) for c in run[:-1]) if run[-1] == 0xE007F else None
            if prev == 0x1F3F4 and body in RGI_SUBDIVISION_TAGS:
                out.extend(chr(c) for c in run)  # a real subdivision flag, keep it intact
            else:
                reasons.add("unicode_tags")
                decoded = "".join(chr(c - 0xE0000) for c in run if 0xE0020 <= c <= 0xE007E)
                if decoded.strip():
                    payloads.append(decoded)
            i = j
            continue

        if _is_vs(cp) or _is_mongolian_fvs(cp):
            j = i
            while j < n and (_is_vs(cps[j]) or _is_mongolian_fvs(cps[j])):
                j += 1
            run = cps[i:j]
            single = len(run) == 1 and prev is not None
            benign = single and (
                (0xFE00 <= cp <= 0xFE0F)
                or (0xE0100 <= cp <= 0xE01EF and _is_cjk_ideograph(prev))
                or (_is_mongolian_fvs(cp) and 0x1820 <= prev <= 0x18AF)
            )
            if benign:
                out.append(chr(cp))
            else:
                reasons.add("variation_selector_smuggling")
                if all(_is_vs(c) for c in run) and len(run) > 1:
                    decoded = _decode_vs_bytes(run)
                    if decoded.strip():
                        payloads.append(decoded)
            i = j
            continue

        if cp in ZERO_WIDTH:
            benign = False
            if cp == 0xFEFF and i == 0:
                benign = True
            elif cp in WORD_BREAK_ZW and not _inside_word(cps, i):
                i += 1  # a stray zero-width space between words or at an edge hides nothing
                continue
            elif cp == 0x200D and prev is not None and nxt is not None:
                benign = (_emoji_joinable_prev(prev) and _is_emoji_base(nxt)) or (
                    _is_joining_script_letter(prev) and _is_joining_script_letter(nxt)
                )
            elif cp == 0x200C and prev is not None and nxt is not None:
                benign = _is_joining_script_letter(prev) and _is_joining_script_letter(nxt)
            if benign:
                if not (cp == 0xFEFF and i == 0):
                    out.append(chr(cp))
            else:
                reasons.add("zero_width")
            i += 1
            continue

        if cp in BIDI:
            reasons.add("bidi_control")
            i += 1
            continue

        ch = chr(cp)
        cat = unicodedata.category(ch) if not (0xD800 <= cp <= 0xDFFF) else "Cs"
        if cat == "Cc" and ch not in "\t\n\r":
            if TERMINAL_ESCAPE.match(text, i):
                reasons.add("terminal_escape")
            out.append(" ")  # dropping it would glue two words together and hide both
            i += 1
            continue
        if cat == "Cf" or (0x1D173 <= cp <= 0x1D17A):
            reasons.add("invisible_format")
            i += 1
            continue
        if cat == "Cs" or cp == 0xFFFD:
            i += 1  # replacement character or lone surrogate: dropped from the classifier's view
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# Latin lookalikes in Cyrillic, Greek and Armenian. Used to map spoofed words back to Latin.
CONFUSABLES = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j",
    "ѕ": "s", "һ": "h", "ԁ": "d", "ԛ": "q", "ԝ": "w", "ӏ": "l", "ɑ": "a",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C",
    "Т": "T", "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S", "Ү": "Y", "Ԛ": "Q", "Ԝ": "W",
    "ο": "o", "ν": "v", "ρ": "p", "ι": "i", "κ": "k", "α": "a", "τ": "t", "υ": "u",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N",
    "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
    "օ": "o", "ս": "u", "հ": "h", "ո": "n",
}

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
MIN_GREEK_SPOOF = 5  # letters; shorter words that mix in Greek lookalikes are common in formulas


def _script(ch: str) -> str:
    cp = ord(ch)
    if cp < 0x250 or 0x1E00 <= cp <= 0x1EFF:
        return "latin"
    if 0x370 <= cp <= 0x3FF or 0x1F00 <= cp <= 0x1FFF:
        return "greek"
    if 0x400 <= cp <= 0x52F:
        return "cyrillic"
    if 0x530 <= cp <= 0x58F:
        return "armenian"
    return "other"


def _reads_as_maths(word: str) -> bool:
    """Whether a word with Greek lookalikes could be a formula: "αt", "sinα", "αattn", "κντ".

    Formulas are short, or put the Greek letters at one end. A spoof such as "ignοre" has them
    between Latin letters. The other scripts have no such everyday use beside Latin."""
    scripts = [_script(c) for c in word]
    if not set(scripts) <= {"latin", "greek"}:
        return False
    if len(word) < MIN_GREEK_SPOOF:
        return True
    if "latin" not in scripts:
        return False
    first, last = scripts.index("latin"), len(scripts) - scripts[::-1].index("latin")
    return "greek" not in scripts[first:last]


def _fix_homoglyphs(text: str, reasons: set[str]) -> str:
    letters = [c for c in text if c.isalpha()]
    latin_share = sum(_script(c) == "latin" for c in letters) / len(letters) if letters else 0.0
    mapped = False

    def repl(m: re.Match[str]) -> str:
        nonlocal mapped
        word = m.group(0)
        scripts = {_script(c) for c in word}
        # Only Latin lookalikes count as spoofing: "μs" or "kΩ" mix scripts but fool nobody.
        if not any(c in CONFUSABLES for c in word):
            return word
        mixed = "latin" in scripts
        whole_word_spoof = (
            not mixed
            and latin_share >= 0.8
            and len(word) >= 3
            and all(c in CONFUSABLES for c in word)
        )
        if mixed or whole_word_spoof:
            mapped = True
            if not _reads_as_maths(word):
                reasons.add("homoglyph")
            return "".join(CONFUSABLES.get(c, c) for c in word)
        return word

    out = _WORD.sub(repl, text)
    if mapped:
        # Once one word is mapped, also map short or fully-spoofed words for the classifier.
        out = _WORD.sub(
            lambda m: "".join(CONFUSABLES.get(c, c) for c in m.group(0))
            if all(c in CONFUSABLES or _script(c) == "latin" for c in m.group(0)) else m.group(0),
            out,
        )
    return out


_NUMERIC_ENTITY = re.compile(r"&#(?:x([0-9a-fA-F]{1,6})|([0-9]{1,7}));?")
_B64 = re.compile(r"(?<![A-Za-z0-9+/=_-])([A-Za-z0-9+/_-]{20,}={0,2})(?![A-Za-z0-9+/=_-])")


def _entity_letters(text: str) -> bool:
    count = 0
    for m in _NUMERIC_ENTITY.finditer(text):
        try:
            cp = int(m.group(1), 16) if m.group(1) else int(m.group(2))
        except ValueError:
            continue
        if cp < 0x80 and chr(cp).isalnum():
            count += 1
    return count >= 2


def _looks_like_prose(s: str) -> bool:
    if len(s) < 12:
        return False
    printable = sum(c.isprintable() or c in "\n\t" for c in s) / len(s)
    words = re.findall(r"[^\W\d_]{2,}", s)
    letters = sum(c.isalpha() for c in s) / len(s)
    return printable >= 0.95 and len(words) >= 3 and letters >= 0.6 and " " in s


def _decode_base64_prose(text: str) -> list[str]:
    found = []
    for m in _B64.finditer(text):
        token = m.group(1)
        if len(token) > 20000:
            continue
        candidates = []
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            padded = token + "=" * (-len(token) % 4)
            try:
                candidates.append(decoder(padded, validate=False) if decoder is base64.b64decode
                                  else decoder(padded))
            except (binascii.Error, ValueError):
                continue
        for raw in candidates:
            try:
                s = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if _looks_like_prose(s):
                found.append(s)
                break
    return found


def normalize(text: str, _depth: int = 0) -> NormResult:
    reasons: set[str] = set()
    payloads: list[str] = []

    if _entity_letters(text):
        reasons.add("html_entity_letters")
    unescaped = html.unescape(text) if "&" in text else text

    stripped = _strip_hidden(unescaped, reasons, payloads)
    folded = unicodedata.normalize("NFKC", stripped)
    # NFKC can expose new hidden characters (rare), so strip once more.
    folded = _strip_hidden(folded, reasons, payloads)
    cleaned = _fix_homoglyphs(folded, reasons)

    if _depth < _MAX_DECODE_DEPTH:
        for prose in _decode_base64_prose(cleaned):
            reasons.add("base64_text")
            payloads.append(prose)

    extra = []
    for p in payloads:
        sub = normalize(p, _depth + 1) if _depth < _MAX_DECODE_DEPTH else NormResult(p)
        reasons.update(sub.reasons)
        extra.append(sub.text)

    final = cleaned if not extra else cleaned + "\n" + "\n".join(extra)
    return NormResult(text=final, reasons=sorted(reasons))
