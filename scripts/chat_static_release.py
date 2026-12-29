"""Build a stylesheet and optional inert walkthrough copy over the serving Boot archive."""
from copy import copy
import hashlib
import json
from pathlib import Path
import re
from shutil import copyfileobj
from zipfile import ZipFile


STYLESHEET = re.compile(r'main/resources/static/css/chat-[a-z0-9-]+\.css')
SHA = re.compile(r'[0-9a-f]{64}')
META = 'BOOT-INF/classes/git.properties'
TEMPLATE = 'BOOT-INF/classes/templates/chat-ui.html'
INTRO = 'main/resources/templates/chat-ui.html'
INTRO_BLOCK = re.compile(rb'<details class="rag-intro__details">.*?</details>', re.S)
UNSAFE_CSS = re.compile(r'\\|@(?:import|font-face|namespace)\b|\b(?:url|image-set|src)\s*\(', re.I)
MAX_CSS_BYTES = 512 * 1024


class StaticReleaseError(ValueError):
    pass


def validate_intent(intent):
    if (not isinstance(intent, dict) or set(intent) - {'introSha256'} != {'path', 'before', 'after', 'baseJarSha256'}
            or not isinstance(intent['path'], str) or not STYLESHEET.fullmatch(intent['path'])
            or any(not isinstance(intent[key], str) or not SHA.fullmatch(intent[key])
                   for key in set(intent) - {'path'})
            or intent['before'] == intent['after']):
        raise StaticReleaseError('invalid-static-overlay-intent')


def postimages(intent):
    images = {intent['path']: intent['after']}
    if 'introSha256' in intent:
        images[INTRO] = intent['introSha256']
    return images


def ticket_intent(root, ticket, base):
    from central_exec_coordinator import has_completed_edit_binding
    images = ticket.get('postimages')
    if (ticket.get('state') != 'pending' or not has_completed_edit_binding(ticket)
            or not isinstance(images, dict) or len(images.keys() - {INTRO}) != 1
            or ('paths' in ticket and ticket['paths'] != sorted(images))):
        raise StaticReleaseError('design-ticket-scope-unbound')
    name, = images.keys() - {INTRO}
    if not STYLESHEET.fullmatch(name):
        raise StaticReleaseError('design-ticket-needs-full-verification')
    selected = incumbent(root)
    if not selected or selected[0] != base:
        raise StaticReleaseError('static-overlay-incumbent-changed')
    with ZipFile(selected[1]) as archive:
        entry = 'BOOT-INF/classes/' + name.removeprefix('main/resources/')
        if entry not in archive.namelist():
            raise StaticReleaseError('static-overlay-incumbent-member-mismatch')
        before = sha(archive.read(entry))
    intent = dict(path=name, before=before, after=images[name], baseJarSha256=base)
    if INTRO in images:
        intent['introSha256'] = images[INTRO]
    validate_intent(intent)
    return intent


def verify_intro(before, after):
    """Only text nodes may change. Preserve attributes, controls, links and everything outside."""
    old, new = INTRO_BLOCK.findall(before), INTRO_BLOCK.findall(after)
    if (len(old) != 1 or len(new) != 1 or old == new
            or INTRO_BLOCK.sub(b'', before) != INTRO_BLOCK.sub(b'', after)
            or before.partition(old[0])[0] != after.partition(new[0])[0]):
        raise StaticReleaseError('design-template-outside-walkthrough')
    # Accept only inert HTML tags in this fragment. Never parse script/style or template directives as prose.
    tags = rb'<(?:/?(?:details|summary|span|strong|div|fieldset|legend|label|input|p|a|b|em|small|br))(?=[\s/>])[^<>]*>'
    markup = re.findall(tags, new[0])
    text = re.sub(tags, b'', new[0])
    if (markup != re.findall(tags, old[0]) or b'<' in re.sub(tags, b'', old[0])
            or any(token in text for token in (b'<', b'>', b'{', b'}', b'[[', b'[(', b'\x00'))
            or any(b'th:' in tag or b'data-th-' in tag for tag in markup)):
        raise StaticReleaseError('design-template-active-content')


def read_intro(root, intent):
    body = plain(root, root / INTRO).read_bytes()
    if len(body) > MAX_CSS_BYTES or sha(body) != intent['introSha256']:
        raise StaticReleaseError('design-template-source-changed')
    body.decode('utf-8')
    return body


def plain(root, path):
    from vibe_chat_autorefresh import assert_plain
    for entry in (*reversed(path.parents), path):
        if entry.is_relative_to(root):
            assert_plain(entry)
    return path


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def incumbent(root):
    runtime = root / 'run/g2-runtime'
    current = runtime / 'current.json'
    if not current.is_file():
        return None
    selection = json.loads(plain(root, current).read_text(encoding='utf-8-sig'))
    proof = (selection.get('promotionProof') or {}).get('browserVerify') or {}
    jar_sha = proof.get('jarSha256') or ''
    if (selection.get('inputKind') != 'verified-boot-jar'
            or proof.get('verdict') != 'PASS' or not SHA.fullmatch(jar_sha)):
        return None
    expected = runtime / 'releases' / ('boot-' + jar_sha[:20])
    jar = expected / 'app.jar'
    if (selection.get('id') != expected.name or Path(selection.get('release') or '') != expected
            or not jar.is_file()):
        return None
    return jar_sha, plain(root, jar)


def read_style(root, intent):
    path = plain(root, root / intent['path'])
    if path.stat().st_size > MAX_CSS_BYTES:
        raise StaticReleaseError('static-overlay-size-limit')
    body = path.read_bytes()
    if sha(body) != intent['after']:
        raise StaticReleaseError('static-overlay-source-changed')
    if UNSAFE_CSS.search(body.decode('utf-8-sig')):
        raise StaticReleaseError('static-overlay-outside-presentation-policy')
    return body


def archive_replacements(archive, intent, body, build_id):
    member = 'BOOT-INF/classes/' + intent['path'].removeprefix('main/resources/')
    if member not in archive.namelist() or sha(archive.read(member)) != intent['before']:
        raise StaticReleaseError('static-overlay-incumbent-member-mismatch')
    template = archive.read(TEMPLATE)
    url = ('/css/' + Path(intent['path']).name).encode('ascii')
    if not re.search(rb'''href=["']''' + re.escape(url) + rb'''[?"']''', template):
        raise StaticReleaseError('static-overlay-not-linked-in-incumbent')
    if not re.fullmatch(r'[a-zA-Z0-9._-]+', build_id):
        raise StaticReleaseError('static-overlay-build-id-invalid')
    metadata, count = re.subn(rb'(?m)^awx\.build\.id=[a-zA-Z0-9._-]+(?=\r?$)',
                             ('awx.build.id=' + build_id).encode('ascii'), archive.read(META))
    if count != 1 or metadata == archive.read(META):
        raise StaticReleaseError('static-overlay-build-stamp-mismatch')
    return {member: body, META: metadata}


def write_archive(before, path, replacements):
    with ZipFile(path, 'w') as candidate:
        candidate.comment = before.comment
        for info in before.infolist():
            target = copy(info)
            if info.filename in replacements:
                candidate.writestr(target, replacements[info.filename])
            else:
                with before.open(info) as source, candidate.open(target, 'w') as out:
                    copyfileobj(source, out)


def verify_delta(before, path, replacements):
    with ZipFile(path) as candidate:
        if before.namelist() != candidate.namelist():
            raise StaticReleaseError('static-overlay-archive-inventory-mismatch')
        for old, new in zip(before.infolist(), candidate.infolist(), strict=True):
            if old.compress_type != new.compress_type:
                raise StaticReleaseError('static-overlay-archive-method-mismatch')
            if old.filename in replacements:
                if candidate.read(new) != replacements[old.filename]:
                    raise StaticReleaseError('static-overlay-member-postimage-mismatch')
                continue
            with before.open(old) as left, candidate.open(new) as right:
                if hashlib.file_digest(left, 'sha256').digest() != hashlib.file_digest(right, 'sha256').digest():
                    raise StaticReleaseError('static-overlay-unexpected-archive-delta')


def prepare(root, jar, intent, build_id):
    validate_intent(intent)
    selection = incumbent(root)
    if selection is None or selection[0] != intent['baseJarSha256']:
        raise StaticReleaseError('static-overlay-incumbent-changed')
    body = read_style(root, intent)
    jar.parent.mkdir(parents=True, exist_ok=True)
    staging = jar.with_suffix('.tmp')
    try:
        with selection[1].open('rb') as source, ZipFile(source) as before:
            source.seek(0)
            if hashlib.file_digest(source, 'sha256').hexdigest() != selection[0]:
                raise StaticReleaseError('static-overlay-incumbent-changed')
            names = before.namelist()
            if (len(names) != len(set(names)) or any(
                    re.fullmatch(r'META-INF/[^/]+\.(?:SF|RSA|DSA|EC)', n, re.I) for n in names)):
                raise StaticReleaseError('static-overlay-archive-unsupported')
            replacements = archive_replacements(before, intent, body, build_id)
            if 'introSha256' in intent:
                html = read_intro(root, intent)
                verify_intro(before.read(TEMPLATE), html)
                replacements[TEMPLATE] = html
                props = re.sub(rb'(?m)^awx\.design\.introSha256=.*\n?', b'', replacements[META])
                replacements[META] = (props.rstrip(b'\r\n') + b'\nawx.design.introSha256='
                                      + intent['introSha256'].encode('ascii') + b'\n')
            write_archive(before, staging, replacements)
            verify_delta(before, staging, replacements)
            source.seek(0)
            if hashlib.file_digest(source, 'sha256').hexdigest() != selection[0]:
                raise StaticReleaseError('static-overlay-incumbent-changed')
        staging.replace(jar)
    finally:
        staging.unlink(missing_ok=True)
    return {'jar': str(jar), 'sha256': digest(jar), 'changedEntries': sorted(replacements),
            'archiveEntries': len(names), 'staticOverlay': intent}


def asset_proven(report, intent):
    url = '/css/' + Path(intent['path']).name
    return (report.get('verdict') == 'PASS' and (report.get('heartbeat') or {}).get('match') is True
            and ('introSha256' not in intent or (report.get('dom') or {}).get('introSha256') == intent['introSha256'])
            and any(row.get('path') == url and row.get('httpStatus') == 200
                    and row.get('result') == 'FRESH' and row.get('sha256') == intent['after']
                    and row.get('expected') == intent['after']
                    for row in (report.get('freshness') or {}).get('probed', ())))
