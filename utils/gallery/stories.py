"""Ingest eligible screenshots from the existing Realm Stories client."""

import asyncio
import os
from datetime import date
from hashlib import sha256
from urllib.parse import urlsplit

import aiohttp

from utils.realms.activity_history import season_realms
from utils.realms.stories_feed import image_url, story_text, timestamp
from .images import InvalidScreenshot
from .models import Entry, ImportProgress
from .service import GUILD, database


def media(item):
    locations = item.get("gameMediaContentLocators")
    urls = [image_url(location.get("Uri")) for location in locations
            if isinstance(location, dict) and location.get("LocatorType") == "Download"] if isinstance(locations, list) else []
    return list(dict.fromkeys(filter(None, urls))) or list(filter(None, [image_url(item.get("screenshotUri"))]))


async def ingest_feed(gallery, body, realm):
    if os.environ.get("CAPTAIN_GALLERY_STORIES_PUBLIC") != "1":
        return 0
    seasons = await database(gallery.seasons)
    current = gallery.bot.settings["realms"]["selected_realm_id"]
    verified = season_realms(current)
    season = next((item for item in seasons if item.number == 10), None)
    if realm not in verified or not season:
        return 0
    accepted = 0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        for item in body["activityItems"]:
            if not isinstance(item, dict):
                continue
            posted = timestamp(item.get("date"))
            identity = item.get("feedItemId")
            if not posted or not isinstance(identity, str) or not identity:
                continue
            day = posted.date()
            if day < (season.starts or date(2026, 10, 31)) or (season.ends and day > season.ends):
                continue
            if item.get("activityItemType") != "Screenshot" and not item.get("screenshotUri"):
                continue
            author = item.get("authorInfo")
            name = (author.get("modernGamertag") or author.get("name")) if isinstance(author, dict) else None
            for url in media(item):
                path = urlsplit(url)
                media_id = sha256(f"{identity}|{path.netloc}|{path.path}".encode()).hexdigest()
                source = f"realm:{realm}:{media_id}"
                if await database(lambda: Entry.select().where(Entry.guild == GUILD, Entry.source == source).exists()):
                    continue
                try:
                    data = await gallery.remote_image(session, url)
                    entry = await gallery.ingest(season.number, source, data, posted=day,
                                                 contributor=name if isinstance(name, str) and not name.isdecimal() else None,
                                                 caption=story_text(item))
                except InvalidScreenshot:
                    continue
                accepted += entry is not None
                await asyncio.sleep(0.25)
    return accepted


async def initial_import(bot, gallery):
    if os.environ.get("CAPTAIN_GALLERY_STORIES_PUBLIC") != "1":
        return
    cog = bot.get_cog("RealmCommands")
    if cog is None:
        return
    current = bot.settings["realms"]["selected_realm_id"]
    for realm in season_realms(current):
        progress, _ = await database(lambda: ImportProgress.get_or_create(guild=GUILD, realm=realm, defaults={"status": "running"}))
        if progress.status == "complete":
            continue
        old = realm != current
        body = await cog.runtime.club_story_feed(old_realm=old)
        if old:
            from utils.realms.stories_archive import restore_archive
            body = restore_archive(body)
        await ingest_feed(gallery, body, realm)
        count = await database(lambda: Entry.select().where(
            Entry.guild == GUILD, Entry.source.startswith(f"realm:{realm}:")).count())
        await database(ImportProgress.update(status="complete", count=count).where(
            ImportProgress.id == progress.id).execute)
