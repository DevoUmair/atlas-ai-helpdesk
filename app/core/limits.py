"""In-memory sliding-window rate limit (per process) and request idempotency."""
import hashlib
import json
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

from app.core.db import connection

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


def rate_limit(bucket: str, limit: int, window: int = 60):
    now = time.monotonic()
    with _lock:
        hits = _hits[bucket]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            raise HTTPException(429, 'Too many requests. Please wait a moment.')
        hits.append(now)


def idempotent(user_id: str, endpoint: str, key: str | None, payload: dict, handler):
    """Run handler once per (user, endpoint, key); repeats get the stored response."""
    if not key:
        return handler()
    if len(key) > 100:
        raise HTTPException(400, 'Idempotency-Key is too long')
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    ident = (user_id, endpoint, key)
    with connection() as conn:
        # A claim without a response that is old means the process died mid-request.
        conn.execute('''DELETE FROM idempotency_keys WHERE (response IS NULL AND created_at<now()-interval '5 minutes')
                        OR created_at<now()-interval '1 day' ''')
        claimed = conn.execute('''INSERT INTO idempotency_keys(user_id,endpoint,key,request_hash) VALUES (%s,%s,%s,%s)
                                  ON CONFLICT DO NOTHING RETURNING key''', (*ident, digest)).fetchone()
        row = None if claimed else conn.execute(
            'SELECT request_hash,response FROM idempotency_keys WHERE user_id=%s AND endpoint=%s AND key=%s',
            ident).fetchone()
    if not claimed:
        if row and row['request_hash'] != digest:
            raise HTTPException(422, 'Idempotency-Key was already used for a different request')
        if not row or row['response'] is None:
            raise HTTPException(409, 'This request is already being processed')
        return row['response']
    try:
        response = handler()
    except BaseException:
        with connection() as conn:
            conn.execute('DELETE FROM idempotency_keys WHERE user_id=%s AND endpoint=%s AND key=%s', ident)
        raise
    with connection() as conn:
        conn.execute('UPDATE idempotency_keys SET response=%s WHERE user_id=%s AND endpoint=%s AND key=%s',
                     (json.dumps(response, default=str), *ident))
    return response
