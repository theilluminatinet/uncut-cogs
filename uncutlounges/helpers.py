"""Shared helpers for Uncut Private Lounges."""

from __future__ import annotations

import re
from typing import Optional, Union

import discord

__all__ = (
    "format_channel_name",
    "parse_int",
    "resolve_target",
    "sanitize_name",
)

# Matches a user mention, role mention, or a bare snowflake.
_TARGET_RE = re.compile(r"<@!?(\d{17,20})>|<@&(\d{17,20})>|^(\d{17,20})$")

DEFAULT_NAME_TEMPLATE = "🔊 {user}'s Lounge"


def format_channel_name(template: Optional[str], member: discord.Member) -> str:
    """Render the default lounge name template for *member*.

    Supported placeholders (mirroring VoiceMaster):
    - ``{user}``            -> the member's display name (nickname if set)
    - ``{user.name}``       -> the member's account username
    - ``{user.display_name}`` -> the member's display name
    """
    try:
        display_name = member.display_name or "Lounge"
        user_name = member.name or "Lounge"
    except AttributeError:  # pragma: no cover - defensive
        display_name = user_name = "Lounge"

    name = (template or "").strip() or DEFAULT_NAME_TEMPLATE
    # Longest placeholders first so "{user}" doesn't eat "{user.name}".
    name = name.replace("{user.display_name}", display_name)
    name = name.replace("{user.name}", user_name)
    name = name.replace("{user}", display_name)
    name = name.strip()

    if not name or name.lower() in ("{user}", "{user.name}", "{user.display_name}"):
        name = DEFAULT_NAME_TEMPLATE
    return name[:100]


def sanitize_name(name: str) -> Optional[str]:
    """Clean up a user-provided lounge name. Returns ``None`` if unusable."""
    if not isinstance(name, str):
        return None
    cleaned = " ".join(name.split()).strip()
    if not cleaned or len(cleaned) > 100:
        return None
    return cleaned


def parse_int(value: Union[str, int, None]) -> Optional[int]:
    """Best-effort integer parsing for modal/command input."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = value.strip().replace(",", "")
    try:
        return int(text)
    except ValueError:
        return None


def resolve_target(
    guild: discord.Guild, text: str
) -> Optional[Union[discord.Member, discord.Role]]:
    """Resolve a *text* mention/ID/name into a Member or Role.

    Used by the GUI modals, which can only collect free text.
    """
    if not text or not isinstance(text, str):
        return None
    text = text.strip()
    if not text:
        return None

    match = _TARGET_RE.search(text)
    if match is not None:
        role_id = match.group(2)
        user_id = match.group(1) or match.group(3)
        if role_id:
            return guild.get_role(int(role_id))
        if user_id:
            member = guild.get_member(int(user_id))
            if member is not None:
                return member
            return guild.get_role(int(user_id))
        return None

    # Fall back to a plain-name lookup.
    member = guild.get_member_named(text)
    if member is not None:
        return member
    lowered = text.lower()
    for role in guild.roles:
        if not role.is_default() and role.name.lower() == lowered:
            return role
    return None
