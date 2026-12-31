"""Veritabanı hataları; SQLAlchemy yüklemeden içe aktarılabilir."""


class NewerDatabaseError(RuntimeError):
    """Veritabanını daha yeni bir sürüm yazmış; bu sürüm ona dokunmaz."""
