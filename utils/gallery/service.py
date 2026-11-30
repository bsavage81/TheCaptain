import asyncio
import io
import logging
import os
import re
from uuid import uuid4

import aiohttp
import discord
from peewee import IntegrityError

from utils.database.__database import db
from .images import MAX_BYTES, InvalidScreenshot, prepare_screenshot
from .models import Entry, Season
from .website import Website

GUILD = 305767872410419211
FORUM = 1069328702401417246
NAMES = ("Coastal Adventures", "Mighty Mesa", "Spawn Dome", "Mesa Plateau",
         "Distant Lands", "Savanna Isles", "Triad Shores", "Coral Crown",
         "Sakura Shores", "The Mighty Mesa Reborn")
log = logging.getLogger(__name__)


def text(value, limit):
    if not value:
        return None
    value = " ".join("".join(char for char in value if char.isprintable() or char.isspace()).split())
    value = re.sub(r"https?://\S+|<[@#][^>]+>|(?<!\w)\d{17,20}(?!\w)", "", value)
    return value[:limit].strip() or None


def discord_text(value):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(value or ""))


def connection(function, *args):
    with db.connection_context():
        return function(*args)


async def database(function, *args):
    return await asyncio.to_thread(connection, function, *args)


class Gallery:
    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()

    @staticmethod
    def seasons():
        return list(Season.select().where(Season.guild == GUILD).order_by(Season.number))

    async def map_threads(self):
        guild = self.bot.get_guild(GUILD)
        forum = guild.get_channel(FORUM) if guild else None
        if not isinstance(forum, discord.ForumChannel):
            return
        threads = {thread.id: thread for thread in forum.threads}
        async for thread in forum.archived_threads(limit=None):
            threads[thread.id] = thread
        for season in await database(self.seasons):
            if season.thread:
                continue
            labels = {season.name.casefold(), f"season {season.number}",
                      f"season {season.number} - {season.name}".casefold()}
            matches = [thread.id for thread in threads.values() if thread.name.casefold().strip() in labels]
            if len(matches) == 1:
                await database(Season.update(thread=matches[0]).where(Season.id == season.id).execute)

    async def ingest(self, season, source, data, *, contributor=None, author=None,
                     title=None, caption=None, posted=None, original_message=None):
        screenshot = await asyncio.to_thread(prepare_screenshot, data)

        def insert():
            try:
                with db.atomic():
                    return Entry.create(
                        guild=GUILD, season=season, source=source,
                        public_id=f"s{season}-{uuid4()}", digest=screenshot.original_hash,
                        contributor=text(contributor, 100), author=author,
                        title=text(title, 100), caption=text(caption, 500), posted=posted,
                        image=screenshot.image.data, width=screenshot.image.width,
                        height=screenshot.image.height, thumb=screenshot.thumbnail.data,
                        thumb_width=screenshot.thumbnail.width, thumb_height=screenshot.thumbnail.height,
                        forum="original" if original_message else "pending",
                        forum_message=original_message)
            except IntegrityError:
                if not Entry.select().where(Entry.guild == GUILD,
                                            (Entry.source == source) | (Entry.digest == screenshot.original_hash)).exists():
                    raise
                return None

        return await database(insert)

    async def remote_image(self, session, url):
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError(f"Screenshot HTTP status {response.status}")
            if response.content_length and response.content_length > MAX_BYTES:
                raise InvalidScreenshot("Screenshot is too large.")
            data = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise InvalidScreenshot("Screenshot is too large.")
            return bytes(data)

    async def forum(self, row, seasons):
        season = seasons.get(row.season)
        if not season or not season.thread:
            return
        thread = self.bot.get_channel(season.thread) or await self.bot.fetch_channel(season.thread)
        if not isinstance(thread, discord.Thread) or thread.parent_id != FORUM or thread.guild.id != GUILD:
            return
        marker = f"Gallery ID: {row.public_id}"
        if row.removed:
            if row.remove_forum and row.forum_message and row.forum == "posted":
                try:
                    message = await thread.fetch_message(row.forum_message)
                    if message.author.id == self.bot.user.id and message.content.endswith(marker):
                        await message.delete()
                except discord.NotFound:
                    pass
            await database(Entry.update(forum="removed").where(Entry.id == row.id).execute)
            return
        if row.forum != "pending":
            return
        # Recover successful sends whose database update was interrupted.
        async for message in thread.history(limit=None):
            if message.author.id == self.bot.user.id and message.content.endswith(marker):
                await database(Entry.update(forum="posted", forum_message=message.id).where(Entry.id == row.id).execute)
                return
        content = "\n".join(filter(None, [discord_text(row.title), discord_text(row.caption),
                                           discord_text(row.contributor), marker]))
        upload = discord.File(io.BytesIO(row.image), filename=row.public_id + ".webp")
        try:
            message = await thread.send(content, file=upload, allowed_mentions=discord.AllowedMentions.none())
        finally:
            upload.close()
        await database(Entry.update(forum="posted", forum_message=message.id).where(Entry.id == row.id).execute)

    async def sync(self, *, website=True):
        async with self.lock:
            seasons = {season.number: season for season in await database(self.seasons)}
            forum_rows = await database(lambda: list(Entry.select().where(Entry.guild == GUILD,
                (Entry.forum == "pending") | (Entry.removed & Entry.remove_forum & (Entry.forum == "posted")))
                .order_by(Entry.forum_attempts, Entry.id).limit(20)))
            for row in forum_rows:
                try:
                    await self.forum(row, seasons)
                except Exception as error:
                    await database(Entry.update(forum_attempts=Entry.forum_attempts + 1).where(Entry.id == row.id).execute)
                    log.warning("Gallery forum operation deferred; category=%s", type(error).__name__)
            if not website:
                return "Forum queue processed. Website publication queued."
            token = os.environ.get("CAPTAIN_GALLERY_GITHUB_TOKEN", "").strip()
            if not token:
                return "Website queue retained. CAPTAIN_GALLERY_GITHUB_TOKEN is missing."
            rows = await database(lambda: list(Entry.select().where(Entry.guild == GUILD,
                Entry.website.in_(("pending", "blocked"))).order_by(Entry.attempts, Entry.id).limit(20)))
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                publisher = Website(session, token)
                if rows:
                    try:
                        result = await publisher.publish(rows)
                    except Exception as error:
                        ids = [row.id for row in rows]
                        await database(Entry.update(attempts=Entry.attempts + 1).where(Entry.id.in_(ids)).execute)
                        log.warning("Gallery website operation deferred; category=%s status=%s",
                                    type(error).__name__, getattr(error, "status", None))
                        return "Website publication failed and remains queued."
                    for row in rows:
                        status, date = result[row.id]
                        await database(Entry.update(website=status, published=date, attempts=Entry.attempts + 1)
                                       .where(Entry.id == row.id).execute)
                verify = await database(lambda: list(Entry.select().where(Entry.guild == GUILD, ~Entry.live,
                    Entry.website.in_(("published", "removed"))).order_by(Entry.id).limit(40)))
                for row in verify:
                    try:
                        live = await publisher.deployed(row)
                    except (aiohttp.ClientError, TimeoutError, ValueError):
                        continue
                    if live:
                        await database(Entry.update(live=True).where(Entry.id == row.id).execute)
            return "Gallery queues processed. Use /gallery status for publication and deployment counts."
