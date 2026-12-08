import subprocess
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from document_conversion import convert_office_to_pdf


@contextmanager
def workdir():
    directory = Path(__file__).parent / f'.conversion-test-{uuid4().hex}'
    directory.mkdir()
    try:
        with patch('document_conversion.tempfile.TemporaryDirectory', return_value=nullcontext(str(directory))):
            yield directory
    finally:
        for file in directory.iterdir():
            file.unlink()
        directory.rmdir()


class OfficeConversionTests(unittest.TestCase):
    def test_excel_uses_calc_and_returns_a_pdf(self):
        with workdir() as directory:
            source = directory / 'reporte.xlsx'
            source.write_bytes(b'workbook fixture')

            def convert(command, **kwargs):
                self.assertIn('pdf:calc_pdf_Export', command)
                self.assertEqual(command[-1], str(source))
                (directory / 'reporte.pdf').write_bytes(b'%PDF-1.7\nfixture')
                return subprocess.CompletedProcess(command, 0, '', '')

            with patch('document_conversion.subprocess.run', side_effect=convert):
                result = convert_office_to_pdf(source, directory)
            self.assertEqual(result.name, 'reporte.pdf')

    def test_word_keeps_writer_filter(self):
        with workdir() as directory:
            source = directory / 'manual.docx'
            source.write_bytes(b'document fixture')

            def convert(command, **kwargs):
                self.assertIn('pdf:writer_pdf_Export', command)
                (directory / 'manual.pdf').write_bytes(b'%PDF-1.7\nfixture')
                return subprocess.CompletedProcess(command, 0, '', '')

            with patch('document_conversion.subprocess.run', side_effect=convert):
                self.assertEqual(convert_office_to_pdf(source, directory).name, 'manual.pdf')

    def test_rejects_other_extensions(self):
        with workdir() as directory:
            source = directory / 'reporte.xlsm'
            source.write_bytes(b'fixture')
            with self.assertRaisesRegex(ValueError, r'\.docx o \.xlsx'):
                convert_office_to_pdf(source, directory)


if __name__ == '__main__':
    unittest.main()
