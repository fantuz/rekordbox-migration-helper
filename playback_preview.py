"""Grant private, read-only browser streams for one resolved local track."""

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, replace
import hmac
from pathlib import Path
from threading import BoundedSemaphore, RLock
import os
import re
import secrets
import stat
import time

from flask import abort, jsonify, request
from werkzeug.exceptions import RequestedRangeNotSatisfiable
from werkzeug.wsgi import ClosingIterator, FileWrapper

from media import cloud_placeholder
from preview_formats import AIFF_SUFFIXES, ASF_SUFFIXES, CODEC_TYPES, MP4_SUFFIXES, PcmLayout, WavView, inspect


PREVIEW_TTL = 30 * 60
MAX_PREVIEWS = 16
COOKIE_NAME = 'workbench-preview'
ROUTE = '/api/playback/preview'
MEDIA_TYPES = {
    '.mp3': 'audio/mpeg', '.flac': 'audio/flac', '.wav': 'audio/wav', '.wave': 'audio/wav',
    '.aif': 'audio/aiff', '.aiff': 'audio/aiff', '.aifc': 'audio/aiff', '.m4a': 'audio/mp4',
    '.aac': 'audio/aac', '.ogg': 'audio/ogg', '.opus': 'audio/ogg', '.alac': 'audio/mp4',
    '.wma': 'audio/x-ms-wma',
}


@dataclass(frozen=True)
class PreviewGrant:
    path: Path
    fingerprint: tuple
    workspace: str | None
    expires: float
    # Uncompressed AIFF samples, served as WAV to every browser.
    layout: PcmLayout | None = None


def file_fingerprint(info):
    # On Windows path metadata and descriptor metadata expose different
    # creation/change times. The volume, file index, size and mtime agree.
    changed_ns = info.st_ctime_ns if os.name != 'nt' else None
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
            changed_ns, getattr(info, 'st_file_attributes', 0), getattr(info, 'st_flags', 0))


def local_regular_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_size > 0 and not cloud_placeholder(info)
            and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def open_without_recalling(path):
    if os.name != 'nt':
        # Do not follow a substituted leaf link or block on a substituted pipe.
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)

    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create_file.restype = wintypes.HANDLE
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    read_access, share_read_write_delete, open_existing = 0x80000000, 0x7, 3
    open_reparse_point, open_no_recall = 0x00200000, 0x00100000
    handle = create_file('\\\\?\\' + str(path), read_access, share_read_write_delete, None,
                         open_existing, open_reparse_point | open_no_recall, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except OSError:
        close_handle(handle)
        raise


class PlaybackPreviews:
    def __init__(self, check_loopback, workspace_current):
        self.check_loopback = check_loopback
        self.workspace_current = workspace_current
        self.grants = {}
        self.signing_key = secrets.token_bytes(32)
        self.lock = RLock()
        self.read_slots = BoundedSemaphore(8)

    def check_request(self):
        self.check_loopback()
        site = request.headers.get('Sec-Fetch-Site')
        origin = request.headers.get('Origin')
        if (site and site != 'same-origin') or (origin and origin != request.host_url.rstrip('/')):
            abort(403, 'Open the preview from this Workbench page')

    def browser_proof(self, identity):
        # The browser receives a proof for this grant. The signing key
        # never leaves the Workbench process.
        return hmac.digest(self.signing_key, identity.encode('ascii'), 'sha256').hex()

    def create(self, path, title, artist, workspace, *, cues=()):
        filename = path.name
        try:
            # The library resolver has already resolved recorded paths, mappings, and cloud roots.
            # Check the final leaf again before granting access to this identity.
            info = path.lstat()
            if (filename in ('', '.', '..') or path.suffix.lower() not in MEDIA_TYPES
                    or str(path).startswith(('//', '\\\\')) or not local_regular_file(info)):
                raise OSError('Audio file is no longer local')
        except OSError:
            raise ValueError('This track is no longer available for local preview') from None

        identity = secrets.token_hex(24)
        now = time.monotonic()
        grant = PreviewGrant(path, file_fingerprint(info), workspace, now + PREVIEW_TTL)
        suffix, codec, size = path.suffix.lower(), None, info.st_size
        if suffix in AIFF_SUFFIXES + MP4_SUFFIXES + ASF_SUFFIXES:
            # Read only container headers, from the same verified handle the stream would use.
            with self.read_grant(grant) as (stream, _, opened):
                layout, codec = inspect(stream, suffix, opened.st_size)
            if layout:
                grant = replace(grant, layout=layout)
                size = WavView(None, layout).size
        with self.lock:
            for old, entry in list(self.grants.items()):
                if entry.expires <= now:
                    del self.grants[old]
            while len(self.grants) >= MAX_PREVIEWS:
                del self.grants[next(iter(self.grants))]
            self.grants[identity] = grant
        response = jsonify(id=identity, title=str(title or filename)[:300], artist=str(artist or '')[:300],
                           filename=filename, size=size, codec=codec,
                           media_type=CODEC_TYPES.get(codec, MEDIA_TYPES[suffix]),
                           cues=[{'seconds':seconds,'kind':kind} for seconds,kind in cues])
        response.set_cookie(COOKIE_NAME, self.browser_proof(identity), max_age=PREVIEW_TTL, path=f'{ROUTE}/{identity}',
                            httponly=True, samesite='Strict', secure=request.is_secure)
        return response

    def current(self, identity, grant):
        with self.lock:
            return (self.grants.get(identity) is grant and time.monotonic() < grant.expires
                    and (not grant.workspace or self.workspace_current(grant.workspace)))

    def authorize(self, identity):
        self.check_request()
        if request.query_string or re.fullmatch(r'[a-f0-9]{48}', identity) is None:
            abort(404, 'This preview is unavailable')
        with self.lock:
            grant = self.grants.get(identity)
        proof = request.cookies.get(COOKIE_NAME, '')
        if (grant is None or not proof.isascii() or not hmac.compare_digest(self.browser_proof(identity), proof)
                or not self.current(identity, grant)):
            abort(404, 'This preview is unavailable')
        return grant

    @contextmanager
    def open_grant(self, identity, grant):
        with self.read_grant(grant) as opened:
            if not self.current(identity, grant):
                abort(404, 'This preview is unavailable')
            yield opened

    @contextmanager
    def read_grant(self, grant):
        if not self.read_slots.acquire(blocking=False):
            abort(503, 'Too many active audio reads. Try again.')
        try:
            try:
                before = grant.path.lstat()
                if not local_regular_file(before) or file_fingerprint(before) != grant.fingerprint:
                    raise OSError('Audio file changed')
                stream = os.fdopen(open_without_recalling(grant.path), 'rb')
            except OSError:
                abort(404, 'The audio file changed. Start the preview again.')
            with stream:
                info = os.fstat(stream.fileno())
                if not local_regular_file(info) or file_fingerprint(info) != grant.fingerprint:
                    abort(404, 'The audio file changed. Start the preview again.')
                yield stream, grant.path.name, info
        finally:
            self.read_slots.release()

    @contextmanager
    def open_file(self, identity):
        """Authorize a non-streaming operation such as waveform generation."""
        with self.open_grant(identity, self.authorize(identity)) as opened:
            yield opened

    def stream(self, app, identity):
        grant = self.authorize(identity)
        lease = ExitStack()
        stream, _, info = lease.enter_context(self.open_grant(identity, grant))
        size = info.st_size
        try:
            mimetype = MEDIA_TYPES[grant.path.suffix.lower()]
            if grant.layout:
                # Byte ranges address the WAV view, so seeking works as for any WAV file.
                stream = WavView(stream, grant.layout)
                mimetype, size = 'audio/wav', stream.size
            if request.method == 'HEAD':
                response = app.response_class(mimetype=mimetype)
            else:
                chunks = FileWrapper(stream, buffer_size=64 * 1024)
                response = app.response_class(chunks, mimetype=mimetype, direct_passthrough=True)
            response.content_length = size
            response.accept_ranges = 'bytes'
            if request.method == 'HEAD':
                lease.close()
                return response
            response.make_conditional(request, accept_ranges=True, complete_length=size)
            if response.status_code in (304, 412):
                lease.close()
                response.response = ()
                response.content_length = 0
                return response
            if response.status_code == 206:
                # Browsers can probe just a few bytes before beginning playback.
                # Werkzeug trims that response, but the wrapper would still read
                # an entire chunk from disk unless we shrink it after validation.
                chunks.buffer_size = min(chunks.buffer_size, response.content_length)
            data = response.response
            length = response.content_length

            def body():
                chunks = iter(data)
                remaining = length
                while remaining > 0 and self.current(identity, grant):
                    chunk = next(chunks, None)
                    if chunk is None:
                        break
                    yield chunk[:remaining]
                    remaining -= len(chunk)

            # The WSGI server closes the iterator after sending or aborting. Each seek
            # owns an independent handle and closes it as soon as its response ends.
            response.response = ClosingIterator(body(), lease.close)
            return response
        except RequestedRangeNotSatisfiable:
            lease.close()
            return app.response_class(status=416, headers={'Content-Range': f'bytes */{size}',
                                                           'Accept-Ranges': 'bytes'})
        except BaseException:
            lease.close()
            raise

    def close(self, app, identity):
        self.authorize(identity)
        with self.lock:
            self.grants.pop(identity, None)
        response = app.response_class(status=204)
        response.delete_cookie(COOKIE_NAME, path=f'{ROUTE}/{identity}', httponly=True,
                               samesite='Strict', secure=request.is_secure)
        return response


def preview_headers(response):
    if request.path == ROUTE or request.path.startswith(ROUTE + '/'):
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Cross-Origin-Resource-Policy'] = 'same-origin'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
