from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.connection import engine
from pdf_reme.infrastructure.database.errors import NewerDatabaseError

# Model import edilmezse SQLAlchemy tabloyu metadata içinde göremez.
from pdf_reme.infrastructure.database.models.document import Document  # noqa: F401

# Veritabanı şeması değiştiğinde artırılır (SQLite `user_version`).
SCHEMA_VERSION = 1


def init_database() -> None:
    with engine.begin() as connection:
        found = connection.exec_driver_sql("PRAGMA user_version").scalar_one()

        # Şema geriye döndürülmez; eski sürüm yeni veriyi bozabilir.
        if found > SCHEMA_VERSION:
            raise NewerDatabaseError(
                f"Veritabanı şeması {found}, desteklenen {SCHEMA_VERSION}."
            )

        Base.metadata.create_all(bind=connection)

        if found < SCHEMA_VERSION:
            connection.exec_driver_sql(
                f"PRAGMA user_version = {SCHEMA_VERSION}"
            )
