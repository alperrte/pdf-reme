"""Kütüphane kayıtlarının zamanı."""

from datetime import datetime


def local_now() -> datetime:
    """Veritabanı sütunları saat dilimi tutmaz; kayıtlar yerel saattir."""
    return datetime.now().astimezone().replace(tzinfo=None)
