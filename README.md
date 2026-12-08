# Gestión Documental IDPN

Panel para procesar solicitudes aprobadas de Cognito Forms y administrar las páginas documentales de WordPress. El webhook recibe las solicitudes al enviarlas y un administrador inicia cada operación desde **Gestión de documentos**.

| Movimiento | Resultado |
| --- | --- |
| Alta | Crea la página, aplica los permisos del escritorio y el formato del sitio, verifica el borrador y publica automáticamente. |
| Cambio | Identifica la página por sitio y folio y actualiza los campos modificados en la misma publicación. |
| Baja | Mueve la página a la Papelera, confirma el resultado y oculta el folio en Altas. La solicitud permanece en Cognito. |

Si Cognito incluye una liga PDF, se usa para el visor. Si llega un DOCX o XLSX sin PDF, LibreOffice lo convierte y la app guarda el PDF junto al archivo original, con el mismo nombre base, en el contenedor Azure de la empresa. La página muestra el PDF y conserva la descarga del DOCX o XLSX. Un PDF generado previamente para el mismo archivo puede reutilizarse. Si el destino está ocupado por un PDF ajeno a la conversión, indica la liga correspondiente en Cognito. En Excel, las hojas, áreas de impresión y saltos de página del archivo determinan cómo se distribuye el PDF.

## Instalación

Desde la raíz del repositorio, con Docker y Docker Compose disponibles:

```sh
cp .env.example .env
docker compose up -d --build
curl --fail http://127.0.0.1:5001/healthz
```

Antes de arrancar, configura en `.env` el usuario administrador inicial y `IDPN_COGNITO_WEBHOOK_TOKEN` con un secreto de al menos 32 caracteres. Si omites la contraseña inicial, se genera en `/data/config/auth/initial-admin.txt`. `IDPN_COGNITO_FORM_ID` es opcional. Si lo usas, asigna el ID del formulario que realmente enviará los registros. El ejemplo publica el puerto solo en la interfaz local. Para usar el panel por HTTP local, ajusta `IDPN_COOKIE_SECURE=false`. Para HTTPS, déjalo en `true`.

### HTTPS en una VPS

Si Nginx Proxy Manager está en Docker, define en `IDPN_PROXY_NETWORK` su red existente y arranca ambos archivos Compose:

```sh
docker compose -f compose.yaml -f compose.proxy.yaml up -d --build
```

Configura el proxy con esquema `http`, destino `idpn-documental`, puerto interno `5001` y un certificado HTTPS para el dominio elegido. Comprueba `/healthz` desde el dominio público antes de conectar Cognito. Usa el mismo conjunto de archivos Compose para futuras actualizaciones.

## Configuración inicial

1. En **Configuración de empresas → Sitio WordPress**, registra el nombre del sitio, dominio, URL de login, URL de nueva página y plataforma de Cognito. Por ejemplo, el login puede ser `https://wordpress.example/wp-login.php` y la ruta de nueva página, `/wp-admin/post-new.php?post_type=page` en el mismo dominio.
2. Define Astra y las reglas de Ultimate Member por escritorio digital. El nombre del escritorio debe coincidir con Cognito y los perfiles deben existir en WordPress. La cuenta debe tener acceso al editor de bloques y permisos para crear, actualizar y enviar páginas a la Papelera.
3. Configura Azure en **Credenciales** y asigna el contenedor en **Almacenamiento** de la empresa. El DOCX o XLSX debe estar en el contenedor configurado y la liga del PDF debe ser accesible para el visor.
4. En **Inicio automático en WordPress**, guarda el acceso de ese sitio desde tu cuenta administradora. El sistema reutiliza la sesión válida y ofrece acceso manual en **Navegador** si WordPress requiere intervención.
5. En Cognito Forms, abre **Build → Settings → Post JSON Data to a Website** y configura **Submit Entry Endpoint** y **Update Entry Endpoint** con la misma URL `https://panel.example/api/cognito/webhook/<token>`. Así también llegan las aprobaciones o correcciones posteriores al envío inicial. Envía una solicitud aprobada de prueba, elige el sitio y el movimiento en el panel y confirma el resultado en **Consola**. Para recuperar una solicitud recibida antes de corregir el mapeo de campos, actualízala en Cognito para que envíe una nueva versión.

## Arquitectura y mantenimiento

| Archivo | Función |
| --- | --- |
| `app.py` | Panel Flask, configuración de empresas y ejecución de operaciones. |
| `cognito_webhook.py` | Webhook, bandeja de pendientes y referencias de WordPress. |
| `automation.py` | Inicio de sesión, edición, publicación y Papelera con Playwright. |
| `document_conversion.py` | Conversión de DOCX y XLSX a PDF con LibreOffice. |
| `storage_providers.py` | Acceso a Azure Blob Storage y Amazon S3. |
| `auth.py` | Usuarios, sesiones y permisos del panel. |
| `templates/` y `static/` | Interfaz, filtros y seguimiento en vivo. |

Docker guarda los datos en el volumen `idpn-data`, montado en `/data`. Antes de actualizar, respalda el volumen de forma privada y conserva una referencia a la imagen anterior. Mantén un solo trabajador de Gunicorn, porque el bloqueo de operaciones y las colas del navegador viven en ese proceso. Consulta `docker compose logs --tail 100 app` para diagnóstico. Si el proxy devuelve 502, verifica primero el estado del servicio y después la red, el destino y el puerto del proxy.

Para preparar una copia del código en otro repositorio, revisa los archivos versionados y conserva los avisos de autoría y la licencia que correspondan. Mantén fuera del repositorio el `.env` real, tokens, claves, sesiones, datos del volumen y capturas internas.

## Pruebas locales

Con Python 3.12, las dependencias de `requirements.txt` y Chromium instalado para Playwright:

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m unittest discover -s tests -v
```

Para validar la integración completa, usa un formulario, un sitio WordPress y un contenedor Azure de prueba. Comprueba el Alta publicada, el Cambio sobre el mismo folio, la Baja confirmada en Papelera y el PDF generado al lado del DOCX.
