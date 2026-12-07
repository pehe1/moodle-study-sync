import hashlib
from io import BytesIO
from pathlib import Path
import random
import tempfile
import unittest

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from moodle_study_sync.pdf_payload import prepare_large_pdf


class PdfPayloadTest(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()

    def test_reduction_keeps_pages_text_geometry_and_original_bytes(self):
        image = Image.frombytes('RGB', (1600, 1000), random.Random(42).randbytes(4_800_000))
        image_pdf = BytesIO()
        image.save(image_pdf, 'PDF', quality=98)
        writer = PdfWriter()
        for index in range(2):
            page = writer.add_page(PdfReader(image_pdf).pages[0])
            font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
            page['/Resources'][NameObject('/Font')] = DictionaryObject({NameObject('/F1'): writer._add_object(font)})
            content = DecodedStreamObject()
            content.set_data(page.get_contents().get_data() + f'\nBT /F1 18 Tf 30 30 Td (Aula {index}) Tj ET'.encode())
            page[NameObject('/Contents')] = writer._add_object(content)
            page.cropbox.lower_left = (5, 7)
            if index:
                page.rotate(90)
        original = self.root / 'original.pdf'
        writer.write(original)
        digest = hashlib.sha256(original.read_bytes()).hexdigest()
        output = prepare_large_pdf(self.root, original, '10', '20', digest, max_bytes=900_000, max_edge=800)
        before, after = PdfReader(original), PdfReader(output)
        self.assertLess(output.stat().st_size, 900_000)
        self.assertLess(output.stat().st_size, original.stat().st_size)
        self.assertEqual(len(after.pages), 2)
        for old, new in zip(before.pages, after.pages):
            self.assertEqual(old.extract_text(), new.extract_text())
            self.assertEqual(old.mediabox, new.mediabox)
            self.assertEqual(old.cropbox, new.cropbox)
            self.assertEqual(old.rotation, new.rotation)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), digest)
        self.assertEqual(prepare_large_pdf(self.root, original, '10', '20', digest,
                                          max_bytes=900_000, max_edge=800), output)

    def test_transparent_images_are_not_flattened(self):
        image = Image.frombytes('RGBA', (500, 500), random.Random(43).randbytes(1_000_000))
        original = self.root / 'alpha.pdf'
        image.save(original, 'PDF')
        before = PdfReader(original).pages[0].images[0]
        self.assertEqual(before.indirect_reference.get_object().get('/SMaskInData'), 1)
        output = prepare_large_pdf(self.root, original, '10', '20', 'alpha')
        after = PdfReader(output).pages[0].images[0]
        self.assertEqual(after.indirect_reference.get_object().get('/SMaskInData'), 1)
        self.assertEqual(before.data, after.data)

    def test_unreducible_pdf_does_not_leave_an_uploadable_copy(self):
        original = self.root / 'empty.pdf'
        writer = PdfWriter()
        writer.add_blank_page(600, 400)
        writer.write(original)
        with self.assertRaises(ValueError):
            prepare_large_pdf(self.root, original, '10', '20', 'empty', max_bytes=10)
        self.assertFalse(list((self.root / 'data/derived').glob('*.pdf')))
