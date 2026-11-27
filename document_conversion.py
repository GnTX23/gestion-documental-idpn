"""DOCX-to-PDF conversion using the LibreOffice installation in the app container."""

from pathlib import Path
from hashlib import sha256
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit


def convert_docx_to_pdf(source_path, output_dir, timeout=180):
    """Convert one DOCX file to PDF and return the generated PDF path.

    LibreOffice is started with a private temporary profile so simultaneous
    conversions do not contend for the same user profile lock.
    """
    source = Path(source_path)
    destination_dir = Path(output_dir)

    if source.suffix.lower() != ".docx":
        raise ValueError("El archivo de entrada debe tener extensión .docx.")
    if not source.is_file():
        raise FileNotFoundError(f"No existe el documento Word: {source}")

    destination_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = destination_dir / f"{source.stem}.pdf"

    with tempfile.TemporaryDirectory(prefix="idpn-lo-profile-") as profile_dir:
        command = [
            "soffice",
            "--headless",
            f"-env:UserInstallation={Path(profile_dir).as_uri()}",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            str(destination_dir),
            str(source),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as error:
            raise RuntimeError(
                "No se encontró LibreOffice (soffice) en el contenedor."
            ) from error
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(
                f"LibreOffice excedió el límite de {timeout} segundos."
            ) from error

    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or "LibreOffice no pudo convertir el documento.")
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or "La conversión terminó sin generar un PDF válido.")
    with pdf_path.open("rb") as pdf_file:
        if pdf_file.read(5) != b"%PDF-":
            raise RuntimeError("El archivo generado no tiene una cabecera PDF válida.")

    return pdf_path


def convert_azure_docx_to_pdf(document_url, storage):
    """Store the generated PDF beside its source DOCX in Azure."""
    from azure.core.exceptions import AzureError
    from azure.storage.blob import BlobClient
    from storage_providers import LIMIT, StorageError, make_storage

    source = urlsplit(document_url)
    path = unquote(source.path.removeprefix('/')).split('/', 1)
    expected_host = f'{storage.get("account", "")}.blob.core.windows.net'
    if (storage.get('provider') != 'azure' or not storage.get('account')
            or not storage.get('target')):
        raise ValueError('Configura la cuenta y el contenedor Azure de la empresa.')
    if (source.scheme != 'https' or source.netloc.lower() != expected_host
            or len(path) != 2 or path[0] != storage['target']
            or not path[1].lower().endswith('.docx')):
        raise ValueError('El DOCX debe estar en el contenedor Azure configurado para la empresa.')

    backend = make_storage(dict(storage))
    source_key = path[1]
    pdf_key = source_key[:-5] + '.pdf'
    content, source_etag = backend.get(source_key)
    digest = sha256(content).hexdigest()
    metadata = {
        'source_sha256': digest,
        'idpn_source_key_sha256': sha256(source_key.encode('utf-8')).hexdigest(),
    }

    try:
        properties = backend.call(backend.blob(pdf_key).get_blob_properties)
    except StorageError as error:
        if error.status != 404:
            raise
        properties = None
    if properties and properties.metadata.get('idpn_source_key_sha256') != metadata['idpn_source_key_sha256']:
        raise ValueError('Ya existe un PDF con ese nombre en Azure. Indica su liga en Cognito si corresponde al documento.')
    if properties is None or properties.metadata.get('source_sha256') != digest:
        with tempfile.TemporaryDirectory(prefix='idpn-cognito-pdf-') as directory:
            source_file = Path(directory) / 'documento.docx'
            source_file.write_bytes(content)
            pdf = convert_docx_to_pdf(source_file, directory)
            if pdf.stat().st_size > LIMIT:
                raise ValueError('El PDF generado excede el límite de 15 MiB.')
            if backend.call(backend.blob(source_key).get_blob_properties).etag != source_etag:
                raise ValueError('El Word cambió en Azure durante la conversión. Vuelve a ejecutar la solicitud.')
            try:
                backend.put(pdf_key, pdf.read_bytes(), mime='application/pdf', metadata=metadata,
                            etag=properties.etag if properties else None)
            except StorageError as conflict:
                if conflict.status not in (409, 412):
                    raise
        properties = backend.call(backend.blob(pdf_key).get_blob_properties)

    if any(properties.metadata.get(key) != value for key, value in metadata.items()):
        raise ValueError('El PDF de Azure existente no coincide con el documento de origen.')
    url = backend.public_url(pdf_key)
    try:
        with BlobClient.from_blob_url(url, connection_timeout=5, read_timeout=10, retry_total=0) as viewer:
            viewer.get_blob_properties()
    except AzureError:
        raise ValueError('El PDF se guardó en Azure, pero su enlace no es accesible desde el visor de WordPress.') from None
    return url
