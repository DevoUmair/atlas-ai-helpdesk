import os

# Unit tests must never touch the real database or services named in .env.
os.environ['DATABASE_URL'] = os.getenv('TEST_DATABASE_URL', '')
os.environ['NEMO_ENABLED'] = 'false'
os.environ['RIUS_DISABLED'] = 'true'
os.environ['COOKIE_SECURE'] = 'false'

import pytest

from app.security.auth import Principal


@pytest.fixture
def make_user():
    def make(department='IT', roles=('employee',), subject='00000000-0000-0000-0000-000000000001'):
        return Principal(subject=subject, email='u@novacore.example', name='U', tenant='test',
                         department=department, roles=tuple(roles))
    return make
