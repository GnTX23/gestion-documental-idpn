"""Run inside the app image to verify an actual Calc XLSX-to-PDF conversion."""

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, '/app')
from document_conversion import convert_office_to_pdf


with tempfile.TemporaryDirectory() as directory:
    folder = Path(directory)
    csv = folder / 'prueba.csv'
    csv.write_text('Concepto,Valor\nPrueba,1\n', encoding='utf-8')
    subprocess.run(
        ['soffice', '--headless', '--convert-to', 'xlsx', '--outdir', directory, str(csv)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    workbook = folder / 'prueba.xlsx'
    if not workbook.is_file():
        raise RuntimeError('LibreOffice no creó el XLSX de prueba.')
    pdf = convert_office_to_pdf(workbook, folder)
    print(f'Conversión XLSX → PDF correcta: {pdf.stat().st_size} bytes')
