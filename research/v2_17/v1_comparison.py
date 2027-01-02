"""Runs the V1 tools on the same synthetic documents for two source trees.

    python research/v2_17/v1_comparison.py documents <folder>
    PYTHONPATH=<tree>/src python research/v2_17/v1_comparison.py run <folder> <result.json>
    python research/v2_17/v1_comparison.py compare <before.json> <after.json>

Every case records what the user would see: the refusal, or the content of
every file written. Identifiers and dates change at each run and are left out.
"""

import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name, Stream
from PIL import Image

PASSWORD = "gizli-123"
_LETTER = [0, 0, 612, 792]
_CHANGING_KEYS = {"/ID", "/CreationDate", "/ModDate", "/Metadata", "/M"}


def _page(pdf, text="Deneme metni 123", size=_LETTER, draw="", **entries):
    resources = Dictionary(
        Font=Dictionary(
            F1=Dictionary(
                Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
            )
        )
    )
    content = f"{draw} BT /F1 18 Tf 72 700 Td ({text}) Tj ET".encode()
    page = pdf.make_indirect(
        Dictionary(
            Type=Name.Page,
            MediaBox=Array(size),
            Resources=resources,
            Contents=Stream(pdf, content),
            **entries,
        )
    )
    pdf.pages.append(pikepdf.Page(page))

    return pdf.pages[-1].obj


def _photo(mode="RGB", size=(900, 1200)):
    rows, columns = np.mgrid[0 : size[1], 0 : size[0]]
    noise = np.random.default_rng(7).integers(0, 24, (size[1], size[0], 3))
    values = np.stack([rows // 6, columns // 5, (rows + columns) // 9], axis=-1)

    return Image.fromarray(((values + noise) % 256).astype(np.uint8)).convert(mode)


def _scan(size=(1240, 1754)):
    pixels = np.full((size[1], size[0], 3), (236, 228, 205), np.uint8)
    pixels[200:1500:60, 150:1090] = (40, 40, 60)
    pixels[201:1501:60, 150:1090] = (40, 40, 60)

    return Image.fromarray(pixels)


def _image_page(pdf, image, filtered=True):
    page = _page(pdf, draw="q 612 0 0 792 0 0 cm /Im0 Do Q")
    space = {"RGB": Name.DeviceRGB, "L": Name.DeviceGray, "CMYK": Name.DeviceCMYK}
    entries = {
        "Type": Name.XObject,
        "Subtype": Name.Image,
        "Width": image.width,
        "Height": image.height,
        "BitsPerComponent": 8,
        "ColorSpace": space[image.mode],
    }

    if filtered:
        data = io.BytesIO()
        image.save(data, "JPEG", quality=92)
        entries["Filter"] = Name.DCTDecode
        stream = Stream(pdf, data.getvalue(), **entries)
    else:
        stream = Stream(pdf, image.tobytes(), **entries)

    page.Resources.XObject = Dictionary(Im0=pdf.make_indirect(stream))


def _plain(pdf):
    _page(pdf)


def _five_pages(pdf):
    for number in range(1, 6):
        _page(pdf, f"Sayfa {number}")


def _rotated(pdf):
    for angle in (90, 180, 270):
        _page(pdf, f"Derece {angle}", Rotate=angle)


def _cropped(pdf):
    _page(pdf, CropBox=Array([50, 60, 500, 740]))


def _shifted(pdf):
    _page(pdf, size=[-100, -50, 512, 742])


def _large_unit(pdf):
    _page(pdf, UserUnit=2)


def _mixed_sizes(pdf):
    _page(pdf, size=[0, 0, 842, 595])
    _page(pdf, size=[0, 0, 298, 420])


def _inherited(pdf):
    _page(pdf)
    _page(pdf, "İkinci".encode("ascii", "ignore").decode())
    root = pdf.Root.Pages
    root.MediaBox = Array(_LETTER)
    root.Resources = pdf.pages[0].obj.Resources

    for page in pdf.pages:
        del page.obj["/MediaBox"]
        del page.obj["/Resources"]


def _photo_page(pdf):
    _image_page(pdf, _photo())


def _raw_photo(pdf):
    _image_page(pdf, _photo(size=(500, 700)), filtered=False)


def _ink_photo(pdf):
    _image_page(pdf, _photo("CMYK"))


def _scanned(pdf):
    _image_page(pdf, _scan())
    _image_page(pdf, _scan().convert("L"))


def _shared_photo(pdf):
    _image_page(pdf, _photo())
    shared = pdf.pages[0].obj.Resources.XObject

    for _ in range(2):
        page = _page(pdf, draw="q 300 0 0 400 80 100 cm /Im0 Do Q")
        page.Resources.XObject = shared


def _coloured(pdf):
    _page(pdf, draw="1 0 0 rg 100 100 200 80 re f 0 0 1 RG 4 w 50 50 m 500 400 l S")


def _form_field(pdf):
    page = _page(pdf)
    field = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Tx,
            T="ad",
            V="Ali",
            Rect=Array([72, 500, 272, 530]),
            P=page,
        )
    )
    page.Annots = Array([field])
    pdf.Root.AcroForm = Dictionary(Fields=Array([field]), NeedAppearances=True)


def _linked(pdf):
    first = _page(pdf, "Baslangic")
    second = _page(pdf, "Hedef")
    first.Annots = Array(
        [
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Link,
                Rect=Array([72, 690, 200, 720]),
                Dest=Array([second, Name.Fit]),
            )
        ]
    )

    with pdf.open_outline() as outline:
        outline.root.append(pikepdf.OutlineItem("Hedef", 1))


def _nested_form(pdf):
    page = _page(pdf, draw="q 1 0 0 1 40 40 cm /Fm0 Do Q")
    form = Stream(pdf, b"0.2 0.6 0.3 rg 0 0 120 60 re f")
    form.Type, form.Subtype = Name.XObject, Name.Form
    form.BBox = Array([0, 0, 120, 60])
    page.Resources.XObject = Dictionary(Fm0=pdf.make_indirect(form))


def _signed(pdf):
    _page(pdf)
    signature = pdf.make_indirect(
        Dictionary(
            Type=Name.Sig,
            Filter=Name("/Adobe.PPKLite"),
            ByteRange=Array([0, 10, 20, 10]),
            Contents=pikepdf.String("imza"),
        )
    )
    field = pdf.make_indirect(
        Dictionary(FT=Name.Sig, T="imza", V=signature, Rect=Array([0, 0, 0, 0]))
    )
    pdf.Root.AcroForm = Dictionary(Fields=Array([field]), SigFlags=3)


_BUILT = {
    "duz": _plain,
    "bes-sayfa": _five_pages,
    "dondurulmus": _rotated,
    "kirpilmis": _cropped,
    "kaymis-kutu": _shifted,
    "buyuk-birim": _large_unit,
    "karisik-boyut": _mixed_sizes,
    "devralinan": _inherited,
    "fotograf": _photo_page,
    "ham-fotograf": _raw_photo,
    "cmyk-fotograf": _ink_photo,
    "tarama": _scanned,
    "ortak-fotograf": _shared_photo,
    "renkli-cizim": _coloured,
    "form-alani": _form_field,
    "baglantili": _linked,
    "ic-ice": _nested_form,
    "imzali": _signed,
}


def write_documents(folder):
    folder.mkdir(parents=True, exist_ok=True)

    for name, build in _BUILT.items():
        with pikepdf.new() as pdf:
            build(pdf)
            pdf.save(folder / f"{name}.pdf", deterministic_id=True)

    with pikepdf.open(folder / "bes-sayfa.pdf") as pdf:
        pdf.save(
            folder / "sifreli.pdf",
            encryption=pikepdf.Encryption(owner="sahip", user=PASSWORD),
        )

    whole = (folder / "bes-sayfa.pdf").read_bytes()
    (folder / "yarim.pdf").write_bytes(whole[: len(whole) // 2])
    (folder / "pdf-degil.pdf").write_bytes(b"Bu bir PDF degil.")


def _page_count(source):
    """A file that cannot be read still reaches the tool, which refuses it."""
    try:
        with pikepdf.open(source, password=PASSWORD) as pdf:
            return len(pdf.pages)
    except pikepdf.PdfError:
        return 1


def _operations():
    from pdf_reme.application.bates.options import (
        BatesFormat,
        BatesOptions,
        BatesPosition,
        BatesStyle,
        PageScope,
    )
    from pdf_reme.application.bates.plan import plan_numbers
    from pdf_reme.application.color_mode import ColorMode
    from pdf_reme.application.compression.options import (
        CompressionProfile,
        PdfCompressionOptions,
    )
    from pdf_reme.application.enhancement.options import (
        EdgeMode,
        EnhancementProfile,
        ImageAdjustments,
        ScanEnhancementOptions,
    )
    from pdf_reme.infrastructure.conversion.pdf_to_image_service import (
        PdfToImageService,
    )
    from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline
    from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
        PdfEnhancementPipeline,
    )
    from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
        PdfCompressionPipeline,
    )
    from pdf_reme.infrastructure.pdf.pdf_merge_service import PdfMergeService
    from pdf_reme.infrastructure.pdf.pdf_security_service import (
        PdfSecurityService,
    )
    from pdf_reme.infrastructure.pdf.pdf_split_service import PdfSplitService

    split, merge, security = PdfSplitService(), PdfMergeService(), PdfSecurityService()

    def compress(profile, low, high, quality, **rest):
        options = PdfCompressionOptions(
            CompressionProfile(profile), low, high, quality, **rest
        )

        return lambda source, out: PdfCompressionPipeline().compress(
            source, out / "c.pdf", options
        )

    def number(options):
        def run(source, out):
            plan = plan_numbers([_page_count(source)], options)

            return PdfBatesPipeline().number(source, out / "n.pdf", plan[0], options)

        return run

    def enhance(options):
        return lambda source, out: PdfEnhancementPipeline().enhance(
            source, out / "e.pdf", options
        )

    def together(order):
        def run(source, out):
            other = source.with_name("bes-sayfa.pdf")
            files = [source, other][::order]

            return merge.merge(files, out / "m.pdf")

        return run

    styled = BatesOptions(
        format=BatesFormat(prefix="DOSYA-", suffix="-Ş", digits=4),
        style=BatesStyle(
            position=BatesPosition.TOP_LEFT,
            bold=True,
            background=(255, 255, 0),
            scale_with_page=True,
            avoid_overlap=True,
        ),
        start=7,
        scope=PageScope.ODD,
    )
    manual = ScanEnhancementOptions(
        profile=EnhancementProfile.CUSTOM,
        adjustments=ImageAdjustments(
            color_mode=ColorMode.BLACK_WHITE, background=60, contrast=20
        ),
        edges=EdgeMode.CROP,
        allow_page_raster=True,
    )

    return {
        "sayfa-ayir": lambda s, o: split.extract_pages(s, [1], o / "x.pdf"),
        "olmayan-sayfa": lambda s, o: split.extract_pages(s, [99], o / "x.pdf"),
        "ikiye-bol": lambda s, o: split.split_into_parts(s, 2, o),
        "gruplara-bol": lambda s, o: split.split_by_groups(s, [[1], [2, 1]], o),
        "birlestir-once": together(1),
        "birlestir-sonra": together(-1),
        "sifrele": lambda s, o: security.encrypt(s, o / "k.pdf", PASSWORD),
        "sifre-coz": lambda s, o: security.decrypt(s, o / "a.pdf", PASSWORD),
        "yanlis-parola": lambda s, o: security.decrypt(s, o / "a.pdf", "yanlis"),
        "sikistir-hafif": compress("light", 200, 250, 88),
        "sikistir-dengeli": compress("balanced", 130, 170, 75),
        "sikistir-guclu": compress("strong", 72, 110, 50),
        "sikistir-gri": compress(
            "balanced", 130, 170, 75, color_mode=ColorMode.GRAYSCALE
        ),
        "sikistir-siyah-beyaz": compress(
            "balanced", 130, 170, 75, color_mode=ColorMode.BLACK_WHITE
        ),
        "numarala": number(BatesOptions()),
        "numarala-bicimli": number(styled),
        "iyilestir": enhance(ScanEnhancementOptions()),
        "iyilestir-elle": enhance(manual),
        "resme-cevir": lambda s, o: PdfToImageService().convert_to_jpg(
            s, o, "r", dpi=72
        ),
    }


def _digest(value, seen):
    """A value in words that do not depend on object numbers."""
    if isinstance(value, pikepdf.Object) and value.is_indirect:
        if value.objgen in seen:
            return f"#{seen[value.objgen]}"

        seen[value.objgen] = len(seen)

    if isinstance(value, Stream):
        entries = _entries(value.stream_dict, seen)

        return [entries, hashlib.sha256(value.read_raw_bytes()).hexdigest()]

    if isinstance(value, Dictionary):
        return _entries(value, seen)

    if isinstance(value, Array):
        return [_digest(item, seen) for item in value]

    return repr(value) if isinstance(value, pikepdf.Object) else str(value)


def _entries(values, seen):
    return {
        key: _digest(values[key], seen)
        for key in sorted(values.keys())
        if key not in _CHANGING_KEYS
    }


def _described(path):
    if path.suffix != ".pdf":
        return hashlib.sha256(path.read_bytes()).hexdigest()

    with pikepdf.open(path, password=PASSWORD) as pdf:
        text = json.dumps(_digest(pdf.Root, {}), sort_keys=True)
        info = _entries(pdf.docinfo, {})

        return {
            "pages": len(pdf.pages),
            "encrypted": pdf.is_encrypted,
            "info": info,
            "content": hashlib.sha256(text.encode()).hexdigest(),
        }


def _case(operation, source):
    before = source.read_bytes()

    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)

        try:
            operation(source, out)
            error = None
        except Exception as failure:  # noqa: BLE001 - a refusal is a result
            message = str(failure).replace(folder, "<cikti>")
            message = message.replace(str(source.parent), "<kaynak>")
            error = [type(failure).__name__, message]

        # Renaming a file that is still open fails on Windows.
        moved = source.with_suffix(".tasindi")
        source.rename(moved)
        moved.rename(source)

        return {
            "error": error,
            "files": {
                path.name: _described(path)
                for path in sorted(out.rglob("*"))
                if path.is_file()
            },
            "source_unchanged": source.read_bytes() == before,
        }


def run(folder, result):
    from PySide6.QtGui import QGuiApplication

    application = QGuiApplication([])
    cases = {
        f"{name} | {source.stem}": _case(operation, source)
        for name, operation in _operations().items()
        for source in sorted(folder.glob("*.pdf"))
    }
    application.quit()
    result.write_text(
        json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    written = sum(bool(case["files"]) for case in cases.values())
    print(f"{len(cases)} durum, {written} çıktılı, {len(cases) - written} çıktısız")


def compare(before, after):
    first, second = (
        json.loads(path.read_text(encoding="utf-8")) for path in (before, after)
    )
    different = [
        name for name in first.keys() | second.keys()
        if first.get(name) != second.get(name)
    ]
    changed = [name for name, case in second.items() if not case["source_unchanged"]]

    for name in sorted(different):
        print("FARK", name, first.get(name), second.get(name), sep="\n  ")

    print(f"{len(second)} durum, {len(different)} fark, {len(changed)} değişen kaynak")

    return 1 if different or changed else 0


def main():
    command, *paths = sys.argv[1:]
    action = {"documents": write_documents, "run": run, "compare": compare}[command]

    return action(*map(Path, paths))


if __name__ == "__main__":
    sys.exit(main())
