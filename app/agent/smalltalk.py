"""Instant replies to greetings, thanks and goodbyes, with no search and no model call.

A message counts only when it holds nothing else, so "Hi, what is the leave policy?"
is still answered from the documents.
"""
import re

NAME = 'Alex'  # the assistant's name, in replies and on the page
ABILITIES = ('- answer questions about company policies and guides\n'
             '- show your leave balance or send a leave request\n'
             '- raise an IT ticket or check your tickets')

# In order of importance: the first kind found in a message decides the reply.
PHRASES = {
    'about': r'who (?:are|r) (?:you|u)|what(?: i)?s (?:your|ur) name|what can (?:you|u) do|(?:can (?:you|u) )?help(?: me)?',
    'how': r'how (?:are|r) (?:you|u)(?: doing)?|how(?: i)?s it going|what(?: i)?s up|sup',
    'hello': r'h+a*[iy]+|h+[ea]*l+o+w?|he+y+a?|hiya|greetings|g(?:oo|u)d (?:morning|afternoon|evening|day)',
    'thanks': r'thanks?(?: (?:you|u))?|thx|ty',
    'bye': r'(?:good ?)?bye|good night|see (?:you|ya|u)(?: (?:later|soon|tomorrow))?',
    'ok': r'ok(?:ay|ey)?(?: sure)?|cool|great|nice|perfect|got it|alright|(?:all )?good',
}
FILLER = r'there|alex|atlas|sir|madam|dear|friend|team|everyone|so much|very much|a lot|today|again|and|please|no'
ONLY_SMALL_TALK = re.compile(rf"(?:(?:{'|'.join(PHRASES.values())}|{FILLER})(?: |$))+")


def kind(message: str) -> str | None:
    """'hello', 'thanks' and so on, or None when the message says anything else."""
    words = re.sub(r'[\W_]+', ' ', re.sub(r"['’]", '', message.lower())).strip()
    if len(words) > 60 or not ONLY_SMALL_TALK.fullmatch(words):
        return None
    return next((k for k, phrase in PHRASES.items() if re.search(rf'\b(?:{phrase})\b', words)), None)


def reply(message: str, name: str) -> str | None:
    said, first = kind(message), name.split(' ')[0]
    part = re.search(r'g(?:oo|u)d (morning|afternoon|evening)', message.lower())
    hello = f'Good {part[1]}' if part else 'Hello'
    return {
        'about': f"I'm {NAME}, your help desk assistant. I can:\n{ABILITIES}",
        'how': f"{hello} {first}! I'm doing well, thank you. I'm {NAME}, your help desk assistant. "
               'What can I help you with today?',
        'hello': f"{hello} {first}! I'm {NAME}, your help desk assistant. How can I help you today?\nI can:\n{ABILITIES}",
        'thanks': f"You're welcome, {first}! Is there anything else I can help you with?",
        'bye': f'Goodbye, {first}! Come back whenever you need help.',
        # "Ok" must never look like it confirmed a waiting action.
        'ok': 'Alright. Ask me anything else whenever you like. If I asked you to confirm something, '
              'please press **Confirm**.',
    }.get(said)


def without(history: list) -> list:
    """The conversation minus small talk, which would cost the next question an extra model call."""
    kept, skip = [], False
    for message in history:
        if message['role'] == 'user':
            skip = kind(message['content']) is not None
        if not skip:
            kept.append(message)
    return kept
