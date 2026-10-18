"""Manual payments for the pilot: M-Pesa or e-Mola to the owner's number.

There is no M-Pesa or e-Mola integration. The student pays from their phone
with a reference (LENA-K7P2Q) and sends the transaction code from the SMS.
The owner checks their own phone and confirms on /painel; the student's next
message unlocks the paid package. Only the reference, the code, the amount
and the channel are stored.

Payments are on only when at least one number is set (PAY_MPESA or
PAY_EMOLA). Without them everything stays free.

What is free and what is paid (one package, paid once):
  free: building the CV in the chat (preview and edits), job comparison
  paid: Word and PDF downloads, cover letter, interview practice
"""
import os
import re
import secrets

PRICE_MT = int(os.getenv("PAY_PRICE_MT", "150"))
MPESA = os.getenv("PAY_MPESA", "").strip()      # e.g. "84 123 4567"
EMOLA = os.getenv("PAY_EMOLA", "").strip()      # e.g. "86 123 4567"
NAME = os.getenv("PAY_NAME", "").strip()        # name the payer sees, e.g. "Benjamim C."

# No 0/O, 1/I: easy to read and type on a phone.
_REF_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# Transaction codes look like "9C24ABCDEF" (M-Pesa) or "PP231011.1234.A12345" (e-Mola).
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{5,29}$")


def enabled():
    return bool(MPESA or EMOLA)


def new_ref():
    return "LENA-" + "".join(secrets.choice(_REF_CHARS) for _ in range(5))


def clean_code(text):
    """The transaction code from what the student typed, or None."""
    code = re.sub(r"\s+", "", (text or "").upper())
    code = re.sub(r"^(CODIGO|CÓDIGO|COD|REF|ID)[:\-]?", "", code)
    return code if _CODE.match(code) and re.search(r"\d", code) else None


def instructions(ref):
    ways = []
    if MPESA:
        ways.append(f"M-Pesa para *{MPESA}*")
    if EMOLA:
        ways.append(f"e-Mola para *{EMOLA}*")
    to = " ou ".join(ways) + (f" ({NAME})" if NAME else "")
    return (f"O CV em Word e PDF, a carta de apresentação e o treino de entrevista custam "
            f"*{PRICE_MT} MT* (pagamento único).\n"
            f"Pague por {to}, com a referência *{ref}*.\n"
            "Depois envie aqui o código da transação que vem no SMS (ex.: 9C24ABCDEF).")
