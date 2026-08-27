"""Button interface (GUI) for Uncut Private Lounges.

The control panel is a *persistent* view: every button carries a stable
``custom_id`` and the view is registered once with ``bot.add_view``, so the
panel survives bot restarts.  A panel message is posted inside **each
lounge's own text chat** when the lounge is created, and extra copies can be
summoned with ``[p]lounge`` / ``[p]lounge panel``.

Style mirrors VoiceMaster interfaces: emoji-only gray buttons plus a
"Button Usage" legend embedded in the panel message.

Buttons act on the lounge the panel message lives in; panels summoned
elsewhere (e.g. ephemeral) fall back to the voice channel the *clicker* is
currently connected to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Coroutine

import discord

if TYPE_CHECKING:
    from .uncutlounges import UncutLounges

__all__ = (
    "LoungeControlView",
    "LoungeModal",
    "ActivitySelectView",
    "PANEL_ACTIONS",
    "ACTIVITIES",
)

CUSTOM_ID_PREFIX = "uncutlounges"

# (action, emoji, style, row, opens_modal) — emoji-only buttons, all gray
# (secondary), like the VoiceMaster reference interface.
BUTTON_SPECS = (
    # Row 1 — channel state (mirrors the reference panel's first row)
    ("lock", "🔒", discord.ButtonStyle.secondary, 0, False),
    ("unlock", "🔓", discord.ButtonStyle.secondary, 0, False),
    ("ghost", "👻", discord.ButtonStyle.secondary, 0, False),
    ("reveal", "👁️", discord.ButtonStyle.secondary, 0, False),
    ("claim", "👑", discord.ButtonStyle.secondary, 0, False),
    # Row 2 — membership & quick tweaks (mirrors the reference panel's second row)
    ("kick", "👢", discord.ButtonStyle.secondary, 1, True),
    ("activity", "🎮", discord.ButtonStyle.secondary, 1, False),
    ("info", "ℹ️", discord.ButtonStyle.secondary, 1, False),
    ("limit_up", "➕", discord.ButtonStyle.secondary, 1, False),
    ("limit_down", "➖", discord.ButtonStyle.secondary, 1, False),
    # Row 3 — settings that need text input
    ("rename", "📝", discord.ButtonStyle.secondary, 2, True),
    ("limit", "👥", discord.ButtonStyle.secondary, 2, True),
    ("bitrate", "🎙️", discord.ButtonStyle.secondary, 2, True),
    ("music", "🎵", discord.ButtonStyle.secondary, 2, False),
    ("permit", "✅", discord.ButtonStyle.secondary, 2, True),
    # Row 4 — the rest
    ("reject", "⛔", discord.ButtonStyle.secondary, 3, True),
    ("transfer", "🔀", discord.ButtonStyle.secondary, 3, True),
)

PANEL_ACTIONS = frozenset(spec[0] for spec in BUTTON_SPECS)

# Discord Activities that can be launched inside a voice channel.
# (application id, emoji, label)
ACTIVITIES = (
    (880218394199362600, "📺", "Watch Together"),
    (755827207812677713, "🃏", "Poker Night"),
    (832012774040141894, "♟️", "Chess in the Park"),
    (832013003968348200, "🔴", "Checkers in the Park"),
    (879863686565621790, "🔤", "Letter League"),
    (879863976006127613, "🍪", "Word Snacks"),
    (878067389600347176, "🎨", "Doodle Crew"),
    (852509694341283871, "✨", "Spellcast"),
    (1007373802961828864, "📞", "Gartic Phone"),
)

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
        for action, emoji, style, row, opens_modal in BUTTON_SPECS:
            button = discord.ui.Button(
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


class ActivitySelectView(discord.ui.View):
    """Ephemeral picker shown when a lounge owner presses the 🎮 button."""

    def __init__(self, cog: "UncutLounges", channel_id: int):
        super().__init__(timeout=180)
        self.cog = cog
        self.channel_id = channel_id
        self.select = discord.ui.Select(
            placeholder="Pick an activity to start in this lounge…",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=label, emoji=emoji, value=str(app_id))
                for app_id, emoji, label in ACTIVITIES
            ],
        )
        self.select.callback = self._callback
        self.add_item(self.select)

    async def _callback(self, interaction: discord.Interaction) -> None:
        app_id = int(self.select.values[0])
        app = next((a for a in ACTIVITIES if a[0] == app_id), None)
        if app is None:
            await interaction.response.edit_message(content="⚠️ Unknown activity.", view=None)
            return
        message = await self.cog.act_activity(
            self.channel_id, app[0], app[1], app[2], interaction.user
        )
        await interaction.response.edit_message(content=message, view=None)
        self.stop()
