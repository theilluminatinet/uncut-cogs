"""
Uncut Private Lounges
=====================

Temporary private voice channels ("lounges") for Red-DiscordBot, controlled
through a persistent GUI of buttons and modals — plus prefix and slash
commands. Feature-compatible with VoiceMaster-style bots:

* Join to Create channel(s) — joining spawns a personal lounge.
* Interface channel with a pinned button control panel (survives restarts).
* Lock/unlock, ghost/unghost (hide/reveal), rename, user limit, bitrate.
* Music mode — mute everyone but the owner (and bots).
* Permit / reject members *or roles*, kick, claim, transfer ownership.
* Per-lounge role and a global "join role" while members are lounging.
* Configurable category, default name template, bitrate, region and limit.
* Auto-delete when empty, owner-left fallback, and cleanup task.

Branding: **Uncut Private Lounges** — the room is yours.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import datetime, timezone
from typing import Dict, Literal, Optional, Union

import discord
from discord.ext import tasks
from redbot.core import Config, commands
from redbot.core.bot import Red
from redbot.core.utils.views import ConfirmView

from .helpers import format_channel_name, parse_int, resolve_target, sanitize_name
from .views import LoungeControlView

__all__ = ("UncutLounges",)

AUDIT = "Uncut Private Lounges"

GUILD_DEFAULTS: Dict[str, Union[None, int, str, bool, list, dict]] = {
    "channels": [],            # Join to Create voice channel IDs
    "category": None,          # Category new lounges are created under
    "interface_channel": None, # Channel holding the pinned control panel
    "interface_message": None, # ID of the pinned control panel message
    "name": "🔊 {user}'s Lounge",
    "bitrate": 64,             # kbps
    "region": None,            # rtc region id, None = automatic
    "limit": 0,                # default user limit, 0 = unlimited
    "join_role": None,         # role granted while a member is in any lounge
    "fallback": "stay",        # stay | transfer | delete — when the owner leaves
    "send_panel": True,        # DM/post a control panel to new lounge owners
    "panel_channel": None,     # where owner panels go; None = DM
    "color": 0xD4AF37,         # accent colour for embeds
    "lounges": {},             # channel ID -> lounge entry
}

# Overwrites handed to the lounge owner.
OWNER_PERMS = dict(
    view_channel=True,
    connect=True,
    speak=True,
    manage_channels=True,
    manage_permissions=True,
    move_members=True,
    mute_members=True,
    deafen_members=True,
    priority_speaker=True,
)

# Overwrites the cog reserves for itself on every lounge.
BOT_PERMS = dict(
    view_channel=True,
    connect=True,
    speak=True,
    manage_channels=True,
    manage_permissions=True,
    move_members=True,
)

REGION_CHOICES = Literal[
    "auto",
    "brazil",
    "hongkong",
    "india",
    "japan",
    "rotterdam",
    "russia",
    "singapore",
    "south-korea",
    "southafrica",
    "sydney",
    "us-central",
    "us-east",
    "us-south",
    "us-west",
]

FALLBACK_CHOICES = Literal["stay", "transfer", "delete"]


class UncutLounges(commands.Cog):
    """Temporary private voice lounges with a button control panel."""

    __version__ = "1.0.0"

    def __init__(self, bot: Red):
        self.bot = bot
        self.config = Config.get_conf(self, identifier=5_219_873_465_120_978, force_registration=True)
        self.config.register_guild(**GUILD_DEFAULTS)
        self._guild_locks: Dict[int, asyncio.Lock] = {}
        self._view: Optional[LoungeControlView] = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def cog_load(self) -> None:
        self._view = LoungeControlView(self)
        # One persistent instance serves every panel message in every guild.
        self.bot.add_view(self._view)
        self.cleanup_loop.start()

    def cog_unload(self) -> None:
        if self.cleanup_loop.is_running():
            self.cleanup_loop.cancel()
        if self._view is not None:
            with contextlib.suppress(Exception):
                self._view.stop()
            remove_view = getattr(self.bot, "remove_view", None)
            if callable(remove_view):
                with contextlib.suppress(Exception):
                    remove_view(self._view)
            self._view = None

    @tasks.loop(minutes=5)
    async def cleanup_loop(self) -> None:
        """Housekeeping: drop registry entries for deleted channels and
        remove lounges that have been left empty (event-miss backup)."""
        for guild_id, data in (await self.config.all_guilds()).items():
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                continue
            lounges = data.get("lounges") or {}
            stale: list = []
            for channel_id, entry in lounges.items():
                channel = guild.get_channel(int(channel_id))
                if channel is None:
                    stale.append(channel_id)
                    continue
                if not any(not m.bot for m in channel.members):
                    created = entry.get("created") or 0
                    if time.time() - created > 300:
                        await self._delete_lounge(channel, entry, reason="cleanup: empty lounge")
            if stale:
                async with self._guild_lock(guild_id):
                    async with self.config.guild(guild).lounges() as L:
                        for channel_id in stale:
                            L.pop(channel_id, None)

    @cleanup_loop.before_loop
    async def _before_cleanup(self) -> None:
        # Never let a startup hiccup kill the housekeeping task.
        with contextlib.suppress(Exception):
            await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Small utilities
    # ------------------------------------------------------------------

    def _guild_lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._guild_locks.get(guild_id)
        if lock is None:
            lock = self._guild_locks[guild_id] = asyncio.Lock()
        return lock

    async def _brand_color(self, guild: discord.Guild) -> discord.Color:
        raw = await self.config.guild(guild).color()
        return discord.Color(int(raw) & 0xFFFFFF)

    async def _get_entry(self, channel: discord.abc.GuildChannel) -> Optional[dict]:
        if not isinstance(channel, discord.VoiceChannel):
            return None
        lounges = await self.config.guild(channel.guild).lounges()
        entry = lounges.get(str(channel.id))
        if entry and entry.get("owner"):
            return dict(entry)
        return None

    async def _ctx_send(self, ctx: commands.Context, content=None, *, embed=None, view=None, ephemeral=None):
        """ctx.send wrapper that defaults to ephemeral for slash invocations."""
        kwargs = {}
        if content is not None:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        if view is not None:
            kwargs["view"] = view
        if ephemeral is None:
            ephemeral = ctx.interaction is not None
        if ephemeral:
            kwargs["ephemeral"] = True
        with contextlib.suppress(discord.HTTPException):
            return await ctx.send(**kwargs)

    async def _irespond(self, interaction: discord.Interaction, content=None, *, embed=None, ephemeral=True):
        kwargs = {}
        if content is not None:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        if ephemeral:
            kwargs["ephemeral"] = True
        try:
            if interaction.response.is_done():
                await interaction.followup.send(**kwargs)
            else:
                await interaction.response.send_message(**kwargs)
        except discord.HTTPException:
            pass

    async def _try_announce(self, channel: discord.VoiceChannel, text: str) -> None:
        """Best-effort message in the lounge's text chat."""
        with contextlib.suppress(discord.HTTPException):
            await channel.send(text)

    async def _try_delete_message(self, ref: Optional[dict]) -> None:
        if not ref or not ref.get("message"):
            return
        try:
            channel = self.bot.get_channel(ref.get("channel") or 0)
            if channel is None:
                channel = await self.bot.fetch_channel(ref["channel"])
            if channel is None:
                return
            message = await channel.fetch_message(ref["message"])
            await message.delete()
        except Exception:  # noqa: BLE001 — best-effort housekeeping
            pass

    def _log(self, message: str) -> None:
        logger = getattr(self.bot, "logger", None)
        if logger is not None:
            logger.warning("[%s] %s", AUDIT, message)

    # ------------------------------------------------------------------
    # Embeds
    # ------------------------------------------------------------------

    async def _panel_embed(
        self,
        guild: discord.Guild,
        *,
        owner: Optional[discord.Member] = None,
        channel: Optional[discord.VoiceChannel] = None,
    ) -> discord.Embed:
        color = await self._brand_color(guild)
        description = (
            "Join the **Join to Create** voice channel and your own private lounge "
            "appears — you're the owner.\n\n"
            "**Control it from here:** stay in your lounge and press a button."
        )
        if owner is not None:
            where = f" {channel.mention}" if channel is not None else ""
            description = (
                f"{owner.mention}, your lounge{where} is ready — the room is yours.\n\n"
                "**Control it from here:** stay in your lounge and press a button."
            )
        embed = discord.Embed(title="🔊 Uncut Private Lounges", color=color, description=description)
        embed.add_field(
            name="🔒 Lock · 🔓 Unlock", value="Stop or allow new people from joining.", inline=False
        )
        embed.add_field(
            name="👻 Ghost · 👁️ Reveal", value="Hide or show the lounge in the channel list.", inline=False
        )
        embed.add_field(
            name="📝 Rename · 👥 Limit · 🎙️ Bitrate",
            value="Restyle your lounge and cap how many can join.",
            inline=False,
        )
        embed.add_field(
            name="✅ Permit · ⛔ Reject · 👢 Kick",
            value="Choose exactly who gets in.",
            inline=False,
        )
        embed.add_field(
            name="👑 Claim · 🔀 Transfer",
            value="Take over an abandoned lounge or hand yours to someone else.",
            inline=False,
        )
        embed.add_field(
            name="🎵 Music Mode · ℹ️ Info",
            value="Mute everyone but you and the bots, or peek at the lounge's details.",
            inline=False,
        )
        embed.set_footer(text="Uncut Private Lounges • The room is yours")
        return embed

    async def _info_embed(self, channel: discord.VoiceChannel, entry: dict) -> discord.Embed:
        guild = channel.guild
        color = await self._brand_color(guild)
        owner_id = entry.get("owner") or 0
        owner = guild.get_member(owner_id)
        overwrites = channel.overwrites_for(guild.default_role)
        locked = overwrites.connect is False
        hidden = overwrites.view_channel is False
        music = overwrites.speak is False

        created = entry.get("created") or 0
        created_text = (
            discord.utils.format_dt(datetime.fromtimestamp(created, tz=timezone.utc))
            + f" ({discord.utils.format_dt(datetime.fromtimestamp(created, tz=timezone.utc), style='R')})"
            if created
            else "Unknown"
        )

        members = [m for m in channel.members if not m.bot]
        member_text = ", ".join(m.mention for m in members[:20]) if members else "*Empty*"
        if len(members) > 20:
            member_text += f" … +{len(members) - 20} more"

        role_id = entry.get("role")
        role_text = f"<@&{role_id}>" if role_id else "*None*"

        status_bits = [
            "🔒 Locked" if locked else "🔓 Open",
            "👻 Hidden" if hidden else "👁️ Visible",
            "🎵 Music mode" if music else None,
        ]
        title = channel.name if channel.name.startswith("🔊") else f"🔊 {channel.name}"
        embed = discord.Embed(
            title=title,
            color=color,
            description=f"Owner: {owner.mention if owner else f'<@{owner_id}> (away)'}",
        )
        embed.add_field(name="Created", value=created_text, inline=True)
        embed.add_field(name="Bitrate", value=f"{channel.bitrate // 1000} kbps", inline=True)
        embed.add_field(
            name="User Limit", value=str(channel.user_limit) if channel.user_limit else "No limit", inline=True
        )
        embed.add_field(name="Status", value=" · ".join(b for b in status_bits if b), inline=True)
        embed.add_field(name="Region", value=str(channel.rtc_region or "Automatic").title(), inline=True)
        embed.add_field(name="Lounge Role", value=role_text, inline=True)
        embed.add_field(name=f"Members ({len(members)})", value=member_text, inline=False)
        embed.set_footer(text="Uncut Private Lounges")
        return embed

    # ------------------------------------------------------------------
    # Core: create / delete / transfer / roles
    # ------------------------------------------------------------------

    async def _create_lounge(self, member: discord.Member) -> None:
        guild = member.guild
        conf = self.config.guild(guild)
        settings = await conf.all()

        if not guild.me.guild_permissions.manage_channels or not guild.me.guild_permissions.move_members:
            self._log(f"Missing Manage Channels/Move Members in guild {guild.id}; could not create a lounge.")
            return

        name = format_channel_name(settings.get("name"), member)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=True),
            member: discord.PermissionOverwrite(**OWNER_PERMS),
            guild.me: discord.PermissionOverwrite(**BOT_PERMS),
        }
        category = None
        if settings.get("category"):
            category = guild.get_channel(settings["category"])
            if not isinstance(category, discord.CategoryChannel):
                category = None

        max_bitrate = int(guild.bitrate_limit or 384_000)
        bitrate = max(8_000, min(int(settings.get("bitrate") or 64) * 1000, max_bitrate))

        try:
            channel = await guild.create_voice_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                bitrate=bitrate,
                user_limit=int(settings.get("limit") or 0),
                reason=f"{AUDIT}: lounge created by {member} ({member.id})",
            )
        except discord.HTTPException:
            self._log(f"Failed to create a lounge channel in guild {guild.id}.")
            return

        region = settings.get("region")
        if region and region != "auto":
            with contextlib.suppress(discord.HTTPException):
                await channel.edit(rtc_region=region, reason=f"{AUDIT}: default region")

        entry = {"owner": member.id, "role": None, "panel": None, "created": time.time()}
        async with self._guild_lock(guild.id):
            async with conf.lounges() as L:
                L[str(channel.id)] = entry

        try:
            await member.move_to(channel, reason=f"{AUDIT}: moving owner into their lounge")
        except discord.HTTPException:
            # Owner couldn't be moved — don't leave an orphan behind.
            await self._delete_lounge(channel, entry, reason="owner could not be moved")
            return

        await self._sync_member_roles(member)
        if settings.get("send_panel", True):
            await self._send_owner_panel(member, channel)

    async def _send_owner_panel(self, member: discord.Member, channel: discord.VoiceChannel) -> None:
        guild = member.guild
        conf = self.config.guild(guild)
        embed = await self._panel_embed(guild, owner=member, channel=channel)

        target = None
        panel_channel_id = await conf.panel_channel()
        if panel_channel_id:
            maybe = guild.get_channel(panel_channel_id)
            if isinstance(maybe, discord.TextChannel):
                target = maybe
        if target is None:
            try:
                target = await member.create_dm()
            except discord.HTTPException:
                return

        content = None if isinstance(target, discord.DMChannel) else member.mention
        try:
            message = await target.send(content=content, embed=embed, view=self._view)
        except discord.HTTPException:
            return

        async with self._guild_lock(guild.id):
            async with conf.lounges() as L:
                entry = L.get(str(channel.id))
                if entry is not None:
                    entry["panel"] = {"channel": message.channel.id, "message": message.id}

    async def _delete_lounge(self, channel: discord.VoiceChannel, entry: dict, *, reason: str) -> None:
        guild = channel.guild
        conf = self.config.guild(guild)

        members = list(channel.members)
        role_ids = set()
        if entry.get("role"):
            role_ids.add(entry["role"])

        await self._try_delete_message(entry.get("panel"))

        async with self._guild_lock(guild.id):
            async with conf.lounges() as L:
                L.pop(str(channel.id), None)

        try:
            await channel.delete(reason=f"{AUDIT}: {reason}")
        except discord.HTTPException:
            pass

        await self._sweep_roles(guild, members, role_ids)

    async def _transfer_ownership(
        self, channel: discord.VoiceChannel, entry: dict, new_owner: discord.Member, *, announce: bool
    ) -> None:
        guild = channel.guild
        old_owner_id = entry.get("owner")

        async with self._guild_lock(guild.id):
            async with self.config.guild(guild).lounges() as L:
                stored = L.get(str(channel.id))
                if stored is not None:
                    stored["owner"] = new_owner.id
        entry["owner"] = new_owner.id

        old_owner = guild.get_member(old_owner_id or 0)
        if old_owner is not None:
            with contextlib.suppress(discord.HTTPException):
                await channel.set_permissions(
                    old_owner, overwrite=None, reason=f"{AUDIT}: ownership transferred"
                )
        with contextlib.suppress(discord.HTTPException):
            await channel.set_permissions(
                new_owner,
                overwrite=discord.PermissionOverwrite(**OWNER_PERMS),
                reason=f"{AUDIT}: ownership transferred",
            )
        if old_owner is not None:
            await self._sync_member_roles(old_owner)
        if announce:
            await self._try_announce(channel, f"👑 {new_owner.mention} is now the owner of this lounge.")

    async def _sweep_roles(
        self, guild: discord.Guild, members: list, extra_role_ids: set = set()
    ) -> None:
        """Remove lounge-related roles from *members* after a lounge closes."""
        join_role_id = await self.config.guild(guild).join_role()
        role_ids = set(extra_role_ids or set())
        if join_role_id:
            role_ids.add(join_role_id)
        if not role_ids:
            return
        me = guild.me
        if me is None or not me.guild_permissions.manage_roles:
            return
        for member in members:
            if member.bot:
                continue
            for role_id in role_ids:
                role = guild.get_role(role_id)
                if role is not None and role in member.roles and me.top_role > role:
                    with contextlib.suppress(discord.HTTPException):
                        await member.remove_roles(role, reason=f"{AUDIT}: lounge closed")

    async def _sync_member_roles(self, member: discord.Member) -> None:
        """Reconcile a member's join/lounge roles with where they are (or aren't)."""
        guild = member.guild
        me = guild.me
        if member.bot or me is None or not me.guild_permissions.manage_roles:
            return
        conf = self.config.guild(guild)
        lounges = await conf.lounges()
        join_role_id = await conf.join_role()

        voice_channel = member.voice.channel if member.voice else None
        current_key = str(voice_channel.id) if voice_channel is not None else None
        entry = lounges.get(current_key) if current_key is not None else None

        desired = set()
        if entry is not None:
            if join_role_id:
                desired.add(join_role_id)
            if entry.get("role"):
                desired.add(entry["role"])

        candidates = set()
        if join_role_id:
            candidates.add(join_role_id)
        for lounge_entry in lounges.values():
            if lounge_entry.get("role"):
                candidates.add(lounge_entry["role"])

        for role_id in candidates - desired:
            role = guild.get_role(role_id)
            if role is not None and role in member.roles and me.top_role > role:
                with contextlib.suppress(discord.HTTPException):
                    await member.remove_roles(role, reason=f"{AUDIT}: left the lounge")
        for role_id in desired:
            role = guild.get_role(role_id)
            if role is not None and role not in member.roles and me.top_role > role:
                with contextlib.suppress(discord.HTTPException):
                    await member.add_roles(role, reason=f"{AUDIT}: joined a lounge")

    async def _sync_members_roles(self, channel: discord.VoiceChannel) -> None:
        for member in list(channel.members):
            await self._sync_member_roles(member)

    async def _sweep_join_role(self, guild: discord.Guild) -> None:
        """Remove the join role from members who hold it but aren't lounging."""
        join_role_id = await self.config.guild(guild).join_role()
        if not join_role_id:
            return
        role = guild.get_role(join_role_id)
        if role is None:
            return
        lounging = set()
        for channel_id in await self.config.guild(guild).lounges():
            channel = guild.get_channel(int(channel_id))
            if channel is not None:
                lounging.update(m.id for m in channel.members)
        for member in list(role.members):
            if member.id not in lounging:
                await self._sync_member_roles(member)

    # ------------------------------------------------------------------
    # Actions (shared by commands, buttons and modals)
    # ------------------------------------------------------------------

    async def act_lock(self, channel: discord.VoiceChannel) -> str:
        ow = channel.overwrites_for(channel.guild.default_role)
        if ow.connect is False:
            return "🔒 The lounge is already locked."
        ow.connect = False
        await channel.set_permissions(
            channel.guild.default_role, overwrite=ow, reason=f"{AUDIT}: locked by owner"
        )
        return "🔒 Lounge **locked** — nobody new can join. Use **Permit** to let specific people in."

    async def act_unlock(self, channel: discord.VoiceChannel) -> str:
        ow = channel.overwrites_for(channel.guild.default_role)
        if ow.connect is not False:
            return "🔓 The lounge is already unlocked."
        ow.connect = True
        await channel.set_permissions(
            channel.guild.default_role, overwrite=ow, reason=f"{AUDIT}: unlocked by owner"
        )
        return "🔓 Lounge **unlocked** — everyone can join again."

    async def act_ghost(self, channel: discord.VoiceChannel) -> str:
        ow = channel.overwrites_for(channel.guild.default_role)
        if ow.view_channel is False:
            return "👻 The lounge is already hidden."
        ow.view_channel = False
        await channel.set_permissions(
            channel.guild.default_role, overwrite=ow, reason=f"{AUDIT}: hidden by owner"
        )
        return "👻 Lounge **hidden** from the channel list. Only permitted members can find it."

    async def act_reveal(self, channel: discord.VoiceChannel) -> str:
        ow = channel.overwrites_for(channel.guild.default_role)
        if ow.view_channel is not False:
            return "👁️ The lounge is already visible."
        ow.view_channel = True
        await channel.set_permissions(
            channel.guild.default_role, overwrite=ow, reason=f"{AUDIT}: revealed by owner"
        )
        return "👁️ Lounge **visible** in the channel list again."

    async def act_music(self, channel: discord.VoiceChannel, entry: dict) -> str:
        guild = channel.guild
        ow = channel.overwrites_for(guild.default_role)
        owner = guild.get_member(entry.get("owner") or 0)
        if ow.speak is False:
            ow.speak = None
            await channel.set_permissions(
                guild.default_role, overwrite=ow, reason=f"{AUDIT}: music mode disabled"
            )
            for member in list(channel.members):
                if (owner is not None and member.id == owner.id) or member.bot:
                    mo = channel.overwrites_for(member)
                    if mo.speak is True:
                        mo.speak = None
                        overwrite = None if mo.is_empty() else mo
                        with contextlib.suppress(discord.HTTPException):
                            await channel.set_permissions(
                                member, overwrite=overwrite, reason=f"{AUDIT}: music mode disabled"
                            )
            return "🎵 Music mode **off** — everyone can speak again."
        ow.speak = False
        await channel.set_permissions(
            guild.default_role, overwrite=ow, reason=f"{AUDIT}: music mode enabled"
        )
        for member in list(channel.members):
            if (owner is not None and member.id == owner.id) or member.bot:
                mo = channel.overwrites_for(member)
                mo.speak = True
                with contextlib.suppress(discord.HTTPException):
                    await channel.set_permissions(
                        member, overwrite=mo, reason=f"{AUDIT}: music mode speaker"
                    )
        return "🎵 Music mode **on** — everyone except you and the bots is muted."

    async def act_rename(self, channel: discord.VoiceChannel, new_name: str) -> str:
        try:
            await channel.edit(name=new_name, reason=f"{AUDIT}: renamed by owner")
        except discord.HTTPException:
            return "⏳ Discord limits channel renames to **twice every 10 minutes** — try again shortly."
        return f"📝 Lounge renamed to **{discord.utils.escape_markdown(new_name)}**."

    async def act_limit(self, channel: discord.VoiceChannel, value: int) -> str:
        value = max(0, min(99, int(value)))
        await channel.edit(user_limit=value, reason=f"{AUDIT}: user limit changed by owner")
        shown = str(value) if value else "no limit"
        return f"👥 User limit set to **{shown}**."

    async def act_bitrate(self, channel: discord.VoiceChannel, kbps: int) -> str:
        max_kbps = int((channel.guild.bitrate_limit or 384_000) // 1000)
        note = ""
        if kbps > max_kbps:
            kbps = max_kbps
            note = f" (capped to this server's maximum of **{max_kbps}** kbps)"
        await channel.edit(bitrate=kbps * 1000, reason=f"{AUDIT}: bitrate changed by owner")
        return f"🎙️ Lounge bitrate set to **{kbps} kbps**{note}."

    async def act_permit(
        self, channel: discord.VoiceChannel, target: Union[discord.Member, discord.Role]
    ) -> str:
        await channel.set_permissions(
            target,
            overwrite=discord.PermissionOverwrite(view_channel=True, connect=True),
            reason=f"{AUDIT}: permitted by owner",
        )
        return f"✅ {target.mention} can now **see and join** the lounge."

    async def act_reject(
        self, channel: discord.VoiceChannel, target: Union[discord.Member, discord.Role]
    ) -> str:
        await channel.set_permissions(
            target,
            overwrite=discord.PermissionOverwrite(connect=False),
            reason=f"{AUDIT}: rejected by owner",
        )
        disconnected = 0
        if isinstance(target, discord.Member):
            if target.voice is not None and target.voice.channel is not None and target.voice.channel.id == channel.id:
                with contextlib.suppress(discord.HTTPException):
                    await target.move_to(None, reason=f"{AUDIT}: rejected by owner")
                disconnected += 1
        else:
            for member in list(channel.members):
                if target in member.roles:
                    with contextlib.suppress(discord.HTTPException):
                        await member.move_to(None, reason=f"{AUDIT}: rejected by owner")
                    disconnected += 1
        suffix = " and was disconnected" if disconnected else ""
        return f"⛔ {target.mention} is **blocked** from joining the lounge{suffix}."

    async def act_kick(self, channel: discord.VoiceChannel, target: discord.Member) -> str:
        if target.voice is None or target.voice.channel is None or target.voice.channel.id != channel.id:
            return "⚠️ That member isn't in your lounge."
        if target.bot:
            return "⚠️ You can't kick a bot from the lounge."
        await target.move_to(None, reason=f"{AUDIT}: kicked by owner")
        return f"👢 {target.mention} was **kicked** from the lounge (they can rejoin unless you lock or reject them)."

    async def act_transfer(self, channel: discord.VoiceChannel, entry: dict, target: discord.Member) -> str:
        if target.bot:
            return "⚠️ You can't transfer ownership to a bot."
        if target.id == entry.get("owner"):
            return "⚠️ That member already owns this lounge."
        if target.voice is None or target.voice.channel is None or target.voice.channel.id != channel.id:
            return "⚠️ That member needs to be **inside the lounge** to receive ownership."
        await self._transfer_ownership(channel, entry, target, announce=True)
        return f"🔀 Ownership transferred to {target.mention}."

    async def act_claim(self, channel: discord.VoiceChannel, entry: dict, member: discord.Member) -> str:
        if member.id == entry.get("owner"):
            return "⚠️ You already own this lounge."
        if any(m.id == entry.get("owner") for m in channel.members):
            return "⚠️ The owner is still in the lounge — you can't claim it yet."
        try:
            await self._transfer_ownership(channel, entry, member, announce=True)
        except discord.Forbidden:
            return "🚫 I'm missing permissions to do that — ask an admin to check my channel permissions."
        except discord.HTTPException:
            return "⚠️ Discord rejected that action — please try again in a moment."
        return "👑 You are now the **owner** of this lounge."

    async def _do_action(
        self,
        channel: discord.VoiceChannel,
        entry: dict,
        action: str,
        *,
        value=None,
        target: Optional[Union[discord.Member, discord.Role]] = None,
    ) -> str:
        if action == "lock":
            return await self.act_lock(channel)
        if action == "unlock":
            return await self.act_unlock(channel)
        if action == "ghost":
            return await self.act_ghost(channel)
        if action == "reveal":
            return await self.act_reveal(channel)
        if action == "music":
            return await self.act_music(channel, entry)
        if action == "rename":
            name = sanitize_name(value if isinstance(value, str) else "")
            if name is None:
                return "⚠️ Please provide a lounge name between **1 and 100 characters**."
            return await self.act_rename(channel, name)
        if action == "limit":
            number = parse_int(value)
            if number is None or not 0 <= number <= 99:
                return "⚠️ The user limit must be a number from **0** (no limit) to **99**."
            return await self.act_limit(channel, number)
        if action == "bitrate":
            number = parse_int(value)
            if number is None or not 8 <= number <= 384:
                return "⚠️ Bitrate must be a number between **8** and **384** kbps."
            return await self.act_bitrate(channel, number)
        if action in ("permit", "reject", "kick", "transfer"):
            if target is None:
                target = resolve_target(channel.guild, value if isinstance(value, str) else "")
            if target is None:
                return "⚠️ I couldn't find that user or role — try mentioning them or pasting their ID."
            if action == "permit":
                return await self.act_permit(channel, target)
            if action == "reject":
                return await self.act_reject(channel, target)
            if not isinstance(target, discord.Member):
                return "⚠️ That action needs a **member**, not a role."
            if action == "kick":
                if target.id == entry.get("owner"):
                    return "⚠️ You can't kick the lounge owner."
                return await self.act_kick(channel, target)
            return await self.act_transfer(channel, entry, target)
        return "⚠️ Unknown action."

    async def _dispatch_action(
        self,
        channel: discord.VoiceChannel,
        entry: dict,
        action: str,
        *,
        value=None,
        target: Optional[Union[discord.Member, discord.Role]] = None,
    ) -> str:
        try:
            return await self._do_action(channel, entry, action, value=value, target=target)
        except discord.Forbidden:
            return (
                "🚫 I'm missing permissions for that. Ask an admin to check my "
                "**Manage Channels**, **Manage Permissions** and **Move Members** permissions."
            )
        except discord.HTTPException:
            return "⚠️ Discord rejected that action — please try again in a moment."

    # ------------------------------------------------------------------
    # Interaction (button / modal) handlers
    # ------------------------------------------------------------------

    async def _interaction_lounge(
        self, interaction: discord.Interaction
    ) -> Optional[tuple]:
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await self._irespond(interaction, "⚠️ That only works inside a server.")
            return None
        voice = member.voice
        if voice is None or voice.channel is None:
            await self._irespond(
                interaction,
                "🎧 **Join your lounge first** — these buttons control the voice channel you're in.",
            )
            return None
        channel = voice.channel
        entry = await self._get_entry(channel)
        if entry is None:
            await self._irespond(interaction, "❌ This voice channel isn't an **Uncut Private Lounge**.")
            return None
        return channel, entry

    async def handle_panel_action(self, interaction: discord.Interaction, action: str) -> None:
        """Entry point for every non-modal button on the control panel."""
        result = await self._interaction_lounge(interaction)
        if result is None:
            return
        channel, entry = result
        member = interaction.user

        if action == "info":
            embed = await self._info_embed(channel, entry)
            await self._irespond(interaction, embed=embed)
            return
        if action == "claim":
            await self._irespond(interaction, await self.act_claim(channel, entry, member))
            return
        if entry.get("owner") != member.id and not member.guild_permissions.manage_channels:
            await self._irespond(interaction, "🔑 Only the **lounge owner** can do that.")
            return
        message = await self._dispatch_action(channel, entry, action)
        await self._irespond(interaction, message)

    async def handle_modal_submit(self, interaction: discord.Interaction, action: str, value: str) -> None:
        """Entry point for every modal opened from the control panel."""
        result = await self._interaction_lounge(interaction)
        if result is None:
            return
        channel, entry = result
        member = interaction.user
        if entry.get("owner") != member.id and not member.guild_permissions.manage_channels:
            await self._irespond(interaction, "🔑 Only the **lounge owner** can do that.")
            return
        message = await self._dispatch_action(channel, entry, action, value=value)
        await self._irespond(interaction, message)

    # ------------------------------------------------------------------
    # Listeners
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        guild = member.guild
        if guild is None:
            return
        if before.channel is not None and before.channel.id == getattr(after.channel, "id", None):
            return  # mute/deafen/streaming change only

        conf = self.config.guild(guild)
        jtc_ids = set(await conf.channels())
        lounges = await conf.lounges()

        def entry_for(channel) -> Optional[dict]:
            if channel is None:
                return None
            entry = lounges.get(str(channel.id))
            if entry and entry.get("owner"):
                return entry
            return None

        before_channel = before.channel
        after_channel = after.channel
        before_entry = entry_for(before_channel)
        after_entry = entry_for(after_channel)

        # --- Bots: only interesting for music mode (bots may keep speaking). ---
        if member.bot:
            if after_channel is not None and after_entry is not None:
                ow = after_channel.overwrites_for(guild.default_role)
                if ow.speak is False:
                    bo = after_channel.overwrites_for(member)
                    bo.speak = True
                    bo.view_channel = True
                    bo.connect = True
                    with contextlib.suppress(discord.HTTPException):
                        await after_channel.set_permissions(
                            member, overwrite=bo, reason=f"{AUDIT}: music mode speaker (bot)"
                        )
            return

        # --- Member joined a Join to Create channel. ---
        if after_channel is not None and after_channel.id in jtc_ids:
            owned_key = None
            for key, entry in lounges.items():
                if entry.get("owner") == member.id and guild.get_channel(int(key)) is not None:
                    owned_key = key
                    break
            if owned_key is not None and int(owned_key) != after_channel.id:
                # They already own a lounge — bounce them back into it.
                target = guild.get_channel(int(owned_key))
                with contextlib.suppress(discord.HTTPException):
                    await member.move_to(target, reason=f"{AUDIT}: returning owner to their lounge")
                # If they left someone else's lounge on the way, still tidy it up.
                if before_channel is not None and before_entry is not None and before_entry.get("owner") != member.id:
                    await self._handle_leave(member, before_channel, before_entry)
                return
            if owned_key is None:
                await self._create_lounge(member)
                # fall through: leaving a previous lounge is handled below

        await self._sync_member_roles(member)

        # --- Member left a lounge. ---
        if (
            before_channel is not None
            and before_entry is not None
            and (after_channel is None or after_channel.id != before_channel.id)
        ):
            await self._handle_leave(member, before_channel, before_entry)

    async def _handle_leave(
        self, member: discord.Member, channel: discord.VoiceChannel, entry: dict
    ) -> None:
        guild = channel.guild
        conf = self.config.guild(guild)
        humans = [m for m in channel.members if not m.bot]

        if entry.get("owner") == member.id:
            fallback = await conf.fallback()
            if fallback == "delete":
                await self._delete_lounge(channel, entry, reason="owner left (fallback: delete)")
                return
            if fallback == "transfer":
                if humans:
                    await self._transfer_ownership(channel, entry, humans[0], announce=True)
                else:
                    await self._delete_lounge(channel, entry, reason="empty lounge")
                return
            # fallback == "stay"
            if not humans:
                await self._delete_lounge(channel, entry, reason="empty lounge")
            else:
                await self._try_announce(
                    channel,
                    "👑 The lounge owner has left — use the **Claim** button (or `/lounge claim`) to take over.",
                )
            return

        if not humans:
            await self._delete_lounge(channel, entry, reason="empty lounge")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        guild = getattr(channel, "guild", None)
        if guild is None:
            return
        conf = self.config.guild(guild)
        channel_id = channel.id

        jtc = list(await conf.channels())
        if channel_id in jtc:
            jtc.remove(channel_id)
            await conf.channels.set(jtc)

        if await conf.category() == channel_id:
            await conf.category.set(None)

        if await conf.interface_channel() == channel_id:
            await conf.interface_channel.set(None)
            await conf.interface_message.set(None)

        lounges = await conf.lounges()
        key = str(channel_id)
        entry = lounges.get(key)
        if entry is not None:
            members = list(getattr(channel, "members", None) or [])
            async with self._guild_lock(guild.id):
                async with conf.lounges() as L:
                    L.pop(key, None)
            role_ids = {entry["role"]} if entry.get("role") else set()
            await self._sweep_roles(guild, members, role_ids)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None:
            return
        conf = self.config.guild(guild)
        if await conf.interface_message() == payload.message_id:
            await conf.interface_message.set(None)

    # ------------------------------------------------------------------
    # User commands — [p]lounge / /lounge
    # ------------------------------------------------------------------

    @commands.hybrid_group(name="lounge", invoke_without_command=True)
    @commands.guild_only()
    async def lounge(self, ctx: commands.Context) -> None:
        """Control your Uncut Private Lounge."""
        channel = None
        if ctx.author.voice is not None and ctx.author.voice.channel is not None:
            if await self._get_entry(ctx.author.voice.channel) is not None:
                channel = ctx.author.voice.channel
        embed = await self._panel_embed(ctx.guild, owner=ctx.author, channel=channel)
        await self._ctx_send(ctx, embed=embed, view=self._view)

    async def _run_user_action(
        self,
        ctx: commands.Context,
        action: str,
        *,
        value=None,
        target: Optional[Union[discord.Member, discord.Role]] = None,
    ) -> None:
        member = ctx.author
        if member.voice is None or member.voice.channel is None:
            await self._ctx_send(ctx, "🎧 You need to be **inside your lounge** to do that.")
            return
        channel = member.voice.channel
        entry = await self._get_entry(channel)
        if entry is None:
            await self._ctx_send(ctx, "❌ This voice channel isn't an **Uncut Private Lounge**.")
            return
        if action == "claim":
            message = await self.act_claim(channel, entry, member)
            await self._ctx_send(ctx, message)
            return
        if entry.get("owner") != member.id and not member.guild_permissions.manage_channels:
            await self._ctx_send(ctx, "🔑 Only the **lounge owner** can do that.")
            return
        message = await self._dispatch_action(channel, entry, action, value=value, target=target)
        await self._ctx_send(ctx, message)

    @lounge.command(name="panel")
    @commands.guild_only()
    async def lounge_panel(self, ctx: commands.Context) -> None:
        """Get your lounge control panel (with buttons)."""
        channel = None
        if ctx.author.voice is not None and ctx.author.voice.channel is not None:
            if await self._get_entry(ctx.author.voice.channel) is not None:
                channel = ctx.author.voice.channel
        embed = await self._panel_embed(ctx.guild, owner=ctx.author, channel=channel)
        await self._ctx_send(ctx, embed=embed, view=self._view)

    @lounge.command(name="info")
    @commands.guild_only()
    async def lounge_info(self, ctx: commands.Context) -> None:
        """Show details about the lounge you're in."""
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            await self._ctx_send(ctx, "🎧 You need to be inside a lounge to do that.")
            return
        channel = ctx.author.voice.channel
        entry = await self._get_entry(channel)
        if entry is None:
            await self._ctx_send(ctx, "❌ This voice channel isn't an **Uncut Private Lounge**.")
            return
        await self._ctx_send(ctx, embed=await self._info_embed(channel, entry))

    @lounge.command(name="name", aliases=["rename"])
    @commands.guild_only()
    @discord.app_commands.describe(name="The new name for your lounge")
    async def lounge_name(self, ctx: commands.Context, *, name: str) -> None:
        """Rename your lounge (Discord allows this twice per 10 minutes)."""
        await self._run_user_action(ctx, "rename", value=name)

    @lounge.command(name="limit")
    @commands.guild_only()
    @discord.app_commands.describe(limit="How many members may join (0 = no limit)")
    async def lounge_limit(self, ctx: commands.Context, limit: commands.Range[int, 0, 99]) -> None:
        """Set how many members can join your lounge."""
        await self._run_user_action(ctx, "limit", value=limit)

    @lounge.command(name="bitrate")
    @commands.guild_only()
    @discord.app_commands.describe(bitrate="Bitrate in kbps (8–384)")
    async def lounge_bitrate(self, ctx: commands.Context, bitrate: commands.Range[int, 8, 384]) -> None:
        """Set your lounge's audio bitrate."""
        await self._run_user_action(ctx, "bitrate", value=bitrate)

    @lounge.command(name="lock")
    @commands.guild_only()
    async def lounge_lock(self, ctx: commands.Context) -> None:
        """Lock your lounge so nobody new can join."""
        await self._run_user_action(ctx, "lock")

    @lounge.command(name="unlock")
    @commands.guild_only()
    async def lounge_unlock(self, ctx: commands.Context) -> None:
        """Unlock your lounge so anyone can join."""
        await self._run_user_action(ctx, "unlock")

    @lounge.command(name="ghost", aliases=["hide"])
    @commands.guild_only()
    async def lounge_ghost(self, ctx: commands.Context) -> None:
        """Hide your lounge from the channel list."""
        await self._run_user_action(ctx, "ghost")

    @lounge.command(name="unghost", aliases=["reveal"])
    @commands.guild_only()
    async def lounge_unghost(self, ctx: commands.Context) -> None:
        """Reveal your lounge in the channel list again."""
        await self._run_user_action(ctx, "reveal")

    @lounge.command(name="music")
    @commands.guild_only()
    async def lounge_music(self, ctx: commands.Context) -> None:
        """Toggle music mode (mutes everyone but you and the bots)."""
        await self._run_user_action(ctx, "music")

    @lounge.command(name="permit", aliases=["invite"])
    @commands.guild_only()
    @discord.app_commands.describe(user="Member to let into your lounge", role="Role to let into your lounge")
    async def lounge_permit(
        self,
        ctx: commands.Context,
        user: Optional[discord.Member] = None,
        role: Optional[discord.Role] = None,
    ) -> None:
        """Let a specific member or role join your locked lounge."""
        target = user if user is not None else role
        if target is None:
            await self._ctx_send(ctx, "⚠️ Mention a **member** or a **role** to permit.")
            return
        await self._run_user_action(ctx, "permit", target=target)

    @lounge.command(name="reject", aliases=["block"])
    @commands.guild_only()
    @discord.app_commands.describe(user="Member to block", role="Role to block")
    async def lounge_reject(
        self,
        ctx: commands.Context,
        user: Optional[discord.Member] = None,
        role: Optional[discord.Role] = None,
    ) -> None:
        """Block a member or role from your lounge (and disconnect them)."""
        target = user if user is not None else role
        if target is None:
            await self._ctx_send(ctx, "⚠️ Mention a **member** or a **role** to reject.")
            return
        await self._run_user_action(ctx, "reject", target=target)

    @lounge.command(name="kick")
    @commands.guild_only()
    @discord.app_commands.describe(member="Member to disconnect from your lounge")
    async def lounge_kick(self, ctx: commands.Context, member: discord.Member) -> None:
        """Disconnect a member from your lounge (they may rejoin)."""
        await self._run_user_action(ctx, "kick", target=member)

    @lounge.command(name="claim")
    @commands.guild_only()
    async def lounge_claim(self, ctx: commands.Context) -> None:
        """Claim a lounge whose owner has left."""
        await self._run_user_action(ctx, "claim")

    @lounge.command(name="transfer")
    @commands.guild_only()
    @discord.app_commands.describe(member="Member in your lounge to hand ownership to")
    async def lounge_transfer(self, ctx: commands.Context, member: discord.Member) -> None:
        """Transfer ownership of your lounge to another member."""
        await self._run_user_action(ctx, "transfer", target=member)

    @lounge.command(name="role")
    @commands.guild_only()
    @discord.app_commands.describe(role="Role members get while in your lounge (leave empty to clear)")
    async def lounge_role(self, ctx: commands.Context, role: Optional[discord.Role] = None) -> None:
        """Set a role members receive while in your lounge."""
        member = ctx.author
        if member.voice is None or member.voice.channel is None:
            await self._ctx_send(ctx, "🎧 You need to be **inside your lounge** to do that.")
            return
        channel = member.voice.channel
        entry = await self._get_entry(channel)
        if entry is None:
            await self._ctx_send(ctx, "❌ This voice channel isn't an **Uncut Private Lounge**.")
            return
        if entry.get("owner") != member.id and not member.guild_permissions.manage_channels:
            await self._ctx_send(ctx, "🔑 Only the **lounge owner** can do that.")
            return

        conf = self.config.guild(ctx.guild)
        if role is None:
            async with self._guild_lock(ctx.guild.id):
                async with conf.lounges() as L:
                    stored = L.get(str(channel.id))
                    if stored is not None:
                        stored["role"] = None
            await self._sync_members_roles(channel)
            await self._ctx_send(ctx, "🧹 Lounge role cleared and removed from current members.")
            return

        if role.is_default():
            await self._ctx_send(ctx, "⚠️ You can't use the `@everyone` role.")
            return
        if not member.guild_permissions.manage_roles:
            await self._ctx_send(ctx, "🚫 You need the **Manage Roles** permission to set a lounge role.")
            return
        me = ctx.guild.me
        if me is None or not me.guild_permissions.manage_roles or me.top_role <= role:
            await self._ctx_send(ctx, "🚫 I can't assign that role — it needs to be **below my highest role**.")
            return

        async with self._guild_lock(ctx.guild.id):
            async with conf.lounges() as L:
                stored = L.get(str(channel.id))
                if stored is not None:
                    stored["role"] = role.id
        applied = 0
        for m in list(channel.members):
            if role not in m.roles:
                with contextlib.suppress(discord.HTTPException):
                    await m.add_roles(role, reason=f"{AUDIT}: lounge role")
                    applied += 1
        await self._ctx_send(
            ctx,
            f"🎟️ Members now receive {role.mention} while in your lounge (applied to {applied} member(s)).",
        )

    # ------------------------------------------------------------------
    # Admin commands — [p]loungeset / /loungeset
    # ------------------------------------------------------------------

    @commands.hybrid_group(name="loungeset", invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def loungeset(self, ctx: commands.Context) -> None:
        """Configure Uncut Private Lounges for this server."""
        await self._show_settings(ctx)

    async def _show_settings(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        data = await self.config.guild(guild).all()
        lounges = data.get("lounges") or {}
        channels = data.get("channels") or []
        color = int(data.get("color") or 0xD4AF37) & 0xFFFFFF

        category = guild.get_channel(data.get("category") or 0)
        interface = guild.get_channel(data.get("interface_channel") or 0)
        panel_channel = guild.get_channel(data.get("panel_channel") or 0)

        embed = discord.Embed(title="🔊 Uncut Private Lounges — Settings", color=color)
        embed.add_field(
            name="Join to Create",
            value=", ".join(f"<#{c}>" for c in channels) or "*Not set*",
            inline=False,
        )
        embed.add_field(name="Category", value=category.mention if category else "*None*", inline=True)
        embed.add_field(
            name="Interface", value=interface.mention if interface else "*Not set*", inline=True
        )
        embed.add_field(name="Active lounges", value=str(len(lounges)), inline=True)
        preview = discord.utils.escape_markdown(format_channel_name(data.get("name"), ctx.author))
        embed.add_field(
            name="Default name",
            value=f"`{data.get('name')}`\nPreview: **{preview}**",
            inline=False,
        )
        embed.add_field(
            name="Defaults",
            value=(
                f"Bitrate **{data.get('bitrate')} kbps** · "
                f"Limit **{data.get('limit') or '∞'}** · "
                f"Region **{data.get('region') or 'auto'}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="Join role",
            value=f"<@&{data['join_role']}>" if data.get("join_role") else "*None*",
            inline=True,
        )
        embed.add_field(
            name="Owner leaves",
            value={
                "stay": "👑 Lounge stays (claimable)",
                "transfer": "🔀 Given to the first remaining member",
                "delete": "🗑️ Lounge is deleted",
            }.get(data.get("fallback") or "stay", "👑 Lounge stays (claimable)"),
            inline=True,
        )
        embed.add_field(
            name="Owner panels",
            value=f"Sent to {panel_channel.mention}" if panel_channel else "Sent via DM",
            inline=True,
        )
        me = guild.me
        if me is not None:
            gp = me.guild_permissions
            def mark(flag: bool) -> str:
                return "✅" if flag else "❌"
            embed.add_field(
                name="My permissions",
                value=(
                    f"{mark(gp.manage_channels)} Manage Channels\n"
                    f"{mark(gp.move_members)} Move Members\n"
                    f"{mark(gp.manage_roles)} Manage Roles *(join/lounge roles)*\n"
                    f"{mark(gp.embed_links)} Embed Links"
                ),
                inline=True,
            )
        embed.set_footer(text="Uncut Private Lounges")
        await self._ctx_send(ctx, embed=embed, ephemeral=False)

    @loungeset.command(name="setup")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def loungeset_setup(self, ctx: commands.Context) -> None:
        """Create the lounge category, Join to Create channel and control panel."""
        guild = ctx.guild
        me = guild.me
        if me is None or not me.guild_permissions.manage_channels:
            await self._ctx_send(ctx, "🚫 I need the **Manage Channels** permission to set things up.")
            return
        conf = self.config.guild(guild)

        category = await guild.create_category("🔊 Uncut Private Lounges", reason=f"{AUDIT}: setup")
        jtc = await guild.create_voice_channel(
            "➕ Join to Create", category=category, reason=f"{AUDIT}: setup"
        )
        interface = await guild.create_text_channel(
            "lounge-controls", category=category, reason=f"{AUDIT}: setup"
        )
        panel = await interface.send(embed=await self._panel_embed(guild), view=self._view)

        await conf.channels.set([jtc.id])
        await conf.category.set(category.id)
        await conf.interface_channel.set(interface.id)
        await conf.interface_message.set(panel.id)

        embed = discord.Embed(
            title="🔊 Uncut Private Lounges — Ready",
            color=await self._brand_color(guild),
            description=(
                f"➕ {jtc.mention} — join this to spawn a private lounge.\n"
                f"🎛️ {interface.mention} — the button control panel lives here.\n"
                f"📂 Everything is created under **{category.name}**."
            ),
        )
        embed.add_field(
            name="Suggested finishing touches",
            value=(
                "• Lock **#lounge-controls** so the panel stays at the top.\n"
                "• Give me **Move Members** and **Manage Roles** (for join roles).\n"
                "• Run `[p]loungeset settings` anytime to review."
            ),
            inline=False,
        )
        embed.set_footer(text="Uncut Private Lounges")
        await self._ctx_send(ctx, embed=embed, ephemeral=False)

    @loungeset.command(name="joinchannel")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(channel="Voice channel members join to create a lounge (leave empty to list)")
    async def loungeset_joinchannel(
        self, ctx: commands.Context, channel: Optional[discord.VoiceChannel] = None
    ) -> None:
        """Add or remove a Join to Create voice channel."""
        conf = self.config.guild(ctx.guild)
        if channel is None:
            current = list(await conf.channels())
            if not current:
                await self._ctx_send(
                    ctx,
                    "➕ No Join to Create channel is set yet. Pass a voice channel to add one — "
                    "or run `[p]loungeset setup` for a full setup.",
                )
                return
            mentions = ", ".join(f"<#{c}>" for c in current)
            await self._ctx_send(ctx, f"🔊 Join to Create channels: {mentions}")
            return
        current = list(await conf.channels())
        if channel.id in current:
            current.remove(channel.id)
            await conf.channels.set(current)
            await self._ctx_send(ctx, f"➖ {channel.mention} is no longer a Join to Create channel.")
            return
        current.append(channel.id)
        await conf.channels.set(current)
        await self._ctx_send(
            ctx,
            f"➕ {channel.mention} is now a **Join to Create** channel — anyone who joins it "
            "gets their own private lounge.",
        )

    @loungeset.command(name="category")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(category="Category new lounges are created under (leave empty to clear)")
    async def loungeset_category(
        self, ctx: commands.Context, category: Optional[discord.CategoryChannel] = None
    ) -> None:
        """Set the category new lounges are created under."""
        conf = self.config.guild(ctx.guild)
        if category is None:
            await conf.category.set(None)
            await self._ctx_send(ctx, "🧹 New lounges will be created **without a category**.")
            return
        await conf.category.set(category.id)
        await self._ctx_send(ctx, f"📂 New lounges will be created under **{category.name}**.")

    @loungeset.command(name="interface")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(channel="Text channel for the control panel (defaults to this channel)")
    async def loungeset_interface(
        self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None
    ) -> None:
        """Post the lounge control panel in a text channel."""
        target = channel if channel is not None else ctx.channel
        if not isinstance(target, discord.TextChannel):
            await self._ctx_send(ctx, "⚠️ The control panel needs to go in a **text channel**.")
            return
        conf = self.config.guild(ctx.guild)
        old = {"channel": await conf.interface_channel(), "message": await conf.interface_message()}
        panel = await target.send(embed=await self._panel_embed(ctx.guild), view=self._view)
        await self._try_delete_message(old)
        await conf.interface_channel.set(target.id)
        await conf.interface_message.set(panel.id)
        await self._ctx_send(
            ctx,
            f"🎛️ Control panel posted in {target.mention}. Consider locking the channel so the "
            "panel stays at the top.",
        )

    @loungeset.command(name="name")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(name="Default lounge name ({user}, {user.name}, {user.display_name})")
    async def loungeset_name(self, ctx: commands.Context, *, name: str) -> None:
        """Set the default lounge name template."""
        if len(name) > 100:
            await self._ctx_send(ctx, "⚠️ Names are limited to **100 characters**.")
            return
        await self.config.guild(ctx.guild).name.set(name)
        preview = format_channel_name(name, ctx.author)
        await self._ctx_send(
            ctx,
            f"📝 Default lounge name set — new lounges will be named "
            f"**{discord.utils.escape_markdown(preview)}**.",
        )

    @loungeset.command(name="bitrate")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(bitrate="Default bitrate in kbps (8–384)")
    async def loungeset_bitrate(self, ctx: commands.Context, bitrate: commands.Range[int, 8, 384]) -> None:
        """Set the default bitrate for new lounges."""
        await self.config.guild(ctx.guild).bitrate.set(int(bitrate))
        await self._ctx_send(ctx, f"🎙️ New lounges will use a bitrate of **{bitrate} kbps**.")

    @loungeset.command(name="limit")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(limit="Default user limit for new lounges (0 = no limit)")
    async def loungeset_limit(self, ctx: commands.Context, limit: commands.Range[int, 0, 99]) -> None:
        """Set the default user limit for new lounges."""
        await self.config.guild(ctx.guild).limit.set(int(limit))
        shown = str(limit) if limit else "no limit"
        await self._ctx_send(ctx, f"👥 New lounges will cap at **{shown}** members.")

    @loungeset.command(name="region")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(region="Voice region for new lounges (auto follows Discord's routing)")
    async def loungeset_region(self, ctx: commands.Context, region: REGION_CHOICES) -> None:
        """Set the default voice region for new lounges."""
        await self.config.guild(ctx.guild).region.set(None if region == "auto" else region)
        await self._ctx_send(
            ctx,
            f"🌍 New lounges will use region **{region}**."
            if region != "auto"
            else "🌍 New lounges will use **automatic** region routing.",
        )

    @loungeset.command(name="joinrole")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(role="Role members get while in any lounge (leave empty to clear)")
    async def loungeset_joinrole(self, ctx: commands.Context, role: Optional[discord.Role] = None) -> None:
        """Set the role members receive while lounging."""
        conf = self.config.guild(ctx.guild)
        if role is None:
            await conf.join_role.set(None)
            await self._sweep_join_role(ctx.guild)
            await self._ctx_send(ctx, "🧹 Join role cleared (removed from members no longer lounging).")
            return
        if role.is_default():
            await self._ctx_send(ctx, "⚠️ You can't use the `@everyone` role.")
            return
        await conf.join_role.set(role.id)

        me = ctx.guild.me
        can_assign = me is not None and me.guild_permissions.manage_roles and me.top_role > role
        if can_assign:
            for channel_id in await conf.lounges():
                channel = ctx.guild.get_channel(int(channel_id))
                if channel is None:
                    continue
                for m in list(channel.members):
                    if role not in m.roles:
                        with contextlib.suppress(discord.HTTPException):
                            await m.add_roles(role, reason=f"{AUDIT}: join role")
        warn = "" if can_assign else "\n⚠️ **Heads up:** I can't assign that role — move it **below my highest role**."
        await self._ctx_send(ctx, f"🎟️ {role.mention} is now granted while members are in a lounge.{warn}")

    @loungeset.command(name="fallback")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(fallback="What happens when a lounge owner leaves")
    async def loungeset_fallback(self, ctx: commands.Context, fallback: FALLBACK_CHOICES) -> None:
        """Choose what happens when a lounge owner leaves."""
        await self.config.guild(ctx.guild).fallback.set(fallback)
        labels = {
            "stay": "the lounge **stays** and anyone inside can claim it",
            "transfer": "ownership is **handed to the first remaining member**",
            "delete": "the lounge is **deleted immediately**",
        }
        await self._ctx_send(ctx, f"🔀 When an owner leaves: {labels[fallback]}.")

    @loungeset.command(name="sendpanel")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(enabled="Whether new lounge owners get a control panel")
    async def loungeset_sendpanel(self, ctx: commands.Context, enabled: bool) -> None:
        """Toggle sending each new lounge owner a control panel."""
        await self.config.guild(ctx.guild).send_panel.set(enabled)
        state = "sent to" if enabled else "no longer sent to"
        await self._ctx_send(ctx, f"🎛️ Owner control panels are now **{state}** new lounge owners.")

    @loungeset.command(name="panelchannel")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(channel="Channel for owner control panels (leave empty to DM owners)")
    async def loungeset_panelchannel(
        self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None
    ) -> None:
        """Choose where owner control panels are posted."""
        conf = self.config.guild(ctx.guild)
        if channel is None:
            await conf.panel_channel.set(None)
            await self._ctx_send(ctx, "📬 Owner control panels will be **DM'd** to lounge owners.")
            return
        await conf.panel_channel.set(channel.id)
        await self._ctx_send(ctx, f"📬 Owner control panels will be posted in {channel.mention}.")

    @loungeset.command(name="color")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    @discord.app_commands.describe(color="Accent color for lounge embeds, e.g. #D4AF37")
    async def loungeset_color(self, ctx: commands.Context, color: str) -> None:
        """Set the accent color used by the lounge embeds."""
        cleaned = color.strip().lstrip("#").removeprefix("0x")
        if len(cleaned) != 6 or not all(c in "0123456789abcdefABCDEF" for c in cleaned):
            await self._ctx_send(ctx, "⚠️ Give me a six-digit hex color like `#D4AF37`.")
            return
        value = int(cleaned, 16)
        await self.config.guild(ctx.guild).color.set(value)
        await self._ctx_send(
            ctx, embed=discord.Embed(description="🎨 Accent color updated.", color=value)
        )

    @loungeset.command(name="settings", aliases=["showsettings"])
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def loungeset_settings(self, ctx: commands.Context) -> None:
        """Show the current Uncut Private Lounges configuration."""
        await self._show_settings(ctx)

    @loungeset.command(name="purge")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def loungeset_purge(self, ctx: commands.Context) -> None:
        """Delete every active lounge in this server."""
        conf = self.config.guild(ctx.guild)
        lounges = await conf.lounges()
        if not lounges:
            await self._ctx_send(ctx, "🧹 There are no active lounges to delete.")
            return
        confirm = ConfirmView(ctx.author, timeout=60)
        message = await ctx.send(
            f"⚠️ Delete **{len(lounges)}** lounge(s)? Everyone inside will be disconnected.",
            view=confirm,
        )
        confirm.message = message
        await confirm.wait()
        if not confirm.result:
            with contextlib.suppress(discord.HTTPException):
                await message.delete()
            await ctx.send("🚫 Cancelled.")
            return
        deleted = 0
        for key, entry in list((await conf.lounges()).items()):
            channel = ctx.guild.get_channel(int(key))
            if channel is None:
                async with self._guild_lock(ctx.guild.id):
                    async with conf.lounges() as L:
                        L.pop(key, None)
                continue
            await self._delete_lounge(channel, entry, reason="purge requested by an admin")
            deleted += 1
        await ctx.send(f"🧹 Deleted **{deleted}** lounge(s).")

    @loungeset.command(name="reset")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def loungeset_reset(self, ctx: commands.Context) -> None:
        """Delete all lounges and reset this cog's settings for the server."""
        conf = self.config.guild(ctx.guild)
        lounges = await conf.lounges()
        confirm = ConfirmView(ctx.author, timeout=60)
        message = await ctx.send(
            f"⚠️ Reset **{AUDIT}**? This deletes {len(lounges)} lounge(s) and clears all settings.",
            view=confirm,
        )
        confirm.message = message
        await confirm.wait()
        if not confirm.result:
            with contextlib.suppress(discord.HTTPException):
                await message.delete()
            await ctx.send("🚫 Cancelled.")
            return
        interface = {"channel": await conf.interface_channel(), "message": await conf.interface_message()}
        for key, entry in list((await conf.lounges()).items()):
            channel = ctx.guild.get_channel(int(key))
            if channel is not None:
                await self._delete_lounge(channel, entry, reason="reset requested by an admin")
        await self._try_delete_message(interface)
        await conf.clear()
        await ctx.send("♻️ All lounges deleted and settings reset to defaults.")

    @loungeset.command(name="sync")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def loungeset_sync(self, ctx: commands.Context) -> None:
        """Fix lounge roles and remove stale lounge data."""
        guild = ctx.guild
        conf = self.config.guild(guild)
        lounges = await conf.lounges()
        stale = [k for k in lounges if guild.get_channel(int(k)) is None]
        if stale:
            async with self._guild_lock(guild.id):
                async with conf.lounges() as L:
                    for key in stale:
                        L.pop(key, None)
        checked = 0
        for key in list((await conf.lounges()).keys()):
            channel = guild.get_channel(int(key))
            if channel is None:
                continue
            for m in list(channel.members):
                await self._sync_member_roles(m)
                checked += 1
        join_role_id = await conf.join_role()
        swept = 0
        if join_role_id:
            role = guild.get_role(join_role_id)
            if role is not None:
                active_keys = set((await conf.lounges()).keys())
                for m in list(role.members):
                    vc = m.voice.channel if m.voice is not None else None
                    if vc is None or str(vc.id) not in active_keys:
                        await self._sync_member_roles(m)
                        swept += 1
        await self._ctx_send(
            ctx,
            f"🔁 Synced — re-checked **{checked}** lounging member(s), swept **{swept}** role "
            f"holder(s), removed **{len(stale)}** stale entr(ies).",
        )
