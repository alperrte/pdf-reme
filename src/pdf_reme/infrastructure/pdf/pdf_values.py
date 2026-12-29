"""PDF nesnelerini okurken gereken küçük yardımcılar."""

import pikepdf


def single_item(value):
    """Tek elemanlı diziyi elemanına indirger."""
    if (
        isinstance(value, pikepdf.Array)
        and len(value) == 1
    ):
        return value[0]

    return value
