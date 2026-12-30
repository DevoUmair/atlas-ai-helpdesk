"""MCP server exposing the ticket tools to clients such as VS Code or Claude Desktop.

It reuses app/tools/tickets.py. The user is identified by ATLAS_SESSION_TOKEN (the
value of the atlas_session cookie after signing in), never by a tool argument.

    pip install -r requirements.txt
    python -m mcp_servers.ticket_server
"""
import os

from mcp.server.fastmcp import FastMCP

from app.security.auth import principal_for_token
from app.tools import tickets

mcp = FastMCP('atlas-tickets')


def _user():
    user = principal_for_token(os.environ.get('ATLAS_SESSION_TOKEN', ''))
    if not user:
        raise ValueError('ATLAS_SESSION_TOKEN is missing or expired. Sign in to Atlas again.')
    return user


@mcp.tool()
def create_ticket(title: str, description: str, request_id: str) -> dict:
    """Raise a helpdesk ticket. Reuse the same request_id when retrying so only one is created."""
    return tickets.create_ticket(_user(), title, description, f'mcp:{request_id[:80]}')


@mcp.tool()
def check_ticket_status(ticket_id: int | None = None) -> list[dict]:
    """List your own tickets, or one of them by number."""
    return [{**row, 'created_at': row['created_at'].isoformat()}
            for row in tickets.check_ticket_status(_user(), ticket_id)]


if __name__ == '__main__':
    mcp.run()
