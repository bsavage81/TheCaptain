from peewee import BigIntegerField, BlobField, BooleanField, CharField, DateField, IntegerField, TextField

from utils.database.__database import BaseModel


class GalleryBlob(BlobField):
    field_type = "LONGBLOB"


class Season(BaseModel):
    guild = BigIntegerField()
    number = IntegerField()
    name = CharField()
    thread = BigIntegerField(null=True)
    current = BooleanField(default=False)
    starts = DateField(null=True)
    ends = DateField(null=True)

    class Meta:
        table_name = "gallery_season"
        indexes = ((("guild", "number"), True), (("guild", "thread"), True))


class Entry(BaseModel):
    guild = BigIntegerField()
    public_id = CharField(max_length=80)
    season = IntegerField()
    source = CharField(max_length=190)
    digest = CharField(max_length=64)
    contributor = CharField(null=True)
    author = BigIntegerField(null=True)
    title = CharField(null=True)
    caption = TextField(null=True)
    posted = DateField(null=True)
    image = GalleryBlob(null=True)
    thumb = GalleryBlob(null=True)
    width = IntegerField()
    height = IntegerField()
    thumb_width = IntegerField()
    thumb_height = IntegerField()
    forum = CharField(default="pending")
    forum_message = BigIntegerField(null=True)
    website = CharField(default="pending")
    removed = BooleanField(default=False)
    remove_forum = BooleanField(default=False)
    published = DateField(null=True)
    attempts = IntegerField(default=0)
    forum_attempts = IntegerField(default=0)
    live = BooleanField(default=False)

    class Meta:
        table_name = "gallery_entry"
        indexes = ((("guild", "source"), True), (("guild", "digest"), True),
                   (("guild", "public_id"), True))


class ImportProgress(BaseModel):
    guild = BigIntegerField()
    realm = CharField(max_length=32)
    status = CharField()
    count = IntegerField(default=0)

    class Meta:
        table_name = "gallery_import_progress"
        indexes = ((("guild", "realm"), True),)


MODELS = (Season, Entry, ImportProgress)
