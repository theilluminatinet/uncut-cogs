"""Button interface (GUI) for Uncut Private Lounges.

The control panel is a *persistent* view: every button carries a stable
``custom_id`` and the view is registered once with ``bot.add_view``, so the
panel survives bot restarts — whether it's pinned in the interface channel,
DM'd to a lounge owner, or summoned as an ephemeral message.

Buttons act on the voice channel the *clicker* is currently connected to,
which is exactly how VoiceMaster-style interfaces behave.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Coroutine

import discord

if TYPE_CHECKING:
    from .uncutlounges import UncutLounges

__all__ = ("LoungeControlView", "LoungeModal", "PANEL_ACTIONS")

CUSTOM_ID_PREFIX = "uncutlounges"

# (action, label, emoji, style, row, opens_modal)
BUTTON_SPECS = (
    ("lock", "Lock", "🔒", discord.ButtonStyle.secondary, 0, False),
    ("unlock", "Unlock", "🔓", discord.ButtonStyle.success, 0, False),
    ("ghost", "Ghost", "👻", discord.ButtonStyle.secondary, 0, False),
    ("reveal", "Reveal", "👁️", discord.ButtonStyle.secondary, 0, False),
    ("info", "Info", "ℹ️", discord.ButtonStyle.primary, 0, False),
    ("rename", "Rename", "📝", discord.ButtonStyle.primary, 1, True),
    ("limit", "Limit", "👥", discord.ButtonStyle.primary, 1, True),
    ("bitrate", "Bitrate", "🎙️", discord.ButtonStyle.primary, 1, True),
    ("music", "Music Mode", "🎵", discord.ButtonStyle.secondary, 1, False),
    ("permit", "Permit", "✅", discord.ButtonStyle.success, 2, True),
    ("reject", "Reject", "⛔", discord.ButtonStyle.danger, 2, True),
    ("kick", "Kick", "👢", discord.ButtonStyle.danger, 2, True),
    ("transfer", "Transfer", "🔀", discord.ButtonStyle.primary, 2, True),
    ("claim", "Claim", "👑", discord.ButtonStyle.success, 2, False),
)

PANEL_ACTIONS = frozenset(spec[0] for spec in BUTTON_SPECS)

# action -> (modal title, input label, placeholder, max length)
MODAL_FIELDS = {
    "rename": ("Rename Your Lounge", "New lounge name", "The Midnight Lounge", 100),
    "limit": ("Set Lounge User Limit", "User limit (0–99)", "0 = no limit", 3),
    "bitrate": ("Set Lounge Bitrate", "Bitrate in kbps (8–384)", "64", 4),
    "permit": ("Permit a User or Role", "User or role (mention or ID)", "@member or @role", 100),
    "reject": ("Reject a User or Role", "User or role (mention or ID)", "@member or @role", 100),
    "kick": ("Kick a Member", "Member (mention or ID)", "@member", 100),
    "transfer": ("Transfer Ownership", "Member (mention or ID)", "@member", 100),
}


class LoungeControlView(discord.ui.View):
    """The persistent button control panel for Uncut Private Lounges."""

    def __init__(self, cog: "UncutLounges"):
        super().__init__(timeout=None)
        self.cog = cog
        for action, label, emoji, style, row, opens_modal in BUTTON_SPECS:
            button = discord.ui.Button(
                label=label,
                emoji=emoji,
                style=style,
                row=row,
                custom_id=f"{CUSTOM_ID_PREFIX}:{action}",
            )
            button.callback = self._make_callback(action, opens_modal)
            self.add_item(button)

    def _make_callback(
        self, action: str, opens_modal: bool
    ) -> Callable[[discord.Interaction], Coroutine[None, None, None]]:
        cog = self.cog

        async def callback(interaction: discord.Interaction) -> None:
            if opens_modal:
                await interaction.response.send_modal(LoungeModal(cog, action))
            else:
                await cog.handle_panel_action(interaction, action)

        return callback


class LoungeModal(discord.ui.Modal):
    """A single-field modal used by the panel's text-driven buttons."""

    def __init__(self, cog: "UncutLounges", action: str):
        title, label, placeholder, max_length = MODAL_FIELDS[action]
        super().__init__(title=title, timeout=300)
        self.cog = cog
        self.action = action
        self.input = discord.ui.TextInput(
            label=label,
            placeholder=placeholder,
            max_length=max_length,
            required=True,
        )
        self.add_item(self.input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.handle_modal_submit(interaction, self.action, self.input.value)
