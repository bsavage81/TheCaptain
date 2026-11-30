"""Add gallery-only tables using Captain's existing database connection."""

from peewee import MySQLDatabase

from utils.gallery.models import MODELS, Season
from utils.gallery.service import GUILD, NAMES


def migrate(backend):
    missing = [model for model in MODELS if not model.table_exists()]
    if missing:
        if isinstance(backend, MySQLDatabase):
            backend.execute_sql("SET SESSION default_storage_engine=InnoDB")
        backend.create_tables(missing, safe=True)
    for number, name in enumerate(NAMES, 1):
        Season.get_or_create(guild=GUILD, number=number, defaults={"name": name, "current": number == len(NAMES)})
