"""Bozuk PDF'lerde pypdf'in yükseltebildiği hatalar."""

from pypdf.errors import DependencyError, PyPdfError

# pypdf bozuk yapıda kendi hatasının yanında ham Python hataları da verir.
PDF_READ_ERRORS = (
    PyPdfError,
    DependencyError,
    ArithmeticError,
    AssertionError,
    AttributeError,
    LookupError,
    MemoryError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)
