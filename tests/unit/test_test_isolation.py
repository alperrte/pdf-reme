import tempfile
from pathlib import Path

from pdf_reme.infrastructure.database import connection


def test_the_suite_never_uses_the_real_profile():
    temporary = Path(tempfile.gettempdir()).resolve()

    for path in (
        Path.home(),
        connection.paths.data_dir,
        Path(connection.engine.url.database),
    ):
        assert path.resolve().is_relative_to(temporary), path
