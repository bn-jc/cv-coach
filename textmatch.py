"""Forgiving matching for what students type.

Students type on phones: accents get dropped, punctuation added, letters
doubled ("siim", "okk") or swapped ("mneu"), and words spelled the way they
sound ("lisensiatura" for "licenciatura", "ezel" for "excel"). Free-text
answers go to the LLM, which copes with that. This module decides whether a
whole message is one of the bot's commands (Vocab), and whether two words are
the same word misspelled (same_word), for the keyword judge in gap.py.
"""
import re
import unicodedata


def normalize(text):
    """Lowercase, no accents, punctuation turned into spaces (keeps + and #)."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9+#]+", " ", text).strip()


def norm(text):
    """Lowercase, no accents or punctuation, single spaces, no repeated letters."""
    n = normalize(text or "")             # lowercase, accents and punctuation removed
    n = n.replace("+", " ").replace("#", " ")
    n = re.sub(r"([a-z])\1+", r"\1", n)   # "siim" -> "sim", "okk" -> "ok"
    return " ".join(n.split())


def osa(a, b):
    """Edit distance counting insert, delete, replace and swapping two neighbours."""
    if a == b:
        return 0
    rows = [list(range(len(b) + 1))]
    for i in range(1, len(a) + 1):
        row = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            row[j] = min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                row[j] = min(row[j], rows[i - 2][j - 2] + 1)
        rows.append(row)
    return rows[-1][-1]


def allowed_typos(word):
    """Short words must match exactly; longer ones may have one or two slips."""
    if len(word) < 4:
        return 0
    return 1 if len(word) < 10 else 2


class Vocab:
    """A set of ways to say one command."""

    def __init__(self, *phrases, fuzzy_min=4):
        """fuzzy_min: phrases shorter than this must match exactly."""
        self.phrases = {norm(p) for p in phrases}
        self.fuzzy_min = fuzzy_min

    def __contains__(self, message):
        n = norm(message)
        if not n:
            return False
        if n in self.phrases:
            return True
        for p in self.phrases:
            if len(p) < self.fuzzy_min:
                continue
            k = allowed_typos(p)
            if abs(len(n) - len(p)) <= k and osa(n, p) <= k:
                return True
        return False


# Portuguese spellings that sound the same, in the order they are applied.
_SOUNDS = [
    (r"ch", "x"), (r"lh", "li"), (r"nh", "ni"),
    (r"qu(?=[ei])", "k"), (r"gu(?=[ei])", "g"),
    (r"sc(?=[ei])", "s"), (r"c(?=[ei])", "s"), (r"c", "k"), (r"q", "k"),
    (r"g(?=[ei])", "j"), (r"z", "s"), (r"x", "s"), (r"h", ""),
    (r"y", "i"), (r"w", "u"), (r"m(?=[^aeiou]|$)", "n"),
]


def sound_key(word):
    """How a Portuguese word sounds: 'licenciatura' and 'lisensiatura' both give
    'lisensiatura'; 'excel' and 'ezel' both give 'esel'."""
    w = (word or "").lower().replace("ç", "s")      # ç is always /s/; keep it apart from c
    w = normalize(w).replace(" ", "")
    for pattern, sound in _SOUNDS:
        w = re.sub(pattern, sound, w)
    return re.sub(r"([a-z])\1+", r"\1", w)          # "ss" -> "s"


def _singular(key):
    return key[:-1] if len(key) > 4 and key.endswith("s") else key


def same_word(a, b):
    """True when b is a (mis)spelling of a: the same sound (plural or not), or
    a slip on a long word. Stricter than commands: 'carta' is not 'carga'.
    Words under 4 letters must match exactly."""
    a, b = normalize(a), normalize(b)
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    ka, kb = _singular(sound_key(a)), _singular(sound_key(b))
    if ka == kb:
        return True
    k = 0 if len(ka) < 7 else 1 if len(ka) < 12 else 2
    return k > 0 and abs(len(ka) - len(kb)) <= k and osa(ka, kb) <= k
