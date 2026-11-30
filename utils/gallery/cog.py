import io
import logging
from collections import Counter

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.realms.cog import permitted
from .images import InvalidScreenshot, MAX_BYTES
from .models import Entry, ImportProgress, Season
from .service import FORUM, GUILD, Gallery, database, discord_text
from .website import page

log = logging.getLogger(__name__)
NOTICE = "Confirmed screenshots are public. Removal does not erase Git history or previously saved copies."


def candidates(message):
    return [item for item in message.attachments if item.content_type
            and item.content_type.startswith("image/") and item.size <= MAX_BYTES][:10]


class Details(discord.ui.Modal, title="Screenshot details"):
    heading = discord.ui.TextInput(label="Title", required=False, max_length=100)
    caption = discord.ui.TextInput(label="Caption", required=False, max_length=500, style=discord.TextStyle.paragraph)

    def __init__(self, submission):
        super().__init__()
        self.submission = submission
        self.heading.default, self.caption.default = submission.heading, submission.caption

    async def on_submit(self, interaction):
        self.submission.heading = self.heading.value
        self.submission.caption = self.caption.value
        await interaction.response.defer()


class Submission(discord.ui.View):
    def __init__(self, gallery, user, author, attachments, seasons, season, original, reply):
        super().__init__(timeout=600)
        self.gallery, self.user, self.author = gallery, user, author
        self.attachments = {str(item.id): item for item in attachments}
        self.selected = list(self.attachments)
        self.season, self.original, self.reply = season, original, reply
        self.heading = self.caption = ""
        if not original:
            select = discord.ui.Select(placeholder="Season", options=[
                discord.SelectOption(label=f"{item.number}. {item.name}", value=str(item.number),
                                     default=item.number == season) for item in seasons[:25]])
            async def choose(interaction):
                self.season = int(select.values[0])
                await interaction.response.defer()
            select.callback = choose
            self.add_item(select)
        if len(attachments) > 1:
            select_images = discord.ui.Select(placeholder="Screenshots to submit", min_values=1,
                max_values=len(attachments), options=[discord.SelectOption(label=item.filename[:100],
                    value=str(item.id), default=True) for item in attachments])
            async def choose_images(interaction):
                self.selected = list(select_images.values)
                await interaction.response.defer()
            select_images.callback = choose_images
            self.add_item(select_images)

    async def interaction_check(self, interaction):
        return interaction.guild_id == GUILD and interaction.user.id == self.user

    @discord.ui.button(label="Title and caption")
    async def details(self, interaction, button):
        await interaction.response.send_modal(Details(self))

    @discord.ui.button(label="Confirm public publication", style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(content="Recording screenshots…", view=None)
        accepted = duplicates = rejected = 0
        for key in self.selected:
            item = self.attachments[key]
            try:
                original = self.original
                source = f"discord:{original.id}:{item.id}" if original else f"upload:{item.id}"
                row = await self.gallery.ingest(self.season, source, await item.read(),
                    author=self.author.id, contributor=self.author.display_name,
                    title=self.heading, caption=self.caption, posted=(original or interaction).created_at.date(),
                    original_message=original.id if original else None)
                accepted += row is not None
                duplicates += row is None
            except (InvalidScreenshot, discord.HTTPException):
                rejected += 1
        if self.original:
            remaining = await remaining_images(self.original)
            if not remaining:
                reference = self.reply
                if reference and reference.reference and reference.reference.message_id == self.original.id:
                    await reference.edit(view=None)
        if accepted and not self.original:
            await self.gallery.sync(website=False)
        await interaction.edit_original_response(content=f"Submitted {accepted}. Website queued for {accepted}. "
            f"Duplicates {duplicates}. Rejected {rejected}. Check /gallery status for delivery progress.", embeds=[])

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(content="Submission canceled.", embeds=[], view=None)


async def remaining_images(message):
    attachments = candidates(message)
    sources = {f"discord:{message.id}:{item.id}" for item in attachments}
    used = await database(lambda: {row.source for row in Entry.select(Entry.source).where(
        Entry.guild == GUILD, Entry.source.in_(sources))})
    return [item for item in attachments if f"discord:{message.id}:{item.id}" not in used]


class ForumButton(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Submit to Website Gallery", custom_id="captain:gallery:submit", style=discord.ButtonStyle.primary)
    async def submit(self, interaction, button):
        channel = interaction.channel
        reference = interaction.message.reference
        if interaction.guild_id != GUILD or not isinstance(channel, discord.Thread) or channel.parent_id != FORUM or not reference:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            original = await channel.fetch_message(reference.message_id)
        except discord.NotFound:
            await interaction.followup.send("The original message is unavailable.", ephemeral=True)
            return
        if original.author.bot or (interaction.user.id != original.author.id and not permitted(self.cog.bot.settings, interaction)):
            await interaction.followup.send("Only the original contributor or Coastal Operators can submit these screenshots.", ephemeral=True)
            return
        season = next((item.number for item in await database(self.cog.gallery.seasons) if item.thread == channel.id), None)
        attachments = await remaining_images(original)
        if not season or not attachments:
            if season:
                await interaction.message.edit(view=None)
            await interaction.followup.send("No eligible screenshots or verified season mapping.", ephemeral=True)
            return
        await self.cog.preview(interaction, original.author, attachments, season, original, interaction.message)


class Removal(discord.ui.View):
    def __init__(self, cog, row, actor, remove_forum):
        super().__init__(timeout=180)
        self.cog, self.row, self.actor, self.remove_forum = cog, row, actor, remove_forum

    async def interaction_check(self, interaction):
        return interaction.user.id == self.actor and permitted(self.cog.bot.settings, interaction)

    @discord.ui.button(label="Confirm removal", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        self.stop()
        await interaction.response.defer()
        async with self.cog.gallery.lock:
            await database(Entry.update(removed=True, website="pending", live=False, remove_forum=self.remove_forum)
                           .where(Entry.guild == GUILD, Entry.id == self.row.id).execute)
        await interaction.edit_original_response(content="Removal queued and future imports suppressed.", attachments=[], view=None)

    @discord.ui.button(label="Cancel")
    async def cancel(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(content="Removal canceled.", attachments=[], view=None)


class GalleryCog(commands.Cog):
    gallery_group = app_commands.Group(name="gallery", description="Coastal Craft screenshot galleries",
                                       guild_ids=[GUILD])

    def __init__(self, bot):
        self.bot = bot
        self.gallery = Gallery(bot)
        self.forum_view = ForumButton(self)
        self.story_task = None

    async def cog_load(self):
        self.bot.add_view(self.forum_view)
        self.worker.start()

    def cog_unload(self):
        self.worker.cancel()
        if self.story_task is not None:
            self.story_task.cancel()
        self.forum_view.stop()

    def queue_story_feed(self, ingest, body, source):
        import asyncio

        async def run():
            try:
                await ingest(self.gallery, body, source)
            except Exception as error:
                log.warning("Gallery Stories ingestion deferred; category=%s", type(error).__name__)

        if self.story_task is None or self.story_task.done():
            self.story_task = asyncio.create_task(run())

    @commands.Cog.listener()
    async def on_message(self, message):
        channel = message.channel
        if (message.author.bot or message.webhook_id or not isinstance(channel, discord.Thread)
                or message.guild.id != GUILD or channel.parent_id != FORUM or not candidates(message)):
            return
        if any(season.thread == channel.id for season in await database(self.gallery.seasons)):
            await message.reply("Submit selected screenshots to the public gallery.", view=ForumButton(self),
                                allowed_mentions=discord.AllowedMentions.none())

    @tasks.loop(minutes=15)
    async def worker(self):
        try:
            await self.gallery.map_threads()
        except Exception as error:
            log.warning("Gallery thread discovery deferred; category=%s", type(error).__name__)
        try:
            await self.gallery.sync()
        except Exception as error:
            log.warning("Gallery worker deferred; category=%s", type(error).__name__)
        try:
            from .stories import initial_import
            await initial_import(self.bot, self.gallery)
        except Exception as error:
            log.warning("Gallery history import deferred; category=%s", type(error).__name__)

    @worker.before_loop
    async def wait_ready(self):
        await self.bot.wait_until_ready()

    async def preview(self, interaction, author, attachments, season, original=None, reply=None):
        seasons = await database(self.gallery.seasons)
        view = Submission(self.gallery, interaction.user.id, author, attachments, seasons, season, original, reply)
        embeds = [discord.Embed().set_image(url=item.url) for item in attachments]
        await interaction.followup.send(f"{NOTICE}\nContributor: {discord_text(author.display_name)}"
            f" • Season {season}", embeds=embeds, view=view, ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    async def member(self, interaction):
        if interaction.guild_id == GUILD and isinstance(interaction.user, discord.Member) and not interaction.user.pending:
            return True
        await interaction.response.send_message("This command is for Coastal Craft members.", ephemeral=True)
        return False

    async def operator(self, interaction):
        if permitted(self.bot.settings, interaction):
            return True
        await interaction.response.send_message("This command requires the Coastal OP Team role.", ephemeral=True)
        return False

    @gallery_group.command(description="Preview and submit screenshots to the public galleries")
    async def upload(self, interaction: discord.Interaction, screenshot: discord.Attachment,
                     season: int | None = None, screenshot_2: discord.Attachment | None = None,
                     screenshot_3: discord.Attachment | None = None, screenshot_4: discord.Attachment | None = None,
                     screenshot_5: discord.Attachment | None = None):
        if not await self.member(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        seasons = await database(self.gallery.seasons)
        season = season if season is not None else next((item.number for item in seasons if item.current), None)
        attachments = [item for item in (screenshot, screenshot_2, screenshot_3, screenshot_4, screenshot_5) if item]
        if season not in {item.number for item in seasons} or any(item.size > MAX_BYTES for item in attachments):
            await interaction.followup.send("Choose a configured season and screenshots at most 20 MiB each.", ephemeral=True)
            return
        await self.preview(interaction, interaction.user, attachments, season)

    @gallery_group.command(description="Open a season’s website gallery")
    async def view(self, interaction: discord.Interaction, season: int | None = None):
        if not await self.member(interaction):
            return
        seasons = await database(self.gallery.seasons)
        chosen = next((item for item in seasons if item.current), None) if season is None else next(
            (item for item in seasons if item.number == season), None)
        await interaction.response.send_message(page(chosen.number) if chosen else "Season unavailable.", ephemeral=True)

    @gallery_group.command(description="Preview and remove a submitted screenshot")
    async def remove(self, interaction: discord.Interaction, gallery_id: str, remove_forum: bool = False):
        if not await self.operator(interaction):
            return
        row = await database(Entry.get_or_none, (Entry.guild == GUILD) & (Entry.public_id == gallery_id))
        if not row:
            await interaction.response.send_message("Gallery entry unavailable.", ephemeral=True)
            return
        await interaction.response.send_message(NOTICE, file=discord.File(io.BytesIO(row.thumb), filename="preview.webp"),
            ephemeral=True, view=Removal(self, row, interaction.user.id, remove_forum))

    @gallery_group.command(description="Process pending forum and website publishing")
    async def sync(self, interaction: discord.Interaction):
        if not await self.operator(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await self.gallery.sync(), ephemeral=True)

    @gallery_group.command(description="Show gallery delivery, deployment, and import progress")
    async def status(self, interaction: discord.Interaction):
        if not await self.operator(interaction):
            return
        rows = await database(lambda: list(Entry.select(Entry.website, Entry.forum, Entry.live, Entry.published,
            Entry.attempts, Entry.forum_attempts, Entry.removed).where(Entry.guild == GUILD)))
        progress = await database(lambda: list(ImportProgress.select().where(ImportProgress.guild == GUILD)))
        seasons = await database(self.gallery.seasons)
        website = Counter(row.website for row in rows)
        forum = Counter(row.forum for row in rows)
        last = max((row.published for row in rows if row.published), default=None)
        await interaction.response.send_message(
            f"Website {dict(website)} • Forum {dict(forum)}\n"
            f"Deployed {sum(row.live and not row.removed for row in rows)} • Last repository publication {last or 'none'}\n"
            f"Deferred with errors {sum((row.website == 'pending' and row.attempts > 0) or (row.forum == 'pending' and row.forum_attempts > 0) for row in rows)}\n"
            f"History import {', '.join(f'{item.status} ({item.count})' for item in progress) or 'waiting'}\n"
            + "\n".join(f"S{item.number} {item.name} — " + (f"<#{item.thread}>" if item.thread else "unmapped") for item in seasons),
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(GalleryCog(bot))
