"""Forgiving matching for short typed commands ("ok", "menu", "sim", ...).

Students type on phones: accents get dropped, punctuation added, letters
doubled ("siim", "okk") or swapped ("mneu"). Free-text answers go to the LLM,
which copes with that; this module only decides whether a whole message is
one of the bot's commands.
"""
import re

from gap import normalize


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
