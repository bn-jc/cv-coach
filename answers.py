"""Is this a real answer to the question? Instant checks, no AI.

Catches what would otherwise end up in the CV as nonsense: a name with
digits, a contact with no phone or email, keyboard mashing ("asdfgh",
"kkkk"), a question typed back ("o que escrevo?"), or an empty reply. It
is deliberately lenient with real answers: "SQL, HTML, CSS", "12ª classe",
"UEM", "nenhuma" all pass. In Smart mode the AI also judges whether the
answer fits the question (llm.next_question).

problem(key, msg) returns None when the answer is fine, or a short message
in Portuguese saying what to fix.
"""
import re

from textmatch import norm

VOWELS = set("aeiouyáàâãéêíóôõúü")
NOTHING = {"nenhum", "nenhuma", "nada", "nao tenho", "nao", "sem", "nenhum ainda", "nenhuma ainda",
           "ainda nao", "ainda nao tenho", "nao tenho nenhum", "nao tenho nenhuma"}
# Runs of four neighbouring keys: no Portuguese or English word has them.
_KEYBOARD = ("qwer", "wert", "erty", "yuio", "uiop", "asdf", "sdfg", "dfgh", "fghj", "ghjk", "hjkl",
             "zxcv", "xcvb", "cvbn", "vbnm")
# Replies that acknowledge but don't answer ("ok" to "o que sabe fazer?").
ACKS = {"ok", "okay", "oke", "sim", "s", "ya", "yes", "certo", "ta bem", "esta bem", "blz", "beleza",
        "ta", "pronto", "hm", "hmm", "nao sei", "sei la", "talvez", "obrigado", "obrigada", "obg"}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_PHONE = re.compile(r"\+?\d[\d\s.-]{5,}\d")

NAME_HINT = "Escreva o seu nome completo, com nome e apelido. Ex.: Ana Machava"
CONTACT_HINT = ("Preciso de um telefone ou email para as empresas o contactarem. "
                "Ex.: 84 123 4567, ana@gmail.com, Maputo")
SHORT_PHONE = "O número parece incompleto: os números de Moçambique têm 9 dígitos. Ex.: 84 123 4567"
NOT_UNDERSTOOD = "Não percebi a resposta."
QUESTION_BACK = "Parece uma pergunta."


def _words(msg):
    return re.findall(r"[^\W\d_]+", msg)


def _suspicious(word):
    """A word that looks like keyboard mashing. Acronyms written in capitals
    (HTML, SPSS) and short words are never suspicious."""
    w = word.lower()
    if len(w) < 4 or word.isupper():
        return False
    if not VOWELS & set(w):
        return True
    if re.search(r"(.)\1{3,}", w):                        # kkkk, aaaa
        return True
    if re.search(r"[^aeiouyáàâãéêíóôõúü]{5,}", w):         # sdfgh
        return True
    return any(k in w for k in _KEYBOARD)


def gibberish(msg):
    """True if the message has no real words: empty, only symbols, or mostly mashing."""
    words = _words(msg)
    if not words:
        return True
    if sum(len(w) for w in words) < 2:
        return True
    bad = sum(_suspicious(w) for w in words)
    return bad / len(words) >= 0.6


def is_question_back(msg):
    """'O que escrevo?', 'como assim?': a short question instead of an answer."""
    return msg.strip().endswith("?") and len(_words(msg)) <= 12


def says_nothing(msg):
    return norm(msg) in NOTHING


def _name_problem(msg):
    if re.search(r"\d", msg) or "@" in msg:
        return NAME_HINT
    words = [w for w in _words(msg) if len(w) >= 2]
    if len(words) < 2 or len(words) > 7 or len(msg) > 70 or gibberish(msg) or is_question_back(msg):
        return NAME_HINT
    return None


def _contact_problem(msg):
    if _EMAIL.search(msg):
        return None
    phones = [re.sub(r"\D", "", p) for p in _PHONE.findall(msg)]
    for digits in phones:
        local = digits[3:] if digits.startswith("258") else digits
        if local.startswith("8") and len(local) in (7, 8):
            return SHORT_PHONE
        if len(local) >= 7:
            return None
    return CONTACT_HINT


def problem(key, msg, allow_nothing=True):
    """What is wrong with this answer to question `key`, or None if it is fine."""
    msg = (msg or "").strip()
    if key == "nome":
        return _name_problem(msg)
    if key == "contacto":
        return _contact_problem(msg)
    if allow_nothing and says_nothing(msg):
        return None
    if norm(msg) in ACKS:
        tail = " Se não tiver, escreva *nenhum*." if allow_nothing else ""
        return f"{NOT_UNDERSTOOD} Responda à pergunta acima com as suas palavras.{tail}"
    if is_question_back(msg):
        tail = " Se não tiver, escreva *nenhum*." if allow_nothing else ""
        return f"{QUESTION_BACK} Responda à pergunta acima com as suas palavras.{tail}"
    if gibberish(msg):
        tail = " Se não tiver, escreva *nenhum*." if allow_nothing else ""
        return f"{NOT_UNDERSTOOD} Responda à pergunta acima.{tail}"
    return None
