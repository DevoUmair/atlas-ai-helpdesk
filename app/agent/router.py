"""Decide whether a message is a policy question or needs a tool.

The model only proposes an intent and arguments; both are validated here, and it
never supplies a user identity.
"""
import json
import logging
import re
from datetime import date

from pydantic import BaseModel, Field, ValidationError

from app.rag.llm import complete

log = logging.getLogger(__name__)

# Messages without these words are policy questions, so they skip the extra model call.
MAYBE_ACTION = re.compile(r'\b(leave|vacation|holiday|day(s)? off|off sick|ticket|helpdesk|broken|not working|'
                          r'stopped working|can\'?t (log ?in|access|connect)|raise|report an? (issue|problem))\b', re.I)


class Plan(BaseModel):
    intent: str = Field(pattern='^(policy|leave_balance|request_leave|create_ticket|ticket_status|unclear|denied|'
                                'upload_help|users_help|delete_document|publish_document|change_audience)$')
    document: str = ''  # name typed by the admin, then the matched title
    document_id: str = ''
    audience: str = ''
    start_date: date | None = None
    end_date: date | None = None
    leave_type: str = 'annual'
    title: str = ''
    description: str = ''
    ticket_id: int | None = None
    question: str = ''  # what to ask back when something is missing


# A command to change stored data, at the start of the message.
ADMIN_ACTION = re.compile(
    r"^\s*(?:(?:please|kindly|hey|can you|could you|i (?:want|need)(?: you)? to)\s+)*"
    r"(delete|remove|erase|wipe|upload|replace|update|publish|rename|change|create|add|deactivate|make)\b"
    r"(.*\b(?:documents?|files?|handbook|policy|runbook|pdf|docx|s3|bucket|users?|accounts?)\b.*)", re.I | re.S)
NOT_ADMIN = re.compile(r"\b(ticket|password|update me)\b", re.I)


def admin_command(message: str) -> Plan | None:
    """Recognise a data change without asking a model."""
    match = ADMIN_ACTION.match(message)
    if not match or NOT_ADMIN.search(message):
        return None
    verb, rest = match.group(1).lower(), match.group(2).strip(' .?!')
    audience = re.search(r"\b(?:to|for)\s+(?:the\s+)?(all[- ]staff|everyone|hr|it|finance)\b(?:\s+(?:only|team|department))?\s*$",
                         rest, re.I)
    if verb == 'make' and not (audience and re.search(r'\b(visible|available)\b', rest, re.I)):
        return None
    if re.search(r'\b(users?|accounts?)\b', rest, re.I):
        return Plan(intent='users_help')
    if verb in ('delete', 'remove', 'erase', 'wipe'):
        return Plan(intent='delete_document', document=rest)
    if verb == 'publish':
        return Plan(intent='publish_document', document=rest)
    if audience:
        word = audience.group(1).lower()
        name = re.sub(r'\b(visible|available|audience|of|access)\b', ' ', rest[:audience.start()], flags=re.I)
        return Plan(intent='change_audience', document=name.strip(),
                    audience='all-staff' if word in ('everyone', 'all staff', 'all-staff') else word)
    return Plan(intent='upload_help')


def parse_plan(text: str) -> Plan:
    match = re.search(r'\{.*\}', text, re.S)
    data = json.loads(match.group(0)) if match else {}
    return Plan(**{k: v for k, v in data.items() if v is not None})


def plan(message: str, is_admin: bool = False) -> Plan:
    command = admin_command(message)
    if command:
        return command if is_admin else Plan(intent='denied')
    if not MAYBE_ACTION.search(message):
        return Plan(intent='policy')
    system = f'''Classify an employee's message. Today is {date.today():%A %Y-%m-%d}. Reply with JSON only.
Keys: intent, start_date, end_date (YYYY-MM-DD), leave_type ("annual" or "sick"), title, description, ticket_id, question.
intent is one of:
- policy: asks about company rules or information, including "what is the leave policy"
- leave_balance: asks how many leave days they personally have
- request_leave: wants to book leave
- create_ticket: reports an IT problem or asks to raise a ticket
- ticket_status: asks about their tickets
- unclear: wants an action but required details are missing; put a short follow-up in "question"
Use null for unknown values. Never invent dates.'''
    try:
        result = parse_plan(complete(system, message))
    except (ValidationError, ValueError, TypeError) as exc:
        log.warning('Could not read the plan: %s', exc)
        return Plan(intent='policy')
    if result.intent == 'request_leave' and not result.start_date:
        return Plan(intent='unclear', question='Which dates would you like? For example, 3 to 5 March 2027.')
    # The model may only propose everyday intents, never a data change.
    if result.intent not in ('policy', 'leave_balance', 'request_leave', 'create_ticket', 'ticket_status', 'unclear'):
        return Plan(intent='policy')
    return result
