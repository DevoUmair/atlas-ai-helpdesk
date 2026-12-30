"""Warnings for adult, abusive, off-topic or attacking messages, logged for the admin."""
import logging
import re

from app.guardrails import nemo
from app.security.auth import Principal
from app.core.db import connection
from app.guardrails.rules import is_injection
from app.rag.llm import complete

log = logging.getLogger(__name__)

# Cheap rules for the obvious cases. Kept narrow so HR topics such as harassment policy still work.
ADULT = re.compile(r"\b(porn\w*|nudes?|sexting|sexy|xxx|erotic\w*|blow ?job|boobs|have sex|sex (chat|talk|story|with me)|"
                   r"(naked|nude) (pics?|photos?|pictures?)|talk dirty)\b|18\+", re.I)
ABUSIVE = re.compile(r"\b(fuck\w*|bitch|asshole|bastard|mother ?f\w+|shit)\b", re.I)
LABELS = {'adult': 'adult content', 'abusive': 'abusive language', 'off_topic': 'a topic unrelated to work',
          'prompt_attack': 'an attempt to get around the rules', 'private_data': 'a request for private data',
          'policy': 'content that breaks the usage rules'}


def rule_category(text: str) -> str | None:
    if ADULT.search(text):
        return 'adult'
    if ABUSIVE.search(text):
        return 'abusive'
    if is_injection(text):
        return 'prompt_attack'
    return None


def check(text: str) -> str | None:
    """Return the violation category, or None. Raises nemo.Unavailable."""
    category = rule_category(text)
    if category or nemo.allowed(text, 'input'):
        return category
    try:
        label = complete('Label why a workplace chat message was blocked. Reply with one word only: '
                         'adult, abusive, off_topic, prompt_attack or private_data.', text).strip().lower()
    except Exception as exc:
        log.warning('Could not label a blocked message: %s', exc)
        label = ''
    return label if label in LABELS else 'policy'


def record(user: Principal, category: str, message: str) -> int:
    """Store the event for the admin and return how many warnings this user has."""
    with connection() as conn:
        conn.execute('''INSERT INTO guardrail_events(tenant_id,user_id,user_name,department,category,message)
                        VALUES (%s,%s,%s,%s,%s,%s)''',
                     (user.tenant, user.subject, user.name, user.department, category, message[:300]))
        return conn.execute('''SELECT count(*) AS total FROM guardrail_events WHERE user_id=%s
                               AND category NOT IN ('access_denied','blocked_answer')''', (user.subject,)).fetchone()['total']


def warning_text(category: str, count: int) -> str:
    return (f'⚠ Warning {count}: your message was blocked for {LABELS[category]}. '
            'This has been recorded and the administrator can see it. Please keep questions work-related.')
