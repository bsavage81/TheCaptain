"""Batch gallery changes using GitHub's Git database API."""

import base64
import json
from datetime import datetime, timezone
from hashlib import sha256

import aiohttp

SITE = "https://coastalcraft.github.io"
API = "https://api.github.com/repos/CoastalCraft/coastalcraft.github.io"


def manifest(number):
    return f"assets/seasons/season-{number}/gallery.json"


def page(number):
    return f"{SITE}/worlds/season-{number}/gallery/"


def asset(number, folder, public_id):
    return f"/assets/seasons/season-{number}/{folder}/{public_id}.webp"


class PublishError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Gallery HTTP status {status}")


class Website:
    def __init__(self, session, token):
        self.session = session
        self.headers = {"Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    async def api(self, path, method="GET", **kwargs):
        async with self.session.request(method, API + path, headers=self.headers,
                                        allow_redirects=False, **kwargs) as response:
            if response.status >= 300:
                raise PublishError(response.status)
            return await response.json()

    async def read(self, path, head):
        value = await self.api(f"/contents/{path}", params={"ref": head})
        return json.loads(base64.b64decode(value["content"]))

    async def blob(self, path, data):
        value = await self.api("/git/blobs", "POST",
                               json={"content": base64.b64encode(data).decode(), "encoding": "base64"})
        return dict(path=path.lstrip("/"), mode="100644", type="blob", sha=value["sha"])

    async def publish(self, entries):
        for attempt in range(3):
            head = (await self.api("/git/ref/heads/master"))["object"]["sha"]
            try:
                return await self._publish(head, entries)
            except PublishError as error:
                if error.status not in (409, 422) or attempt == 2:
                    raise
                if (await self.api("/git/ref/heads/master"))["object"]["sha"] == head:
                    raise

    async def _publish(self, head, entries):
        config = await self.read("site-src/seasons.json", head)
        catalogs = {}
        for season in config["seasons"]:
            if not season.get("hasGallery"):
                continue
            number = season["number"]
            document = await self.read(manifest(number), head)
            if document["version"] != 1 or document["season"] != number:
                raise ValueError("Unexpected gallery manifest")
            catalogs[number] = document
        tree = []
        dirty = set()
        results = {}
        today = datetime.now(timezone.utc).date()
        for row in entries:
            if row.season not in catalogs:
                results[row.id] = ("blocked", None)
                continue
            items = catalogs[row.season]["items"]
            existing = next((item for item in items if item["id"] == row.public_id), None)
            if row.removed:
                if existing:
                    items.remove(existing)
                    dirty.add(row.season)
                results[row.id] = ("removed", row.published)
                continue
            if existing:
                if existing["hash"]["sha256"] != row.digest:
                    results[row.id] = ("conflict", None)
                else:
                    results[row.id] = ("published", datetime.fromisoformat(existing["publishedOn"]).date())
                continue
            image = asset(row.season, "gallery", row.public_id)
            thumb = asset(row.season, "thumbnails", row.public_id)
            encoded = sha256(row.image).hexdigest()
            collision = duplicate = False
            for catalog in catalogs.values():
                for item in catalog["items"]:
                    collision |= item["id"] == row.public_id or any(
                        item[key]["path"] in (image, thumb) for key in ("image", "thumbnail"))
                    info = item["hash"]
                    duplicate |= info["sha256"] == row.digest or (
                        info["basis"] == "published" and info["sha256"] == encoded)
            if collision or duplicate:
                results[row.id] = ("conflict" if collision else "duplicate", None)
                continue
            item = dict(id=row.public_id, season=row.season,
                        image=dict(path=image, width=row.width, height=row.height),
                        thumbnail=dict(path=thumb, width=row.thumb_width, height=row.thumb_height),
                        alt=row.title or "Coastal Craft Minecraft screenshot", publishedOn=today.isoformat(),
                        sourceType="realm-story" if row.source.startswith("realm:") else "player-submission",
                        kind="screenshot", hash=dict(sha256=row.digest, basis="original"))
            for field in ("title", "caption", "contributor"):
                if getattr(row, field):
                    item[field] = getattr(row, field)
            if row.posted:
                item["postedOn"] = row.posted.isoformat()
            items.insert(0, item)
            dirty.add(row.season)
            tree.extend([await self.blob(image, row.image), await self.blob(thumb, row.thumb)])
            results[row.id] = ("published", today)
        if not dirty:
            return results
        for number in sorted(dirty):
            data = json.dumps(catalogs[number], indent=2, ensure_ascii=False) + "\n"
            tree.append(await self.blob(manifest(number), data.encode()))
        parent = await self.api(f"/git/commits/{head}")
        new_tree = await self.api("/git/trees", "POST", json={"base_tree": parent["tree"]["sha"], "tree": tree})
        commit = await self.api("/git/commits", "POST", json={
            "message": "Update Coastal Craft galleries", "tree": new_tree["sha"], "parents": [head]})
        await self.api("/git/refs/heads/master", "PATCH", json={"sha": commit["sha"], "force": False})
        return results

    async def deployed(self, row):
        async with self.session.get(f"{SITE}/{manifest(row.season)}",
                                    params={"check": row.public_id}, headers={"Cache-Control": "no-cache"}) as response:
            if response.status != 200:
                return False
            data = await response.json(content_type=None)
        item = next((item for item in data["items"] if item["id"] == row.public_id), None)
        if row.removed:
            return item is None
        if item is None:
            return False
        for field in ("image", "thumbnail"):
            async with self.session.head(SITE + item[field]["path"]) as response:
                if response.status != 200:
                    return False
        return True
