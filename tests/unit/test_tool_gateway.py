import asyncio

import pytest
from pydantic import ValidationError

from app.agent import tool_gateway
from mcp_servers import ticket_server

EMPLOYEE_TOOLS = ['leave_balance', 'request_leave', 'ticket_status', 'create_ticket']
ADMIN_TOOLS = ['publish_document', 'change_audience', 'delete_document']


def test_policy_lists_exactly_the_known_tools():
    assert sorted(tool_gateway.policy().tools) == sorted(EMPLOYEE_TOOLS + ADMIN_TOOLS)


@pytest.mark.parametrize('tool', EMPLOYEE_TOOLS + ADMIN_TOOLS)
def test_each_role_against_each_tool(tool_records, make_user, tool):
    tool_gateway.check(make_user(roles=('admin',)), tool, 'chat')
    if tool in EMPLOYEE_TOOLS:
        tool_gateway.check(make_user(), tool, 'chat')
    else:
        with pytest.raises(tool_gateway.Denied):
            tool_gateway.check(make_user(), tool, 'chat')
        assert tool_records == [(tool, 'chat', 'denied')]


@pytest.mark.parametrize('tool,channel', [('delete_document', 'mcp'), ('request_leave', 'mcp'), ('unknown', 'chat')])
def test_unlisted_tool_or_channel_is_refused(tool_records, make_user, tool, channel):
    with pytest.raises(tool_gateway.Denied):
        tool_gateway.run(make_user(roles=('admin',)), tool, channel, lambda: pytest.fail('tool ran'), confirmed=True)


def test_chat_action_needs_confirmation(tool_records, make_user):
    with pytest.raises(tool_gateway.Denied, match='confirmation'):
        tool_gateway.run(make_user(), 'create_ticket', 'chat', lambda: pytest.fail('tool ran'))
    assert tool_gateway.run(make_user(), 'create_ticket', 'chat', lambda: 'done', confirmed=True) == 'done'


def test_rate_limit(tool_records, make_user):
    for _ in range(5):
        tool_gateway.run(make_user(), 'create_ticket', 'mcp', lambda: None)
    with pytest.raises(tool_gateway.Denied, match='Too many'):
        tool_gateway.run(make_user(), 'create_ticket', 'mcp', lambda: pytest.fail('tool ran'))
    assert tool_records[-1] == ('create_ticket', 'mcp', 'rate_limited')


def test_mcp_call_goes_through_the_gateway(monkeypatch, tool_records, make_user):
    monkeypatch.setattr(ticket_server, 'principal_for_token', lambda token: make_user())
    monkeypatch.setattr(ticket_server.tickets, 'check_ticket_status', lambda user, ticket_id: [])
    asyncio.run(ticket_server.mcp.call_tool('check_ticket_status', {}))
    assert tool_records == [('ticket_status', 'mcp', 'allowed')]


def test_mcp_without_sign_in_is_refused(monkeypatch):
    monkeypatch.setattr(ticket_server, 'principal_for_token', lambda token: None)
    with pytest.raises(tool_gateway.Denied, match='Sign in'):
        ticket_server.create_ticket('VPN', 'down', '1')


def test_misspelt_policy_setting_is_rejected():
    rule = {'roles': ['admin'], 'channels': ['chat'], 'confirm_in_chat': True, 'limit_per_minute': 1}
    with pytest.raises(ValidationError):
        tool_gateway.Policy(default='deny', tools={'x': {**rule, 'department': ['HR']}})
