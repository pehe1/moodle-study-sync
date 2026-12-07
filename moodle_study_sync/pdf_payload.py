"""Cópia menor de PDFs para envio, sem substituir o material do Moodle."""

from pathlib import Path

from .planner import _filesystem_path


MAX_UPLOAD_BYTES = 200_000_000


def _page_structure(reader):
    return [(tuple(page.mediabox), tuple(page.cropbox), page.rotation,
             page.extract_text()) for page in reader.pages]


def prepare_large_pdf(root, path, course_id, resource_id, digest, *,
                      max_bytes=MAX_UPLOAD_BYTES, max_edge=2400):
    """Reduz imagens opacas, mantendo páginas, texto e geometria do PDF.

    Não tenta converter formulários ou documentos criptografados. Imagens
    com transparência, máscaras e imagens de um bit permanecem intactas.
    O limite final é verificado antes de disponibilizar a cópia para envio.
    """
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    path = Path(path)
    if path.suffix.lower() != ".pdf":
        raise ValueError("Somente PDFs podem ser reduzidos automaticamente.")
    reader = PdfReader(_filesystem_path(path))
    if reader.is_encrypted or not 0 < len(reader.pages) <= 300 or reader.get_fields():
        raise ValueError("Este PDF grande precisa de conferência manual.")
    structure = _page_structure(reader)
    folder = Path(root) / "data" / "derived"
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / f"{course_id}-{resource_id}-{digest}-optimized-v1.pdf"

    def validate(candidate):
        if not 0 < candidate.stat().st_size <= max_bytes:
            raise ValueError("A cópia do PDF ainda excede o limite de envio.")
        if _page_structure(PdfReader(candidate)) != structure:
            raise ValueError("A cópia alterou páginas, texto ou geometria do PDF.")

    if output.exists():
        validate(output)
        return output
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    seen = set()
    for page in writer.pages:
        for image in page.images:
            reference = image.indirect_reference
            if reference is None or reference.idnum in seen:
                continue
            seen.add(reference.idnum)
            obj = reference.get_object()
            if ("/SMask" in obj or "/Mask" in obj or obj.get("/SMaskInData", 0)
                    or obj.get("/BitsPerComponent") == 1):
                continue
            if len(image.data) < 256_000 or image.image.mode not in {"RGB", "L"}:
                continue
            reduced = image.image.copy()
            reduced.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            image.replace(reduced, quality=85, optimize=True)
            reduced.close()
    writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
    temporary = output.with_suffix(".tmp.pdf")
    try:
        writer.write(temporary)
        validate(temporary)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return output
