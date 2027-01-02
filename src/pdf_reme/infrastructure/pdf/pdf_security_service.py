import stringprep
import unicodedata
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import pikepdf
from pypdf import (
    PasswordType,
    PdfReader,
)

from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.infrastructure.pdf.copy_integrity import (
    IncompleteCopyError,
    ensure_complete_copy,
)
from pdf_reme.infrastructure.pdf.page_count import complete_page_count
from pdf_reme.infrastructure.pdf.pdf_source import (
    REPAIR_WARNING,
    ensure_same_content,
    rejecting_unreadable,
)
from pdf_reme.infrastructure.pdf.source_integrity import (
    ensure_readable_source,
)
from pdf_reme.infrastructure.pdf.staged_output import staged_output

_AES_256_REVISION = 6
_MAX_PASSWORD_BYTES = 127
# pikepdf varsayılanı sayfa düzenlemeyi kapatır.
_ALL_PERMISSIONS = pikepdf.Permissions(modify_assembly=True)


@dataclass(frozen=True)
class PdfSecurityResult:
    output_path: Path
    page_count: int
    encrypted: bool
    source_sha256: str


class PdfSecurityService:
    def encrypt(
        self,
        input_path: str | Path,
        output_path: str | Path,
        password: str,
        owner_password: str | None = None,
    ) -> PdfSecurityResult:
        source_path = Path(input_path)
        target_path = Path(output_path)

        self._validate_paths(
            source_path,
            target_path,
        )

        self._validate_password(password)

        owner_password = owner_password or password

        # Yalnızca görünmez karakterlerden oluşan parola boşa iner.
        if not _prepared(password) or not _prepared(owner_password):
            raise ValueError(
                "PDF parolası boş olamaz."
            )

        source_sha256 = calculate_sha256(source_path)

        with rejecting_unreadable():
            reader = PdfReader(str(source_path))
            encrypted = reader.is_encrypted

        if encrypted:
            raise ValueError(
                "PDF zaten şifreli."
            )

        with (
            _open(source_path, None) as source,
            staged_output(target_path) as candidate,
        ):
            with rejecting_unreadable():
                page_count = complete_page_count(reader, source)
                ensure_readable_source(reader, source)

            _write_encrypted(source, candidate, password, owner_password)
            _ensure_verified(source, candidate, password)
            ensure_same_content(source_path, source_sha256)

        return PdfSecurityResult(
            output_path=target_path,
            page_count=page_count,
            encrypted=True,
            source_sha256=source_sha256,
        )

    def decrypt(
        self,
        input_path: str | Path,
        output_path: str | Path,
        password: str,
    ) -> PdfSecurityResult:
        source_path = Path(input_path)
        target_path = Path(output_path)

        self._validate_paths(
            source_path,
            target_path,
        )

        self._validate_password(password)

        source_sha256 = calculate_sha256(source_path)

        with rejecting_unreadable():
            reader = PdfReader(str(source_path))
            encrypted = reader.is_encrypted

        if not encrypted:
            raise ValueError(
                "PDF şifreli değil."
            )

        password_result = reader.decrypt(
            password
        )

        if (
            password_result
            == PasswordType.NOT_DECRYPTED
        ):
            raise ValueError(
                "PDF parolası yanlış."
            )

        with (
            _open(source_path, password) as source,
            staged_output(target_path) as candidate,
        ):
            with rejecting_unreadable():
                page_count = complete_page_count(reader, source)
                ensure_readable_source(reader, source)

            _save(source, candidate, encryption=False)
            _ensure_verified(source, candidate, None)
            ensure_same_content(source_path, source_sha256)

        return PdfSecurityResult(
            output_path=target_path,
            page_count=page_count,
            encrypted=False,
            source_sha256=source_sha256,
        )

    def allows_copying(self, path: str | Path, password: str) -> bool:
        """Belgenin sahibi, bu parolayla açana içeriği kopyalama izni vermiş
        mi?"""
        with rejecting_unreadable(), _open(Path(path), password) as pdf:
            return pdf.owner_password_matched or pdf.allow.extract

    def _validate_paths(
        self,
        source_path: Path,
        output_path: Path,
    ) -> None:
        if not source_path.exists():
            raise FileNotFoundError(
                f"PDF bulunamadı: {source_path}"
            )

        if not source_path.is_file():
            raise ValueError(
                "Kaynak bir dosya olmalıdır."
            )

        if (
            source_path.suffix.lower()
            != ".pdf"
        ):
            raise ValueError(
                "Yalnızca PDF dosyaları "
                "işlenebilir."
            )

        if (
            output_path.suffix.lower()
            != ".pdf"
        ):
            raise ValueError(
                "Çıktı dosyası PDF olmalıdır."
            )

        if (
            source_path.resolve()
            == output_path.resolve()
        ):
            raise ValueError(
                "Kaynak PDF'nin üzerine "
                "yazılamaz."
            )

    def _validate_password(
        self,
        password: str,
    ) -> None:
        if not password:
            raise ValueError(
                "PDF parolası boş olamaz."
            )

        if not password.strip():
            raise ValueError(
                "PDF parolası yalnızca "
                "boşluklardan oluşamaz."
            )


def _write_encrypted(
    source: pikepdf.Pdf, candidate: Path, password: str, owner_password: str
) -> None:
    """SASLprep bazı karakterleri yasaklar; öyle bir parola olduğu gibi
    kullanılır. Hangisinin geçerli olduğunu parolayı deneyen pypdf söyler."""
    for user_form, owner_form in product((_prepared, str), repeat=2):
        _save(
            source,
            candidate,
            encryption=pikepdf.Encryption(
                user=_password_bytes(user_form(password)),
                owner=_password_bytes(owner_form(owner_password)),
                R=_AES_256_REVISION,
                allow=_ALL_PERMISSIONS,
            ),
        )

        if all(
            PdfReader(str(candidate)).decrypt(entered)
            != PasswordType.NOT_DECRYPTED
            for entered in (password, owner_password)
        ):
            return

    raise IncompleteCopyError("Kopya verilen parolayla açılmıyor.")


def _save(
    source: pikepdf.Pdf,
    candidate: Path,
    encryption: pikepdf.Encryption | bool,
) -> None:
    """Bütün nesneler ve akışlar olduğu gibi yazılır."""
    source.save(
        candidate,
        encryption=encryption,
        fix_metadata_version=False,
        compress_streams=False,
    )


def _ensure_verified(
    source: pikepdf.Pdf, candidate: Path, password: str | None
) -> None:
    """Kaynağın içeriğini eksiksiz taşımayan kopya yayınlanmaz."""
    try:
        with _open(candidate, password) as copy:
            if copy.is_encrypted != (password is not None):
                raise IncompleteCopyError("Kopyanın şifreleme durumu yanlış.")

            ensure_complete_copy(source, copy)

            if any(
                REPAIR_WARNING in str(warning)
                for warning in copy.get_warnings()
            ):
                raise IncompleteCopyError("Kopya hatasız okunamadı.")

    # Hasarlı nesnede qpdf ve pikepdf bu hataları verir.
    except (
        pikepdf.PdfError,
        AttributeError,
        LookupError,
        TypeError,
        ValueError,
    ) as error:
        raise IncompleteCopyError("Kopya doğrulanamadı.") from error


def _open(path: Path, password: str | None) -> pikepdf.Pdf:
    if password is None:
        return pikepdf.open(path)

    *forms, last = _password_forms(password)

    for form in forms:
        try:
            return pikepdf.open(path, password=form)
        except pikepdf.PasswordError:
            continue

    return pikepdf.open(path, password=last)


def _password_forms(password: str) -> list[str | bytes]:
    """pypdf parolayı PDF sürümüne göre SASLprep ile sadeleştirir veya
    Latin-1'e çevirir; qpdf ise verildiği gibi dener."""
    return [
        password,
        _prepared(password),
        password.encode("latin-1", errors="ignore"),
    ]


def _prepared(password: str) -> str:
    """SASLprep (RFC 4013) sadeleştirmesi."""
    mapped = "".join(
        " " if stringprep.in_table_c12(character) else character
        for character in password
        if not stringprep.in_table_b1(character)
    )

    return unicodedata.normalize("NFKC", mapped)


def _password_bytes(password: str) -> bytes:
    """qpdf uzun parolayı kendisi kesmez; dosya hiçbir parolayla açılmazdı."""
    return password.encode()[:_MAX_PASSWORD_BYTES]
