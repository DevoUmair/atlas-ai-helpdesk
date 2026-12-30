"""Masks personal data in retrieved passages and replies.

Pattern based: it catches well-formed numbers and labelled values, not names or
free-text personal details. Company contact addresses are left readable.
"""
import re

from app.core.config import settings

CARD = re.compile(r'\b\d(?:[ -]?\d){12,18}\b')
SSN = re.compile(r'\b\d{3}-\d{2}-\d{4}\b')
IBAN = re.compile(r'\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b')
PERSONAL_EMAIL = re.compile(r'\b[\w.+-]+@(?:gmail|yahoo|hotmail|outlook|icloud|live)\.com\b', re.I)
# The label stays, the value after it is masked.
LABELLED_ID = re.compile(r'\b((?:national id|nic|passport|bank account|account)(?: number| no\.?)?\s*(?:is\s+|[:=#]\s*)?)'
                         r'((?=[A-Z-]*\d)[A-Z0-9][A-Z0-9-]{5,})', re.I)
PHONE = re.compile(r'\b((?:personal|mobile|home|cell)(?: phone)?(?: number| no\.?)?\s*(?:is\s+|[:=]\s*)?)'
                   r'(\+?\d[\d ()-]{7,}\d)', re.I)


def _luhn(digits):
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char) * (2 if position % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _card(match):
    return '[card number hidden]' if _luhn(re.sub(r'\D', '', match.group(0))) else match.group(0)


def _iban(match):
    compact = match.group(0).replace(' ', '')
    number = ''.join(str(int(char, 36)) for char in compact[4:] + compact[:4])
    return '[IBAN hidden]' if int(number) % 97 == 1 else match.group(0)


def mask(text: str) -> str:
    if not settings().pii_masking_enabled or not text:
        return text
    text = IBAN.sub(_iban, text)
    text = CARD.sub(_card, text)
    text = SSN.sub('[ID number hidden]', text)
    text = PERSONAL_EMAIL.sub('[personal email hidden]', text)
    text = LABELLED_ID.sub(r'\1[number hidden]', text)
    return PHONE.sub(r'\1[phone number hidden]', text)
