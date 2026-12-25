"""Discord bot that posts ForexFactory economic-calendar alerts.

Run ``python bot.py --preview`` to test the data feed without a Discord token.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from calendar_source import (
    KNOWN_CURRENCIES,
    CalendarFeed,
    CalendarService,
    Event,
    events_on_local_date,
    filter_events,
    parse_currency_list,
    parse_pair,
)
from config import (
    ConfigStore,
    StateStore,
    WEEKDAY_LABELS,
    WEEKDAY_NAMES,
    validate_digest,
    validate_reminders,
    validate_timezone,
    validate_weekday,
)
from formatting import (
    IMPACT_CHOICES,
    alert_embed,
    build_event_embeds,
    day_title,
    display_currencies,
    display_impact,
    group_embeds,
    release_alert_embed,
    release_summary_embed,
)

load_dotenv()

# Windows consoles default to cp1252, which cannot print the emoji used in
# embeds and previews. Reconfigure before logging is set up.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("forex-bot")

try:
    FEED_TTL_SECONDS = max(60, int(os.getenv("FEED_TTL_SECONDS", "600")))
except ValueError:
    FEED_TTL_SECONDS = 600
GUILD_ID = os.getenv("GUILD_ID", "").strip()


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except ValueError:
        log.warning("Invalid %s; using %d", name, default)
        return default


# Wait this long after the release before looking for the actual value, then
# keep retrying until MAX_WAIT has elapsed. The JSON feed has no actual values,
# so the value is scraped from the HTML calendar on demand.
RELEASE_SUMMARY_DELAY_SECONDS = _env_int(
    "RELEASE_SUMMARY_DELAY_SECONDS", 30, 0
)
RELEASE_SUMMARY_MAX_WAIT_SECONDS = _env_int(
    "RELEASE_SUMMARY_MAX_WAIT_SECONDS", 900, 60
)

feed = CalendarFeed(ttl_seconds=FEED_TTL_SECONDS)
service = CalendarService(feed)
store = ConfigStore()
state = StateStore()


def _tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - never crash on a stored bad timezone
        return ZoneInfo("UTC")


def _schedule_due(now: datetime, tz: ZoneInfo, hhmm: str) -> bool:
    """True during the 15-minute window after a configured HH:MM time."""

    if not hhmm or hhmm == "off":
        return False
    try:
        hour, minute = (int(part) for part in hhmm.split(":", 1))
    except (TypeError, ValueError):
        return False
    local_now = now.astimezone(tz)
    target = local_now.replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    return 0 <= (local_now - target).total_seconds() <= 900


def _env_channel_id() -> int | None:
    raw = os.getenv("ALERT_CHANNEL_ID", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        log.warning("ALERT_CHANNEL_ID is not a valid integer; ignoring it")
        return None


def _resolve_day(raw: str | None, tz: ZoneInfo) -> date:
    text = (raw or "").strip().lower()
    today = datetime.now(timezone.utc).astimezone(tz).date()
    if not text or text == "today":
        return today
    if text == "tomorrow":
        return today + timedelta(days=1)
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            "Date must be YYYY-MM-DD, 'today' or 'tomorrow'."
        ) from exc


def _command_filter(
    pair: str | None, currencies: str | None
) -> set[str] | None:
    if pair:
        return parse_pair(pair)
    if currencies:
        return parse_currency_list(currencies)
    return None


def _released_actual(value: str) -> str:
    cleaned = (value or "").strip()
    if cleaned.lower() in {"", "n/a", "na", "-", "—"}:
        return ""
    return cleaned


def _settings_embed(guild: discord.Guild, settings) -> discord.Embed:
    channel_id = settings.alert_channel_id or _env_channel_id()
    channel = guild.get_channel_or_thread(channel_id) if channel_id else None
    if channel_id and channel is None:
        channel_text = "⚠️ configured channel no longer exists"
    elif channel is not None:
        channel_text = channel.mention
    else:
        channel_text = "not set — use `/setup channel:#your-channel`"

    reminders = (
        ", ".join(f"{m} min" for m in settings.reminder_minutes)
        if settings.reminder_minutes
        else "off"
    )
    digest = settings.digest_time or "off"
    weekly_digest = (
        f"{settings.weekly_digest_time} "
        f"{WEEKDAY_LABELS[settings.weekly_digest_day]}"
        if settings.weekly_digest_time
        else "off"
    )

    embed = discord.Embed(
        title="⚙️ Forex calendar alert settings",
        color=0x5865F2,
    )
    embed.add_field(name="Status", value="✅ Enabled" if settings.enabled else "⛔ Disabled", inline=True)
    embed.add_field(name="Alert channel", value=channel_text, inline=True)
    embed.add_field(name="Timezone", value=settings.timezone, inline=True)
    embed.add_field(name="Currencies", value=display_currencies(settings.currencies), inline=False)
    embed.add_field(name="Minimum impact", value=display_impact(settings.min_impact), inline=True)
    embed.add_field(name="Daily digest", value=digest, inline=True)
    embed.add_field(name="Weekly digest", value=weekly_digest, inline=True)
    embed.add_field(name="Pre-event reminders", value=reminders, inline=True)
    embed.add_field(
        name="Release alert (T-0)",
        value="on" if settings.release_alerts else "off",
        inline=True,
    )
    embed.add_field(
        name="Release summary",
        value="on" if settings.release_summary else "off",
        inline=True,
    )
    embed.set_footer(text="Change these with /setup — e.g. /setup digest:07:30 reminders:15,60")
    return embed


class ForexBot(commands.Bot):
    def __init__(self) -> None:
        super().__init__(command_prefix="!", intents=discord.Intents.default())
        self._synced = False
        self._alert_task: asyncio.Task | None = None

    async def setup_hook(self) -> None:
        await super().setup_hook()
        self._alert_task = asyncio.create_task(self._alert_loop(), name="alerts")

    async def on_ready(self) -> None:
        assert self.user is not None
        log.info("Logged in as %s (%s)", self.user, self.user.id)
        if self._synced:
            return
        self._synced = True

        try:
            if GUILD_ID:
                guild = discord.Object(id=int(GUILD_ID))
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
            else:
                synced = await self.tree.sync()
            log.info("Synced %d slash command(s)", len(synced))
        except Exception:
            log.exception("Slash command sync failed")

    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Re-register slash commands after a kick and re-invite."""

        try:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info(
                "Synced %d slash command(s) to %s", len(synced), guild.name
            )
        except Exception:
            log.exception("Slash command sync failed for %s", guild.name)

    async def channel_for(self, guild: discord.Guild, settings):
        channel_id = settings.alert_channel_id or _env_channel_id()
        if not channel_id:
            return None

        channel = guild.get_channel_or_thread(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden):
                return None
        if getattr(channel, "guild", None) != guild:
            return None
        return channel

    async def send_embeds(self, channel, embeds: list[discord.Embed]) -> None:
        for group in group_embeds(embeds):
            await channel.send(embeds=group)
            await asyncio.sleep(0.5)

    async def _alert_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await self._alert_tick()
            except Exception:
                log.exception("Alert check failed")
            await asyncio.sleep(10)

    async def _alert_tick(self) -> None:
        now = discord.utils.utcnow()

        for guild in self.guilds:
            settings = store.get(guild.id)
            if not settings.enabled or (
                not settings.alert_channel_id and not _env_channel_id()
            ):
                continue

            channel = await self.channel_for(guild, settings)
            if channel is None:
                continue

            tz = _tz(settings.timezone)
            local_now = now.astimezone(tz)
            today = local_now.date()
            tomorrow = today + timedelta(days=1)

            try:
                events = await service.events_for_range(today, tomorrow)
            except Exception:
                log.exception("Could not load calendar for guild %s", guild.id)
                continue

            candidates = [
                event
                for event in events
                if event.when.astimezone(tz).date() in (today, tomorrow)
            ]
            matching = filter_events(
                candidates, settings.currencies, settings.min_impact
            )

            # Pre-event reminders.
            for event in matching:
                for minutes in settings.reminder_minutes:
                    trigger = event.when - timedelta(minutes=minutes)
                    delta = (now - trigger).total_seconds()
                    if 0 <= delta <= 90:
                        key = f"rem:{guild.id}:{event.id}:{minutes}"
                        if not state.seen(key):
                            try:
                                await channel.send(embed=alert_embed(event, minutes))
                                state.mark(key)
                            except discord.HTTPException:
                                log.exception(
                                    "Could not send reminder in guild %s", guild.id
                                )

            # Release-time alert (T-0).
            if settings.release_alerts:
                for event in matching:
                    delta = (now - event.when).total_seconds()
                    if not (0 <= delta <= 90):
                        continue
                    key = f"release:{guild.id}:{event.id}"
                    if state.seen(key):
                        continue
                    try:
                        await channel.send(embed=release_alert_embed(event))
                        state.mark(key)
                    except discord.HTTPException:
                        log.exception(
                            "Could not send release alert in guild %s", guild.id
                        )

            # Post-release summary with the actual value.
            if settings.release_summary:
                oldest = (
                    RELEASE_SUMMARY_DELAY_SECONDS
                    + RELEASE_SUMMARY_MAX_WAIT_SECONDS
                )
                for event in matching:
                    key = f"summary:{guild.id}:{event.id}"
                    if state.seen(key):
                        continue

                    elapsed = (now - event.when).total_seconds()
                    if elapsed < RELEASE_SUMMARY_DELAY_SECONDS:
                        continue
                    if elapsed > oldest:
                        # Too old to be useful after a restart; do not retry.
                        state.mark(key)
                        continue

                    actual = _released_actual(event.actual)
                    forecast = event.forecast
                    previous = event.previous

                    if not actual:
                        try:
                            details = await service.event_details(event)
                        except Exception:
                            log.exception(
                                "Could not fetch actual for %s", event.title
                            )
                            details = None
                        if details is not None:
                            actual = _released_actual(details.actual)
                            forecast = details.forecast or forecast
                            previous = details.previous or previous

                    if not actual:
                        # Actual not published yet; retry on the next tick.
                        continue

                    summary_event = replace(
                        event,
                        actual=actual,
                        forecast=forecast,
                        previous=previous,
                    )
                    try:
                        await channel.send(
                            embed=release_summary_embed(summary_event)
                        )
                        state.mark(key)
                    except discord.HTTPException:
                        log.exception(
                            "Could not send release summary in guild %s", guild.id
                        )

            # Daily digest.  An evening digest previews tomorrow; a morning
            # digest covers the current day.
            if settings.digest_time and _schedule_due(
                now, tz, settings.digest_time
            ):
                hour = int(settings.digest_time.split(":", 1)[0])
                target_day = tomorrow if hour >= 18 else today
                key = (
                    f"digest:{guild.id}:{target_day.isoformat()}:"
                    f"{settings.digest_time}"
                )
                if not state.seen(key):
                    selected = filter_events(
                        events_on_local_date(events, target_day, tz),
                        settings.currencies,
                        settings.min_impact,
                    )
                    try:
                        if selected:
                            await self.send_embeds(
                                channel,
                                build_event_embeds(
                                    day_title(target_day), selected
                                ),
                            )
                        else:
                            label = (
                                "tomorrow"
                                if target_day == tomorrow
                                else "today"
                            )
                            await channel.send(
                                f"📅 No matching events {label} "
                                f"({target_day:%a, %b %d})."
                            )
                        state.mark(key)
                    except discord.HTTPException:
                        log.exception(
                            "Could not send digest in guild %s", guild.id
                        )

            # Weekly digest: the week ahead, posted on the configured weekday.
            if (
                settings.weekly_digest_time
                and local_now.weekday() == settings.weekly_digest_day
                and _schedule_due(now, tz, settings.weekly_digest_time)
            ):
                # A Sunday evening digest starts with the new week on Monday.
                start = (
                    tomorrow if local_now.weekday() == 6 else today
                )
                end = start + timedelta(days=6)
                key = (
                    f"weekly:{guild.id}:{start.isoformat()}:"
                    f"{settings.weekly_digest_time}"
                )
                if not state.seen(key):
                    try:
                        week_events = await service.events_for_range(
                            start, end
                        )
                    except Exception:
                        log.exception(
                            "Could not load calendar for weekly digest in "
                            "guild %s",
                            guild.id,
                        )
                        continue
                    selected = filter_events(
                        [
                            event
                            for event in week_events
                            if event.when > now
                            and start
                            <= event.when.astimezone(tz).date()
                            <= end
                        ],
                        settings.currencies,
                        settings.min_impact,
                    )
                    title = (
                        f"🗓 Week ahead — {start:%a, %b %d} to "
                        f"{end:%a, %b %d}"
                    )
                    try:
                        if selected:
                            await self.send_embeds(
                                channel,
                                build_event_embeds(title, selected),
                            )
                        else:
                            await channel.send(
                                f"🗓 No matching events this week "
                                f"({start:%b %d} – {end:%b %d})."
                            )
                        state.mark(key)
                    except discord.HTTPException:
                        log.exception(
                            "Could not send weekly digest in guild %s",
                            guild.id,
                        )


bot = ForexBot()
tree = bot.tree


@tree.command(name="calendar", description="Show economic calendar events for a day")
@app_commands.describe(
    date="YYYY-MM-DD, 'today' or 'tomorrow' (default: today)",
    pair="Filter by pair, e.g. EURUSD (matches EUR and USD events)",
    currencies="Filter by currencies, e.g. USD,EUR — or 'all'",
    impact="Minimum impact level (default: this server's setting)",
)
@app_commands.choices(impact=IMPACT_CHOICES)
@app_commands.guild_only()
async def calendar_command(
    interaction: discord.Interaction,
    date: Optional[str] = None,
    pair: Optional[str] = None,
    currencies: Optional[str] = None,
    impact: Optional[app_commands.Choice[str]] = None,
) -> None:
    await interaction.response.defer(thinking=True)

    settings = store.get(interaction.guild_id)
    tz = _tz(settings.timezone)
    day = _resolve_day(date, tz)
    currency_filter = _command_filter(pair, currencies)
    if currency_filter is None:
        # No explicit command filter: honour the saved watch list so the
        # on-demand views match the alerts this server receives.
        currency_filter = settings.currencies
    min_impact = impact.value if impact else settings.min_impact

    events = await service.events_for_range(day, day)
    selected = filter_events(
        events_on_local_date(events, day, tz), currency_filter, min_impact
    )
    if not selected:
        await interaction.followup.send(
            f"📅 No matching events on {day:%a, %b %d, %Y}."
        )
        return

    for group in group_embeds(build_event_embeds(day_title(day), selected)):
        await interaction.followup.send(embeds=group)
        await asyncio.sleep(0.4)


@tree.command(name="next", description="Show upcoming economic events")
@app_commands.describe(
    hours="How many hours ahead to look (1-168, default: 24)",
    pair="Filter by pair, e.g. EURUSD",
    currencies="Filter by currencies, e.g. USD,EUR — or 'all'",
    impact="Minimum impact level",
)
@app_commands.choices(impact=IMPACT_CHOICES)
@app_commands.guild_only()
async def next_command(
    interaction: discord.Interaction,
    hours: Optional[int] = 24,
    pair: Optional[str] = None,
    currencies: Optional[str] = None,
    impact: Optional[app_commands.Choice[str]] = None,
) -> None:
    await interaction.response.defer(thinking=True)

    settings = store.get(interaction.guild_id)
    window = max(1, min(hours or 24, 168))
    currency_filter = _command_filter(pair, currencies)
    if currency_filter is None:
        currency_filter = settings.currencies
    min_impact = impact.value if impact else settings.min_impact

    tz = _tz(settings.timezone)
    now = discord.utils.utcnow()
    end = now + timedelta(hours=window)
    events = await service.events_for_range(
        now.astimezone(tz).date(), end.astimezone(tz).date()
    )
    selected = filter_events(
        [event for event in events if now <= event.when <= end],
        currency_filter,
        min_impact,
    )
    if not selected:
        await interaction.followup.send(
            f"⏭ No matching events in the next {window} hours."
        )
        return

    embeds = build_event_embeds(f"⏭ Upcoming events — next {window}h", selected)
    for group in group_embeds(embeds):
        await interaction.followup.send(embeds=group)
        await asyncio.sleep(0.4)


@tree.command(name="week", description="Show the next seven days of economic events")
@app_commands.describe(
    pair="Filter by pair, e.g. EURUSD",
    currencies="Filter by currencies, e.g. USD,EUR — or 'all'",
    impact="Minimum impact level",
)
@app_commands.choices(impact=IMPACT_CHOICES)
@app_commands.guild_only()
async def week_command(
    interaction: discord.Interaction,
    pair: Optional[str] = None,
    currencies: Optional[str] = None,
    impact: Optional[app_commands.Choice[str]] = None,
) -> None:
    await interaction.response.defer(thinking=True)

    settings = store.get(interaction.guild_id)
    tz = _tz(settings.timezone)
    today = datetime.now(timezone.utc).astimezone(tz).date()
    end_day = today + timedelta(days=6)
    currency_filter = _command_filter(pair, currencies)
    if currency_filter is None:
        currency_filter = settings.currencies
    min_impact = impact.value if impact else settings.min_impact

    events = await service.events_for_range(today, end_day)
    selected = filter_events(
        [
            event
            for event in events
            if today <= event.when.astimezone(tz).date() <= end_day
        ],
        currency_filter,
        min_impact,
    )
    if not selected:
        await interaction.followup.send(
            f"🗓 No matching events between {today:%b %d} and {end_day:%b %d}."
        )
        return

    embeds = build_event_embeds(
        f"🗓 Economic calendar — {today:%b %d} to {end_day:%b %d}", selected
    )
    for group in group_embeds(embeds):
        await interaction.followup.send(embeds=group)
        await asyncio.sleep(0.4)


@tree.command(name="pairs", description="How pair filtering works")
async def pairs_command(interaction: discord.Interaction) -> None:
    majors = "EURUSD · GBPUSD · USDJPY · USDCHF · USDCAD · AUDUSD · NZDUSD"
    crosses = (
        "EURGBP · EURJPY · EURCHF · EURAUD · EURCAD · EURNZD · "
        "GBPJPY · GBPCHF · GBPAUD · GBPCAD · GBPNZD · AUDJPY · "
        "AUDCAD · AUDCHF · AUDNZD · CADJPY · CADCHF · CHFJPY · "
        "NZDJPY · NZDCAD · NZDCHF"
    )
    embed = discord.Embed(
        title="💱 Pair filtering",
        description=(
            "Use `pair:EURUSD` with `/calendar`, `/next` or `/week`. "
            "Any six-letter pair works, e.g. `GBPJPY`, `EUR/USD`, `USDTRY`."
        ),
        color=0x5865F2,
    )
    embed.add_field(name="Majors", value=majors, inline=False)
    embed.add_field(name="Crosses", value=crosses, inline=False)
    embed.add_field(
        name="How it works",
        value=(
            "A pair filter matches **both** currencies. `EURUSD` shows every "
            "EUR and USD event, including events that affect the pair indirectly."
        ),
        inline=False,
    )
    embed.add_field(
        name="Currencies",
        value=f"{len(KNOWN_CURRENCIES)} supported codes — you can also pass "
        "`currencies:USD,EUR` instead of a pair.",
        inline=False,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="settings", description="Show this server's alert settings")
@app_commands.guild_only()
async def settings_command(interaction: discord.Interaction) -> None:
    settings = store.get(interaction.guild_id)
    await interaction.response.send_message(
        embed=_settings_embed(interaction.guild, settings), ephemeral=True
    )


@tree.command(name="setup", description="Configure economic calendar alerts")
@app_commands.describe(
    channel="Channel for daily digests and pre-event reminders",
    currencies="Comma-separated currencies, e.g. USD,EUR,GBP — or 'all'",
    impact="Minimum impact level to alert on",
    digest="Daily digest time in HH:MM (24h), or 'off'",
    weekly="Weekly digest time in HH:MM (24h), or 'off'",
    weekly_day="Weekday for the weekly digest",
    reminders="Comma-separated minutes before events, e.g. 15,60 — or 'off'",
    timezone="IANA timezone for digest scheduling, e.g. America/New_York",
    enabled="Turn alerts on or off",
    release_alerts="Send an alert exactly when an event is released",
    release_summary="Send a post-release summary comparing actual vs forecast",
)
@app_commands.choices(
    impact=IMPACT_CHOICES,
    weekly_day=[
        app_commands.Choice(name=label, value=name)
        for name, label in zip(WEEKDAY_NAMES, WEEKDAY_LABELS)
    ],
)
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.guild_only()
async def setup_command(
    interaction: discord.Interaction,
    channel: Optional[discord.TextChannel] = None,
    currencies: Optional[str] = None,
    impact: Optional[app_commands.Choice[str]] = None,
    digest: Optional[str] = None,
    weekly: Optional[str] = None,
    weekly_day: Optional[app_commands.Choice[str]] = None,
    reminders: Optional[str] = None,
    timezone: Optional[str] = None,
    enabled: Optional[bool] = None,
    release_alerts: Optional[bool] = None,
    release_summary: Optional[bool] = None,
) -> None:
    changes: dict = {}

    if channel is not None:
        permissions = channel.permissions_for(interaction.guild.me)
        if not permissions.send_messages or not permissions.embed_links:
            raise ValueError(
                f"I need **Send Messages** and **Embed Links** in {channel.mention}."
            )
        changes["alert_channel_id"] = channel.id
    if currencies is not None:
        changes["currencies"] = parse_currency_list(currencies)
    if impact is not None:
        changes["min_impact"] = impact.value
    if digest is not None:
        changes["digest_time"] = validate_digest(digest)
    if weekly is not None:
        changes["weekly_digest_time"] = validate_digest(weekly)
    if weekly_day is not None:
        changes["weekly_digest_day"] = validate_weekday(weekly_day.value)
    if reminders is not None:
        changes["reminder_minutes"] = validate_reminders(reminders)
    if timezone is not None:
        changes["timezone"] = validate_timezone(timezone)
    if enabled is not None:
        changes["enabled"] = enabled
    if release_alerts is not None:
        changes["release_alerts"] = release_alerts
    if release_summary is not None:
        changes["release_summary"] = release_summary

    if not changes:
        await interaction.response.send_message(
            embed=_settings_embed(interaction.guild, store.get(interaction.guild_id)),
            ephemeral=True,
        )
        return

    updated = store.update(interaction.guild_id, **changes)
    await interaction.response.send_message(
        "✅ Settings saved.",
        embed=_settings_embed(interaction.guild, updated),
        ephemeral=True,
    )


TEST_CHOICES = [
    app_commands.Choice(name="All messages", value="all"),
    app_commands.Choice(name="Pre-event reminder", value="reminder"),
    app_commands.Choice(name="Release alert (T-0)", value="release"),
    app_commands.Choice(name="Release summary", value="summary"),
]


@tree.command(name="test", description="Send test alerts to the configured channel")
@app_commands.describe(
    kind="Which test message(s) to send",
)
@app_commands.choices(kind=TEST_CHOICES)
@app_commands.guild_only()
async def test_command(
    interaction: discord.Interaction,
    kind: Optional[app_commands.Choice[str]] = None,
) -> None:
    # Discord invalidates interaction tokens after 3 seconds; acknowledge first.
    await interaction.response.defer(ephemeral=True, thinking=True)

    settings = store.get(interaction.guild_id)
    channel = await bot.channel_for(interaction.guild, settings)
    if channel is None:
        await interaction.followup.send(
            "No alert channel configured. Use "
            "`/setup channel:#your-channel` first.",
            ephemeral=True,
        )
        return

    selected = kind.value if kind else "all"
    now = discord.utils.utcnow()

    # Deliberately synthetic: a test must not depend on the live calendar or on
    # whichever real event happens to be next.
    base = Event(
        id="test-event",
        title="Test: Non-Farm Employment Change",
        currency="USD",
        when=now + timedelta(minutes=15),
        impact="high",
        forecast="0.2%",
        previous="0.1%",
    )

    embeds: list[discord.Embed] = []

    if selected in {"all", "reminder"}:
        embeds.append(alert_embed(base, 15, test=True))

    if selected in {"all", "release"}:
        embeds.append(
            release_alert_embed(replace(base, when=now), test=True)
        )

    if selected in {"all", "summary"}:
        summary_sample = replace(
            base,
            when=now - timedelta(minutes=2),
            actual="0.4%",
        )
        embeds.append(release_summary_embed(summary_sample, test=True))

    try:
        await channel.send(embeds=embeds)
    except discord.HTTPException as exc:
        raise ValueError(f"Could not send to {channel.mention}: {exc}") from exc

    kind_labels = {
        "all": "reminder + release alert + release summary",
        "reminder": "pre-event reminder",
        "release": "release alert",
        "summary": "release summary",
    }

    message = (
        f"✅ Test message sent to {channel.mention} "
        f"({kind_labels[selected]})."
    )
    await interaction.followup.send(message, ephemeral=True)


@tree.error
async def on_app_command_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
) -> None:
    original = error.original if isinstance(error, app_commands.CommandInvokeError) else error

    if isinstance(original, ValueError):
        message = str(original)
    elif isinstance(error, app_commands.MissingPermissions):
        message = "You need the **Manage Server** permission to use this."
    elif isinstance(error, app_commands.CheckFailure):
        message = "This command can only be used inside a server."
    else:
        command_name = getattr(interaction.command, "name", None)
        log.error(
            "Command /%s failed: %s",
            command_name or interaction.command,
            original,
            exc_info=original,
        )
        message = "Something went wrong. Check the bot logs for details."

    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        log.debug("Could not deliver command error to user", exc_info=True)


async def run_preview(args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=max(1, args.hours))
    try:
        events = await service.events_for_range(now.date(), end.date())
    except Exception as exc:
        print(f"Could not load the calendar: {exc}")
        return 1

    currencies = (
        parse_pair(args.pair)
        if args.pair
        else parse_currency_list(args.currencies)
        if args.currencies
        else None
    )
    selected = filter_events(
        [event for event in events if now <= event.when <= end],
        currencies,
        args.impact,
    )

    print(f"Loaded {len(events)} events (feed + fallback where needed)")
    print(f"Upcoming in {args.hours}h: {len(selected)} matching event(s)\n")
    for event in selected:
        print(
            f"{event.when:%Y-%m-%d %H:%M UTC}  {event.impact.upper():7}  "
            f"{event.currency}  {event.title}"
        )
        if event.forecast or event.previous:
            print(
                f"    forecast: {event.forecast or '—'}   "
                f"previous: {event.previous or '—'}"
            )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="ForexFactory Discord alerts bot")
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Print upcoming calendar events and exit (no Discord token needed)",
    )
    parser.add_argument("--hours", type=int, default=24, help="Preview window in hours")
    parser.add_argument("--pair", help="Preview filter, e.g. EURUSD")
    parser.add_argument("--currencies", help="Preview filter, e.g. USD,EUR")
    parser.add_argument(
        "--impact",
        choices=["all", "low", "medium", "high"],
        default="high",
        help="Preview minimum impact",
    )
    args = parser.parse_args()

    if args.preview:
        raise SystemExit(asyncio.run(run_preview(args)))

    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "DISCORD_TOKEN is missing. Copy .env.example to .env and add your bot token."
        )

    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
