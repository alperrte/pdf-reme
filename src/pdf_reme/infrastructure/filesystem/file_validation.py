from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from PIL import Image
from pypdf import PdfReader

from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

SUPPORTED_EXTENSIONS = {
    ".pdf": "pdf",
    ".doc": "word",
    ".docx": "word",
    ".ppt": "powerpoint",
    ".pptx": "powerpoint",
    ".xls": "excel",
    ".xlsx": "excel",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
}

# Paketin bu türden sayılması için bulunması gereken bölüm.
_OOXML_MAIN_PARTS = {
    "word": "word/document.xml",
    "powerpoint": "ppt/presentation.xml",
    "excel": "xl/workbook.xml",
}
# Pillow bozuk veride OSError ve ValueError dışında bunları da verir.
_IMAGE_READ_ERRORS = (SyntaxError, Image.DecompressionBombError)


@dataclass(frozen=True)
class FileValidationResult:
    is_valid: bool
    document_type: str | None
    extension: str
    error: str | None = None


def detect_document_type(file_path: str | Path) -> str | None:
    path = Path(file_path)
    return SUPPORTED_EXTENSIONS.get(path.suffix.lower())


def validate_file(
    file_path: str | Path,
    *,
    password: str | None = None,
) -> FileValidationResult:
    """`file_path`'i açıp türüne göre bozuk olup olmadığını denetler.

    `password` yalnızca şifreli bir PDF için önceden (örn. bir parola
    diyaloğuyla) doğrulanmış parolayı geçirmek içindir; hiçbir yere
    yazılmaz, yalnızca bu çağrı süresince bellekte kullanılır. Şifreli
    bir PDF için `password` verilmemişse dosya "encrypted" nedeniyle
    geçersiz sayılır (genel "bozuk dosya" hatasından ayrı tutulur).
    """

    path = Path(file_path)

    if not path.is_file():
        return FileValidationResult(
            is_valid=False,
            document_type=None,
            extension=path.suffix.lower(),
            error="Dosya bulunamadı.",
        )

    extension = path.suffix.lower()
    document_type = detect_document_type(path)

    if document_type is None:
        return FileValidationResult(
            is_valid=False,
            document_type=None,
            extension=extension,
            error="Desteklenmeyen dosya türü.",
        )

    try:
        if document_type == "pdf":
            reader = PdfReader(path)

            if reader.is_encrypted:
                if password is None:
                    return FileValidationResult(
                        is_valid=False,
                        document_type=document_type,
                        extension=extension,
                        error="Şifreli PDF.",
                    )

                reader.decrypt(password)
                len(reader.pages)  # Parola doğru mu (erişilebilirlik kontrolü).

        elif document_type == "image":
            with Image.open(path) as image:
                image.verify()
        elif extension in {".docx", ".pptx", ".xlsx"}:
            _validate_ooxml_file(path, document_type)

    except (*PDF_READ_ERRORS, *_IMAGE_READ_ERRORS):
        return FileValidationResult(
            is_valid=False,
            document_type=document_type,
            extension=extension,
            error="Dosya açılamıyor veya bozuk olabilir.",
        )

    return FileValidationResult(
        is_valid=True,
        document_type=document_type,
        extension=extension,
    )


def _validate_ooxml_file(path: Path, document_type: str) -> None:
    try:
        with ZipFile(path, "r") as archive:
            names = set(archive.namelist())

    except BadZipFile as exc:
        raise ValueError("Geçersiz Office paketi.") from exc

    for part in ("[Content_Types].xml", _OOXML_MAIN_PARTS[document_type]):
        if part not in names:
            raise ValueError(f"Office paketinde {part} yok.")
