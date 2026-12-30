"""MCP server exposing the ticket tools to clients such as VS Code or Claude Desktop.

The client starts it when needed (stdio). It reuses app/tools/tickets.py, and every
call passes through the tool gateway (app/agent/tool_gateway.py). The user is
identified by ATLAS_SESSION_TOKEN (the value of the atlas_session cookie after
signing in), never by a tool argument.

    python -m mcp_servers.ticket_server
"""
import os

from mcp.server.fastmcp import FastMCP

from app.agent import tool_gateway
from app.security.auth import Principal, principal_for_token
from app.tools import tickets

mcp = FastMCP('atlas-tickets')


def _user() -> Principal:
    user = principal_for_token(os.environ.get('ATLAS_SESSION_TOKEN', ''))
    if not user:
        raise tool_gateway.Denied('ATLAS_SESSION_TOKEN is missing or expired. Sign in to Atlas again.')
    return user


@mcp.tool()
def create_ticket(title: str, description: str, request_id: str) -> dict:
    """Raise a helpdesk ticket. Reuse the same request_id when retrying so only one is created."""
    user = _user()
    return tool_gateway.run(user, 'create_ticket', 'mcp', lambda: tickets.create_ticket(
        user, title, description, f'mcp:{request_id[:80]}'))


@mcp.tool()
def check_ticket_status(ticket_id: int | None = None) -> list[dict]:
    """List your own tickets, or one of them by number."""
    user = _user()
    rows = tool_gateway.run(user, 'ticket_status', 'mcp', lambda: tickets.check_ticket_status(user, ticket_id))
    return [{**row, 'created_at': row['created_at'].isoformat()} for row in rows]


if __name__ == '__main__':
    tool_gateway.policy()  # stop at startup if the policy file is missing or invalid
    mcp.run()
