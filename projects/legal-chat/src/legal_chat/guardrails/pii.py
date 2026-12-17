"""Mask personal data before anything is logged or traced (LGPD).

People type their CPF, email or phone into a consumer-law question ("meu CPF 123... foi
negativado"). None of them changes what the law says, so the model, the logs, the traces
and stored feedback all see the masked text only (data-protection review, section 4).
"""

import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
# Brazilian phones: optional +55, optional area code, 8 or 9 digits (mobile starts with 9).
PHONE = re.compile(r"(?:\+?55[\s-]?)?(?:\(?\d{2}\)?[\s-]?)?9?\d{4}[\s-]?\d{4}\b")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def _card(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group())
    return "[CARTAO]" if 13 <= len(digits) <= 19 and _luhn(digits) else match.group()


def mask(text: str) -> str:
    """The text with emails, CNPJs, CPFs, card numbers and phones replaced by tags."""
    text = EMAIL.sub("[EMAIL]", text)
    text = CNPJ.sub("[CNPJ]", text)
    text = CPF.sub("[CPF]", text)
    text = CARD.sub(_card, text)
    return PHONE.sub("[TELEFONE]", text)
