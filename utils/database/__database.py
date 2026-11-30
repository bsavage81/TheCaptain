"""Captain schema. Importing this module never connects or creates tables."""
import ssl
from utils.core_features.__constants import ROOT
from peewee import AutoField, Model, IntegerField, TextField, BigIntegerField, DatabaseProxy, MySQLDatabase

db = DatabaseProxy()

class BaseModel(Model):
    """Base Model class used for creating new tables."""

    class Meta:
        database = db


class BotData(BaseModel):
    """Stable singleton fields; settings_json is managed by the configuration migration.

    The explicit configuration loader reads that additive column separately, keeping
    this model compatible with pre-consolidation schemas and historical migrations.
    """
    id = AutoField()
    prefix = TextField(default=">")
    bot_id = BigIntegerField(default=0)
    bot_spam_channel_coastal = BigIntegerField(default=0)
    server_id_coastal = BigIntegerField(default=0)


class Administrators(BaseModel):
    """
    Administrators:
    List of users who are whitelisted on the bot.

    `id`: AutoField()
    Database Entry

    `discordID`: BigIntegerField()
    Discord ID

    `TierLevel`: IntegerField()
    TIER LEVEL

    1 - Bot Manager\n
    2 - Admin\n
    3 - Sudo Admin\n
    4 - Owner
    """

    id = AutoField()
    discordID = BigIntegerField(unique=True)
    TierLevel = IntegerField(default=1)


tables = {"administrators": Administrators, "botdata": BotData}


def initialize_database(settings, backend=None):
    if settings.get("bot_type", "STABLE") != "STABLE":
        raise ValueError("Retired deployment configuration cannot initialize production")
    backend = backend if backend is not None else make_database(settings)
    db.initialize(backend)
    with backend.connection_context():
        if set(tables) - set(backend.get_tables()):
            raise ValueError("Captain database tables are missing. Review and run python -m migrations.single_production --apply explicitly before startup.")
        if settings.get("configuration_source") == "database":
            from utils.configuration import read_database_settings
            settings.update(read_database_settings(backend))
        row = ensure_production_row()
        # Daily report checkpoints are additive startup tables, like other bot state.
        # Import lazily because these models inherit BaseModel from this module.
        from utils.realms.daily_models import DailyReport, DailyCollection
        from utils.realms.presence import PresenceSample
        missing_daily = [model for model in (DailyReport, DailyCollection, PresenceSample)
                         if not model.table_exists()]
        if missing_daily:
            if isinstance(backend, MySQLDatabase):
                backend.execute_sql("SET SESSION default_storage_engine=InnoDB")
            backend.create_tables(missing_daily, safe=True)
        if settings.get("Coastal") == 305767872410419211:
            from migrations.gallery import migrate
            migrate(backend)
        if not Administrators.select().exists():
            for owner in settings.get("owner_ids", [306070011028439041]):
                Administrators.get_or_create(discordID=owner, defaults={"TierLevel": 4})
        return row


def is_administrator(user_id, tier=3):
    with db.connection_context():
        return Administrators.select().where(
            (Administrators.discordID == user_id) & (Administrators.TierLevel >= tier)).exists()


class EncryptedMySQLDatabase(MySQLDatabase):
    """Refuse operational queries unless the driver negotiated encrypted transport."""
    def _connect(self):
        connection = super()._connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
                if not cursor.fetchone()[1]:
                    raise ConnectionError("Encrypted database transport is required")
            return connection
        except Exception:
            connection.close()
            raise


def make_database(settings):
    mode = settings.get("database_ssl_mode", "verify_identity")
    if mode not in ("verify_identity", "self_signed"):
        raise ValueError("database_ssl_mode must be verify_identity or self_signed")
    ca = settings.get("database_ssl_ca")
    context = ssl.create_default_context(cafile=str(ROOT / ca) if ca else None)
    if mode == "self_signed":
        # Explicit owner opt-in; transport remains encrypted, peer identity is not verified.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return EncryptedMySQLDatabase(
        settings["database_schema"], host=settings["database_ip"],
        port=int(settings.get("database_port", 3306)),
        user=settings["database_username"], password=settings["database_password"],
        ssl=context, charset="utf8mb4", connect_timeout=10, read_timeout=30, write_timeout=30)


def ensure_production_row():
    """Preserve row 1 exactly; never infer production from a retired deployment."""
    row = BotData.get_or_none(BotData.id == 1)
    if row is not None:
        return row
    if BotData.select().exists():
        raise ValueError("Production BotData row 1 is missing in a nonempty table. Restore the verified production row before startup; no legacy row was copied.")
    if {column.name for column in db.get_columns("botdata")} != set(BotData._meta.fields):
        raise ValueError("Empty legacy BotData schema requires an explicit reviewed migration before startup")
    row, _ = BotData.get_or_create(id=1)
    return row
