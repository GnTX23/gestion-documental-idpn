"""Authenticated Cognito Forms webhook intake for approved document requests."""
import hmac
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from threading import Lock
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from matrix_api import company_paths

cognito_webhook = Blueprint('cognito_webhook', __name__)
_inbox_write_lock = Lock()


def _inbox_dir():
    path = Path(current_app.config['IDPN_CONFIG_DIR']) / 'integrations' / 'cognito-inbox'
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _text(value, max_length=2000):
    if value is None:
        return ''
    if not isinstance(value, (str, int, float)):
        raise ValueError('Un campo de texto de Cognito tiene un formato no válido.')
    result = str(value).strip()
    if len(result) > max_length:
        raise ValueError('Un campo de Cognito excede el tamaño permitido.')
    return result


def matches_site(entry, config):
    platform = ' '.join((entry.get('platform') or '').split()).casefold()
    configured = ' '.join((config.get('cognito_platform') or '').split()).casefold()
    if configured:
        return platform == configured
    site_name = ' '.join((config.get('site_name') or '').split()).casefold()
    return bool(platform) and platform in (site_name, site_name.removesuffix(' idpn'))


def _document_link(payload):
    """Accept the JSON name used by either Cognito form for the source link."""
    accepted = {'ligadeldocumento', 'ligadeldocumentoformulario'}
    for name, raw_value in payload.items():
        normalized = re.sub(r'[^a-z0-9]', '', name.casefold())
        if normalized in accepted:
            value = _text(raw_value, 4000)
            if value:
                return value
    return ''


def normalize_entry(payload):
    """Keep only fields needed for the later review/publishing workflow."""
    if not isinstance(payload, dict):
        raise ValueError('El webhook debe contener un objeto JSON.')
    form = payload.get('Form')
    entry = payload.get('Entry')
    if not isinstance(form, dict) or not isinstance(entry, dict):
        raise ValueError('Faltan los objetos Form o Entry del webhook.')

    form_id = _text(form.get('Id'), 80)
    entry_id = _text(payload.get('Id'), 120)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', form_id) or not re.fullmatch(r'[A-Za-z0-9_-]+', entry_id):
        raise ValueError('Los identificadores de Form o Entry no son válidos.')

    version = entry.get('Version', 0)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise ValueError('La versión de la entrada no es válida.')

    return {
        'form_id': form_id,
        'form_internal_name': _text(form.get('InternalName'), 200),
        'entry_id': entry_id,
        'version': version,
        'status': _text(payload.get('Estatus'), 80),
        'platform': _text(payload.get('Plataforma'), 200),
        'folio': _text(payload.get('FolioDeSolicitud'), 120),
        'document_code': _text(payload.get('CódigoDelDocumento'), 160),
        'document_name': _text(payload.get('NombreDelDocumento'), 300),
        'process': _text(payload.get('Proceso'), 200),
        'digital_workspace': _text(payload.get('EscritorioDigital'), 200),
        'movement': _text(payload.get('TipoDeMovimiento'), 80),
        'document_url': _document_link(payload),
        'pdf_url': _text(payload.get('DocumentoPDF'), 4000),
        'entry_status': _text(entry.get('Status'), 80),
        'entry_action': _text(entry.get('Action'), 80),
        'updated_at': _text(entry.get('DateUpdated'), 80),
        'state': 'pending',
    }


def _write_entry(item):
    with _inbox_write_lock:
        return _replace_entry(item)


def _replace_entry(item):
    path = _inbox_dir() / f"{item['form_id']}-{item['entry_id']}.json"
    if path.exists() and item['state'] != 'deleted':
        try:
            existing = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            existing = None
        if isinstance(existing, dict):
            if int(existing.get('version', -1)) >= item['version']:
                return False
            if existing.get('state') != 'pending':
                return False
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as handle:
        json.dump(item, handle, ensure_ascii=False)
        temporary = Path(handle.name)
    try:
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def _entry_filename(form_id, entry_id):
    for value, limit in ((form_id, 80), (entry_id, 120)):
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,%d}' % limit, value):
            raise ValueError('Identificador de Cognito inválido.')
    return f"{form_id}-{entry_id}.json"


def _draft_path(form_id, entry_id):
    return _inbox_dir().with_name('cognito-drafts') / _entry_filename(form_id, entry_id)


def load_draft_reference(form_id, entry_id):
    try:
        return json.loads(_draft_path(form_id, entry_id).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None


def save_draft_reference(form_id, entry_id, post_id, url, confirmed, *, published=False,
                         site=None, entry=None, title=None, movement='alta'):
    path = _draft_path(form_id, entry_id)
    path.parent.mkdir(exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(dict(post_id=post_id, url=url, confirmed=confirmed, published=published,
                           site=site, entry=entry, title=title, movement=movement), handle)
        except Exception:
            temporary.unlink()
            raise
    try:
        if confirmed:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_pending_entry(form_id, entry_id):
    path = _inbox_dir() / _entry_filename(form_id, entry_id)
    try:
        item = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise ValueError('La solicitud ya no está en la bandeja.') from None
    if (item.get('form_id') != form_id or item.get('entry_id') != entry_id
            or item.get('state') != 'pending' or item.get('status', '').casefold() != 'aprobado'):
        raise ValueError('La solicitud debe estar aprobada y pendiente.')
    return item


def entry_order(entry):
    try:
        updated = datetime.fromisoformat(entry.get('updated_at', '').replace('Z', '+00:00'))
        timestamp = (updated if updated.tzinfo else updated.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        timestamp = 0
    entry_id = entry.get('entry_id', '')
    suffix = re.search(r'\d+$', entry_id)
    return (timestamp, int(suffix.group()) if suffix else 0, entry_id, entry.get('version', 0))


def document_history(site, config, folio):
    history = []
    drafts = _inbox_dir().with_name('cognito-drafts')
    for path in drafts.glob('*.json'):
        reference = json.loads(path.read_text(encoding='utf-8'))
        if not reference.get('published'):
            continue
        entry = reference.get('entry')
        if reference.get('site'):
            if reference['site'] != site:
                continue
        else:
            # Publications created before references included a snapshot.
            source = _inbox_dir() / path.name
            if not source.is_file():
                continue
            entry = json.loads(source.read_text(encoding='utf-8'))
            if not matches_site(entry, config):
                continue
        if entry and entry.get('folio', '').casefold() == folio.casefold():
            history.append((entry, reference))
    return sorted(history, key=lambda record: entry_order(record[0]))


def latest_cognito_change(entry, config):
    """Check pending entries for a newer approved change of the same document."""
    for path in _inbox_dir().glob('*.json'):
        other = json.loads(path.read_text(encoding='utf-8'))
        if (other.get('state') == 'pending' and other.get('status', '').casefold() == 'aprobado'
                and other.get('movement', '').casefold() == 'cambio' and matches_site(other, config)
                and other.get('folio', '').casefold() == entry['folio'].casefold()
                and entry_order(other) > entry_order(entry)):
            return False
    return True


def original_cognito_alta(change, config):
    matches = []
    for path in _inbox_dir().glob('*.json'):
        entry = json.loads(path.read_text(encoding='utf-8'))
        if (entry.get('state') == 'pending' and entry.get('status', '').casefold() == 'aprobado'
                and entry.get('movement', '').casefold() == 'alta' and matches_site(entry, config)
                and entry.get('folio', '').casefold() == change['folio'].casefold()
                and entry_order(entry) < entry_order(change)):
            matches.append(entry)
    return min(matches, key=entry_order, default=None)


@cognito_webhook.post('/api/cognito/webhook/<token>', defaults={'deleted': False})
@cognito_webhook.post('/api/cognito/webhook/<token>/delete', defaults={'deleted': True})
def receive(token, deleted):
    expected = os.getenv('IDPN_COGNITO_WEBHOOK_TOKEN', '')
    if len(expected) < 32 or not hmac.compare_digest(token, expected):
        return jsonify(error='Webhook no autorizado.'), 404
    if not request.is_json:
        return jsonify(error='El webhook debe enviarse como application/json.'), 415
    payload = request.get_json(silent=True)
    try:
        if deleted:
            form = payload.get('Form') if isinstance(payload, dict) else None
            form_id = _text(form.get('Id'), 80) if isinstance(form, dict) else ''
            entry_id = _text(payload.get('Id'), 120) if isinstance(payload, dict) else ''
            _entry_filename(form_id, entry_id)
            item = {'form_id': form_id, 'entry_id': entry_id, 'state': 'deleted'}
        else:
            item = normalize_entry(payload)
        configured_form = os.getenv('IDPN_COGNITO_FORM_ID', '').strip()
        if configured_form and item['form_id'] != configured_form:
            return jsonify(error='El formulario no coincide con el formulario configurado.'), 400
        if deleted:
            _write_entry(item)
            return jsonify(accepted=True, deleted=True), 200
        if item['status'].casefold() != 'aprobado':
            return jsonify(accepted=True, queued=False, reason='not_approved'), 200
        queued = _write_entry(item)
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400
    except OSError:
        current_app.logger.exception('No se pudo guardar la entrada de Cognito.')
        return jsonify(error='No se pudo guardar la solicitud recibida.'), 503
    return jsonify(accepted=True, queued=queued, entry_id=item['entry_id']), 202


@cognito_webhook.get('/api/cognito/pending')
def pending():
    from flask import g
    user = getattr(g, 'user', None)
    if not user or not user['admin']:
        return jsonify(error='No tienes permiso para consultar las solicitudes pendientes.'), 403
    config = None
    site = request.args.get('site')
    movement = request.args.get('movement', 'alta').casefold()
    if movement not in ('alta', 'cambio', 'baja'):
        return jsonify(error='Movimiento de Cognito inválido.'), 400
    if site is not None:
        try:
            config, _ = company_paths(site)
        except (ValueError, FileNotFoundError) as error:
            return jsonify(error=str(error)), 400
    entries = []
    latest = {}
    retired_folios = set()
    if config is not None and movement == 'alta':
        for path in _inbox_dir().with_name('cognito-drafts').glob('*.json'):
            try:
                reference = json.loads(path.read_text(encoding='utf-8'))
                if (reference.get('site') == site and reference.get('published')
                        and reference.get('movement') == 'baja'):
                    retired_folios.add((reference.get('entry') or {}).get('folio', '').casefold())
            except (OSError, json.JSONDecodeError):
                current_app.logger.warning('Se omitió una referencia de Cognito ilegible: %s', path.name)
    for path in sorted(_inbox_dir().glob('*.json')):
        try:
            item = json.loads(path.read_text(encoding='utf-8'))
            if item.get('state') == 'pending' and item.get('status', '').casefold() == 'aprobado':
                if config is not None and (
                    not matches_site(item, config) or item.get('movement', '').casefold() != movement
                ):
                    continue
                if item['folio'].casefold() in retired_folios:
                    continue
                draft = load_draft_reference(item['form_id'], item['entry_id'])
                processed = bool(draft and draft.get('published'))
                if config is not None and movement == 'cambio':
                    key = item['folio'].casefold()
                    if key not in latest or entry_order(item) > entry_order(latest[key][0]):
                        latest[key] = (item, processed)
                elif not processed:
                    public_ref = {key: draft[key] for key in ('post_id', 'url', 'confirmed') if key in draft} if draft else None
                    entries.append({**item, 'draft': public_ref} if public_ref else item)
        except (OSError, json.JSONDecodeError):
            current_app.logger.warning('Se omitió una entrada de Cognito ilegible: %s', path.name)
    if config is not None and movement == 'cambio':
        entries = [entry for entry, processed in latest.values() if not processed]
    return jsonify(entries=entries)
