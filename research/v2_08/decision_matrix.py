"""V2-00 karar ölçümünün üretim motoruyla koşulması:

    PYTHONPATH=src python research/v2_08/decision_matrix.py [-v]

Durumlar ve doğru cevapları `research/v2_00/decision_matrix.py` kurar; burada
yalnızca düzenleyen motor değişir."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parents[1] / "v2_00"))

import decision_matrix as prototype
from editing_poc import fixtures

from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)


def decide(case: prototype.Case) -> str:
    """Boşsa düzenleme yayınlandı; değilse ret nedeni."""
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        source, output = Path(folder) / "a.pdf", Path(folder) / "b.pdf"
        fixtures.build(source, case.build)

        try:
            with EditingSession(PdfDocumentEditor.open(source)) as session:
                layout = session.page(0).layout
                found = layout.find(prototype.OLD)

                if not found or layout.has_hidden_match(prototype.OLD):
                    return "seçilemedi"

                session.replace(
                    found[0], case.new, policy=FontPolicy.ALLOW_SUBSTITUTE
                )
                session.save_as(output)
        except EditRefusedError as error:
            reasons = " ".join(sorted(item.value for item in error.reasons))

            return reasons if not output.exists() else "ÇIKTI OLUŞTU"

        return "" if output.exists() else "çıktı yok"


if __name__ == "__main__":
    prototype.main(decide)
