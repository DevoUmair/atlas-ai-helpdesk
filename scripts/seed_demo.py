"""Create demo users, leave balances, leave requests and tickets. Safe to rerun.

    python scripts/seed_demo.py

With DEMO_PASSWORD set (12+ characters) every new demo user gets it. Without it, each
gets a random password, printed once. Only salted hashes are stored in the database.
Existing users and passwords are never changed.
"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.db import connection  # noqa: E402
from app.security.passwords import MIN_LENGTH, generate_password, hash_password  # noqa: E402

# key, name, department, role. One admin; everyone else can only chat.
USERS = [
    ('dinesh', 'Dinesh', 'IT', 'admin'),
    ('asha', 'Asha', 'IT', 'employee'),
    ('farid', 'Farid', 'IT', 'employee'),
    ('ben', 'Ben', 'HR', 'employee'),
    ('chitra', 'Chitra', 'HR', 'employee'),
    ('grace', 'Grace', 'Finance', 'employee'),
]
TICKETS = [('asha', 'VPN disconnects every hour', 'open'), ('asha', 'New monitor request', 'closed'),
           ('ben', 'Printer on floor 2 is jammed', 'open'), ('grace', 'Cannot open the finance share', 'open')]


def main():
    load_dotenv()
    shared = os.getenv('DEMO_PASSWORD', '')
    if shared and len(shared) < MIN_LENGTH:
        print(f'ERROR: DEMO_PASSWORD must have at least {MIN_LENGTH} characters.')
        return 1
    tenant, year, ids, generated = settings().tenant_id, date.today().year, {}, []
    with connection() as conn:
        for key, name, department, role in USERS:
            email = f'{key}@novacore.example'
            password = shared or generate_password()
            created = conn.execute('''INSERT INTO users(tenant_id,email,name,password_hash,department,roles)
                                      VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING RETURNING id''',
                                   (tenant, email, name, hash_password(password), department, [role])).fetchone()
            if created and not shared:
                generated.append((email, password))
            ids[key] = conn.execute('SELECT id FROM users WHERE email=%s', (email,)).fetchone()['id']
            for balance_year in (year, year + 1):
                for leave_type, total in (('annual', 21), ('sick', 10)):
                    conn.execute('''INSERT INTO leave_balances(user_id,year,leave_type,total_days)
                                    VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                                 (ids[key], balance_year, leave_type, total))
        for key, title, status in TICKETS:
            conn.execute('''INSERT INTO tickets(tenant_id,user_id,title,status,idempotency_key)
                            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                         (tenant, ids[key], title, status, f'seed:{title}'))
        # One request waiting for the admin, about a month ahead on a Monday.
        start = date.today() + timedelta(days=30)
        start += timedelta(days=(7 - start.weekday()) % 7)
        conn.execute('''INSERT INTO leave_requests(tenant_id,user_id,leave_type,start_date,end_date,days,idempotency_key)
                        VALUES (%s,%s,'annual',%s,%s,3,'seed:leave') ON CONFLICT DO NOTHING''',
                     (tenant, ids['asha'], start, start + timedelta(days=2)))
    print('Demo users ready:', ', '.join(f'{u[0]}@novacore.example ({u[2]}, {u[3]})' for u in USERS))
    for email, password in generated:
        print(f'  {email}  password: {password}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
