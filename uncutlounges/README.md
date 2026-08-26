# 🔊 Uncut Private Lounges

**Uncut Private Lounges** is a [Red-DiscordBot](https://github.com/Cog-Creators/Red-DiscordBot) cog that gives every member their own temporary private voice channel — a **lounge** — controlled through a GUI of buttons and pop-up forms, plus prefix *and* slash commands.

It's feature-compatible with VoiceMaster-style bots (such as [bleed.bot](https://bleed.bot/)'s Voicemaster), rebranded for **Uncut Private Lounges**: *the room is yours.*

---

## ✨ Features

| VoiceMaster feature | Uncut Private Lounges equivalent |
| --- | --- |
| Join to Create channel | `[p]loungeset joinchannel` — multiple channels supported |
| `#interface` channel with buttons | `[p]loungeset interface` — persistent button control panel |
| One-command setup | `[p]loungeset setup` — creates category + JTC + interface channel |
| Redirect channels to a category | `[p]loungeset category` |
| Default name (`{user}` etc.) | `[p]loungeset name` — `{user}`, `{user.name}`, `{user.display_name}` |
| Default bitrate (8–384) | `[p]loungeset bitrate` |
| Default region | `[p]loungeset region` |
| Join role (granted while lounging) | `[p]loungeset joinrole` |
| Per-channel role | `/lounge role` |
| `rename` (10-min Discord limit) | 🔘 Rename button · `/lounge name` |
| `limit` | 🔘 Limit button · `/lounge limit` |
| `lock` / `unlock` | 🔘 Lock / Unlock buttons · `/lounge lock`, `/lounge unlock` |
| `ghost` / `unghost` (hide channel) | 🔘 Ghost / Reveal buttons · `/lounge ghost`, `/lounge unghost` |
| `permit` (member **or role**) | 🔘 Permit button · `/lounge permit` |
| `reject` (block + disconnect) | 🔘 Reject button · `/lounge reject` |
| `claim` (owner left) | 🔘 Claim button · `/lounge claim` |
| `transfer` | 🔘 Transfer button · `/lounge transfer` |
| `music` (mute everyone but owner) | 🔘 Music Mode button · `/lounge music` |
| kick | 🔘 Kick button · `/lounge kick` |
| Auto-delete when empty | ✅ Built-in (plus a background cleanup task) |

Extras on top of parity: per-lounge info embed, owner control panels DM'd/posted on creation, three owner-left fallback modes (`stay` / `transfer` / `delete`), configurable embed accent color, `[p]loungeset sync` role repair, and a permissions self-check in `[p]loungeset settings`.

---

## 📋 Requirements

- **Red-DiscordBot 3.5+** (hybrid commands; tested against 3.5.24 / discord.py 2.7)
- No additional Python packages — everything runs on Red's bundled dependencies.

**Bot permissions** (checked in `[p]loungeset settings`):

| Permission | Needed for |
| --- | --- |
| Manage Channels | creating, editing and deleting lounges |
| Move Members | moving owners into their lounge, kick/reject disconnects |
| Manage Roles | join role & per-lounge role granting |
| Embed Links | the control panel and info embeds |
| View Channels / Connect | seeing and joining the lounges it creates |

Any **join/lounge role** must sit **below the bot's highest role**.

---

## 📥 Installation

### Option A — from a git repo (recommended, enables `[p]cog update`)

Push the `uncutlounges` folder to a repository, then on your bot:

```
[p]repo add your-repo-name https://github.com/you/your-repo
[p]cog install your-repo-name UncutLounges
[p]load uncutlounges
```

### Option B — manual copy

Copy the `uncutlounges` folder into your Red instance's cog path (`[p]finddata` → `<data dir>/cogs/` or the core `redbot/cogs/` directory), then:

```
[p]load uncutlounges
```

---

## 🚀 Quick start

1. `[p]loungeset setup` — creates:
   - 📂 category **🔊 Uncut Private Lounges**
   - ➕ voice channel **Join to Create**
   - 🎛️ text channel **#lounge-controls** containing the pinned button control panel
2. (Optional) Lock **#lounge-controls** so the panel stays at the top — that's exactly what bleed's docs recommend too.
3. Done. Anyone who joins **Join to Create** is moved into their own lounge and receives a personal control panel (DM by default).

The control panel is a **persistent** view — it keeps working across bot restarts, in the interface channel, in owner DMs, and as ephemeral `/lounge panel` responses.

---

## 🎛️ The GUI

Buttons act on **the voice channel the clicker is currently in** — so one panel serves the whole server. Renames, limits, bitrates, permits, rejects, kicks and transfers open a small pop-up form (modal); type a mention, an ID, or a number and submit.

| Button | Action |
| --- | --- |
| 🔒 Lock | Nobody new can join |
| 🔓 Unlock | Everyone can join again |
| 👻 Ghost | Hide the lounge from the channel list |
| 👁️ Reveal | Show it again |
| ℹ️ Info | Owner, creation time, bitrate, limit, members, status |
| 📝 Rename | New name (Discord allows 2 renames / 10 min) |
| 👥 Limit | User limit 0–99 (0 = no limit) |
| 🎙️ Bitrate | 8–384 kbps (capped to your server's boost tier) |
| 🎵 Music Mode | Mutes everyone except the owner (bots stay audible) |
| ✅ Permit | Let a specific member *or role* see & join |
| ⛔ Reject | Block a member/role from joining **and disconnect them** |
| 👢 Kick | Disconnect a member (they can rejoin unless locked/rejected) |
| 🔀 Transfer | Hand ownership to someone in the lounge |
| 👑 Claim | Take over a lounge whose owner has left |

Members with **Manage Channels** can use every control on any lounge.

---

## 💬 Commands

Every command works with your prefix **and** as a slash command (hybrid). All user commands target the lounge you're currently connected to.

### Members — `[p]lounge` / `/lounge`

| Command | Description |
| --- | --- |
| `lounge` / `lounge panel` | Summon the button control panel |
| `lounge info` | Details about the lounge you're in |
| `lounge name <name>` (alias `rename`) | Rename your lounge |
| `lounge limit <0-99>` | Cap how many can join |
| `lounge bitrate <8-384>` | Set audio bitrate |
| `lounge lock` / `lounge unlock` | Close or open the lounge |
| `lounge ghost` / `lounge unghost` | Hide / reveal (aliases: `hide`, `reveal`) |
| `lounge music` | Toggle music mode |
| `lounge permit <member|role>` (alias `invite`) | Allow a member or role in |
| `lounge reject <member|role>` (alias `block`) | Block and disconnect |
| `lounge kick <member>` | Disconnect without blocking |
| `lounge claim` | Claim an abandoned lounge |
| `lounge transfer <member>` | Hand over ownership |
| `lounge role [role]` | Role members get while in *your* lounge (needs your **Manage Roles**) |

### Admins — `[p]loungeset` / `/loungeset` (requires Manage Channels)

| Command | Description |
| --- | --- |
| `loungeset setup` | Create category + Join to Create + interface channel |
| `loungeset joinchannel [voice channel]` | Add/remove a Join to Create channel (blank = list) |
| `loungeset category [category]` | Where new lounges are created (blank = none) |
| `loungeset interface [text channel]` | Post the control panel |
| `loungeset name <template>` | Default name: `{user}`, `{user.name}`, `{user.display_name}` |
| `loungeset bitrate <8-384>` | Default bitrate (kbps) |
| `loungeset limit <0-99>` | Default user limit |
| `loungeset region <region>` | `auto`, `brazil`, `hongkong`, `india`, `japan`, `rotterdam`, `russia`, `singapore`, `south-korea`, `southafrica`, `sydney`, `us-central`, `us-east`, `us-south`, `us-west` |
| `loungeset joinrole [role]` | Role granted while lounging (blank = clear) |
| `loungeset fallback <stay\|transfer\|delete>` | What happens when the owner leaves |
| `loungeset sendpanel <true/false>` | Whether new owners get a control panel |
| `loungeset panelchannel [text channel]` | Where owner panels go (blank = DM) |
| `loungeset color <#hex>` | Embed accent color (default `#D4AF37` gold) |
| `loungeset settings` | Full config + bot permission self-check |
| `loungeset sync` | Re-check lounge roles, drop stale data |
| `loungeset purge` | Delete every active lounge |
| `loungeset reset` | Delete lounges **and** reset all settings |

---

## ⚙️ How it works

1. A member joins a **Join to Create** channel.
2. The bot instantly creates a voice channel (name from the template, default bitrate/limit/region) in the configured category, with overwrites that make the joiner the **owner** — they can even use Discord's own channel editing on it.
3. The bot moves them in and sends them a personal control panel (DM or configured channel).
4. The owner controls it via buttons or commands. Lock/ghost/permit/reject work through real permission overwrites, so Discord itself enforces them.
5. When the last human leaves, the lounge is deleted automatically. If just the *owner* leaves, the configured **fallback** applies:
   - `stay` (default, VoiceMaster-style) — the lounge stays; anyone inside can **claim** it.
   - `transfer` — ownership passes to the first remaining member.
   - `delete` — the lounge is removed immediately.
6. Owners who re-join the Join to Create channel are bounced back to their own lounge instead of spawning a second one.

A background task runs every 5 minutes to remove empty lounges and registry entries whose channels were deleted while the bot was offline.

### Placeholders

| Placeholder | Renders |
| --- | --- |
| `{user}` | display name (nickname if set) |
| `{user.name}` | account username |
| `{user.display_name}` | display name |

---

## 🔧 Troubleshooting

- **Nothing happens when joining Join to Create** → check `[p]loungeset settings`; the bot needs **Manage Channels** and **Move Members**.
- **Buttons say "this isn't an Uncut Private Lounge"** → you must be *inside* your lounge when clicking; the panel controls the channel you're connected to.
- **Join/lounge roles aren't applied** → the role must be **below the bot's top role**; then run `[p]loungeset sync`.
- **Rename fails** → Discord hard-limits channel renames to twice per 10 minutes.
- **Region setting has no effect** → Discord has deprecated manual voice regions in favour of automatic routing; the option is kept for parity and may be ignored by Discord.
- **Stale channels after downtime** → `[p]loungeset sync`, or wait for the cleanup task.

## 🔐 Data & privacy

The cog stores Discord IDs only: lounge ownership, per-lounge role/panel references and guild settings. Registry entries are removed when lounges are deleted; everything for a server can be wiped with `[p]loungeset reset`. No message content or voice data is stored. (Also see `info.json`'s end-user data statement for Red's `[p]mydata` tooling.)

## 📄 License

MIT — do what you like, credit appreciated.
