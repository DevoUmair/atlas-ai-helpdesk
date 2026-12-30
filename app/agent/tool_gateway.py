"""One authorization point for every agent tool, used by the chat agent and the MCP server.

The rules are in tool_policy.yaml. Anything that cannot be checked is refused: a
missing or invalid policy, an unlisted tool, or an audit record that cannot be
written. The tools keep their own role checks as a second layer.
"""
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.db import audit, connection
from app.core.limits import rate_limit
from app.guardrails import moderation
from app.security.auth import Principal

POLICY_FILE = Path(__file__).with_name('tool_policy.yaml')


class Denied(ValueError):
    pass


class Rule(BaseModel):
    model_config = ConfigDict(extra='forbid')  # a misspelt setting is an error, not ignored
    roles: list[Literal['employee', 'admin']]
    departments: list[Literal['HR', 'IT', 'Finance']] | None = None
    channels: list[Literal['chat', 'mcp']]
    confirm_in_chat: bool
    limit_per_minute: int = Field(gt=0)


class Policy(BaseModel):
    model_config = ConfigDict(extra='forbid')
    default: Literal['deny']
    tools: dict[str, Rule]


@lru_cache(maxsize=1)
def policy() -> Policy:
    return Policy(**yaml.safe_load(POLICY_FILE.read_text(encoding='utf-8')))


def _record(user: Principal, tool: str, channel: str, decision: str):
    # Arguments are left out: they can hold personal details.
    with connection() as conn:
        audit(conn, user.subject, user.tenant, 'tool_call', {'tool': tool, 'channel': channel, 'decision': decision})
    if decision == 'denied':  # shown to the admin on the Guardrails page
        moderation.record(user, 'access_denied', f'{tool} via {channel}')


def check(user: Principal, tool: str, channel: str) -> Rule:
    """The rule for this call, or Denied. Writes a record only when it refuses."""
    rule = policy().tools.get(tool)
    if (not rule or channel not in rule.channels or not user.has(*rule.roles)
            or (rule.departments is not None and user.department not in rule.departments)):
        _record(user, tool, channel, 'denied')
        raise Denied(f'You do not have access to use {tool.replace("_", " ")}.')
    return rule


def run(user: Principal, tool: str, channel: str, action, *, confirmed: bool = False):
    """Authorize, limit and audit, then run the tool."""
    rule = check(user, tool, channel)
    if channel == 'chat' and rule.confirm_in_chat and not confirmed:
        _record(user, tool, channel, 'denied')
        raise Denied('This action needs your confirmation first.')
    try:
        rate_limit(f'tool:{tool}:{user.subject}', rule.limit_per_minute)
    except HTTPException as exc:
        _record(user, tool, channel, 'rate_limited')
        raise Denied(exc.detail) from exc
    _record(user, tool, channel, 'allowed')
    return action()
