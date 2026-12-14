"""Grant private, read-only browser streams for one resolved local track."""

from collections import OrderedDict
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, replace
import hmac
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, RLock
import os
import re
import secrets
import stat
import time

from flask import abort, jsonify, request
from werkzeug.exceptions import RequestedRangeNotSatisfiable
from werkzeug.wsgi import ClosingIterator, FileWrapper

import ffmpeg_decoder
from media import cloud_placeholder
from preview_formats import AIFF_SUFFIXES, ASF_SUFFIXES, CODEC_TYPES, MP4_SUFFIXES, PcmLayout, WavView, content_check, inspect


PREVIEW_TTL = 30 * 60
MAX_PREVIEWS = 16
COOKIE_NAME = 'workbench-preview'
ROUTE = '/api/playback/preview'
# How long a decoded stream waits for one of the FFmpeg process slots before answering 503.
DECODE_WAIT = 1
# A maximum-duration sparse index takes about 340 KiB; 32 entries cap it near 11 MiB.
COUNTED_CACHE_SIZE = 32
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


class Slot:
    """One taken slot of a semaphore, given back once."""

    def __init__(self, semaphore):
        self.semaphore = semaphore
        self.lock = Lock()
        self.held = True

    def release(self):
        with self.lock:
            held, self.held = self.held, False
        if held:
            self.semaphore.release()


class PlaybackPreviews:
    def __init__(self, check_loopback, workspace_current):
        self.check_loopback = check_loopback
        self.workspace_current = workspace_current
        self.grants = {}
        self.signing_key = secrets.token_bytes(32)
        self.lock = RLock()
        self.read_slots = BoundedSemaphore(8)
        # FFmpeg processes that stream or sample decoded audio. Probes are bounded by read slots and their timeout.
        self.decode_slots = BoundedSemaphore(ffmpeg_decoder.MAX_PROCESSES)
        # The decoded PCM layout of each grant, once probed (None when FFmpeg refused the file).
        self.decodings = {}
        self.counted_layouts = OrderedDict()
        self.counted_flights = {}
        # Decoded streams still open for each grant, stopped when the grant is closed or replaced.
        self.views = {}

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

    def create(self, path, title, artist, workspace, *, cues=(), length=None):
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
        tools = ffmpeg_decoder.locate()
        decoded = ()
        # The first 16 bytes say what the file holds, which names the cause if the browser cannot decode it (#280).
        with self.read_grant(grant) as (stream, _, opened):
            content = content_check(suffix, stream.read(16), opened.st_size)
        if suffix in AIFF_SUFFIXES + MP4_SUFFIXES + ASF_SUFFIXES:
            # Read only container headers, from the same verified handle the stream would use.
            with self.read_grant(grant) as (stream, _, opened):
                layout, codec = inspect(stream, suffix, opened.st_size)
                if tools and codec in ffmpeg_decoder.NAMED_CODECS:
                    # The page plays these through FFmpeg at once, so find out now whether FFmpeg can.
                    try:
                        decoded = (ffmpeg_decoder.probe(tools, suffix, stream, path, check=self.identity_check(grant)),)
                    except OSError:
                        raise ValueError('This track is no longer available for local preview') from None
            if layout:
                grant = replace(grant, layout=layout)
                size = WavView(None, layout).size
        removed = []
        with self.lock:
            for old, entry in list(self.grants.items()):
                if entry.expires <= now:
                    removed.append(self.forget(old))
            while len(self.grants) >= MAX_PREVIEWS:
                removed.append(self.forget(next(iter(self.grants))))
            self.grants[identity] = grant
            if decoded:
                self.decodings[identity] = decoded[0]
        self.stop_views(removed)
        details = dict(id=identity, title=str(title or filename)[:300], artist=str(artist or '')[:300],
                       filename=filename, size=size, codec=codec,
                       media_type=CODEC_TYPES.get(codec, MEDIA_TYPES[suffix]), cues=list(cues),
                       content=content[0], content_format=content[1],
                       recorded_length=length if isinstance(length, (int, float)) and not isinstance(length, bool) else None)
        if tools and (not decoded or decoded[0]):
            # Without FFmpeg, the grant is that of 1.3.20.
            details['decoder'] = 'ffmpeg'
        response = jsonify(**details)
        response.set_cookie(COOKIE_NAME, self.browser_proof(identity), max_age=PREVIEW_TTL, path=f'{ROUTE}/{identity}',
                            httponly=True, samesite='Strict', secure=request.is_secure)
        return response

    def forget(self, identity):
        """Remove a grant under the lock; returns its open decoded streams for ``stop_views``."""
        self.grants.pop(identity, None)
        self.decodings.pop(identity, None)
        return self.views.pop(identity, set())

    @staticmethod
    def stop_views(groups):
        for views in groups:
            for view in list(views):
                view.close()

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
    def open_grant(self, identity, grant, slot=None):
        with self.read_grant(grant, slot) as opened:
            if not self.current(identity, grant):
                abort(404, 'This preview is unavailable')
            yield opened

    def read_slot(self):
        if not self.read_slots.acquire(blocking=False):
            abort(503, 'Too many active audio reads. Try again.')
        return Slot(self.read_slots)

    @contextmanager
    def read_grant(self, grant, slot=None):
        """The verified open file, holding a read slot until the block ends (``slot``: one already taken)."""
        slot = slot or self.read_slot()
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
            slot.release()

    @contextmanager
    def open_file(self, identity):
        """Authorize a non-streaming operation such as waveform generation."""
        with self.open_grant(identity, self.authorize(identity)) as opened:
            yield opened

    def take_decode_slot(self, identity):
        """An FFmpeg slot for a new stream of this grant.

        The browser plays one stream per grant. When no slot is free, the grant's older streams are stopped
        first: while seeking, a superseded request can keep its slot until the server notices the client left.
        """
        if not self.decode_slots.acquire(blocking=False):
            with self.lock:
                older = list(self.views.get(identity, ()))
            self.stop_views([older])
            if not self.decode_slots.acquire(timeout=DECODE_WAIT):
                abort(503, 'Too many audio decodes. Try again.')
        return Slot(self.decode_slots)

    @contextmanager
    def decode_slot(self):
        if not self.decode_slots.acquire(timeout=DECODE_WAIT):
            abort(503, 'Too many audio decodes. Try again.')
        try:
            yield
        finally:
            self.decode_slots.release()

    def decoder(self):
        tools = ffmpeg_decoder.locate()
        if tools is None:
            abort(404, 'This preview is unavailable')
        return tools

    @staticmethod
    def identity_check(grant):
        """On Windows, a check that the grant's path is still the verified file; None elsewhere.

        Windows cannot hand the open file to FFmpeg, so FFmpeg opens the path. The check runs once FFmpeg or
        ffprobe has read the file; a file replaced and put back before then is not detected.
        """
        if os.name != 'nt':
            return None

        def check():
            current = grant.path.lstat()
            if not local_regular_file(current) or file_fingerprint(current) != grant.fingerprint:
                raise OSError('Audio file changed')

        return check

    def counted_layout(self, identity, grant, tools, stream, suffix, check):
        """Share successful layouts, while letting a closed grant cancel its own scan."""
        key = (grant.fingerprint, suffix, tools)
        while True:
            if not self.current(identity, grant):
                abort(404, 'This preview is unavailable')
            with self.lock:
                if identity in self.decodings:
                    return self.decodings[identity]
                if key in self.counted_layouts:
                    layout = self.counted_layouts[key]
                    self.counted_layouts.move_to_end(key)
                    return layout
                flight = self.counted_flights.get(key)
                if flight is None:
                    flight = self.counted_flights[key] = Event()
                    break
            # A scan is bounded, but a waiting request should also stop when its own grant closes.
            flight.wait(ffmpeg_decoder.WANTED_INTERVAL)
        try:
            with self.decode_slot():
                layout = ffmpeg_decoder.probe(
                    tools, suffix, stream, grant.path, check=check,
                    wanted=lambda: self.current(identity, grant),
                )
            if not self.current(identity, grant):
                abort(404, 'This preview is unavailable')
            with self.lock:
                if self.grants.get(identity) is not grant:
                    abort(404, 'This preview is unavailable')
                self.decodings[identity] = layout
                if layout is not None:
                    self.counted_layouts[key] = layout
                    self.counted_layouts.move_to_end(key)
                    while len(self.counted_layouts) > COUNTED_CACHE_SIZE:
                        self.counted_layouts.popitem(last=False)
            return layout
        finally:
            with self.lock:
                self.counted_flights.pop(key)
                flight.set()

    def decoded_source(self, identity, grant, tools, stream):
        """The decoded layout, input and identity check of the open, verified file; 415 when FFmpeg cannot read it."""
        suffix = grant.path.suffix.lower()
        check = self.identity_check(grant)
        with self.lock:
            known = identity in self.decodings
            layout = self.decodings.get(identity)
        if not known:
            try:
                if ffmpeg_decoder.demuxer(suffix) in ffmpeg_decoder.COUNTED_DEMUXERS:
                    layout = self.counted_layout(identity, grant, tools, stream, suffix, check)
                else:
                    layout = ffmpeg_decoder.probe(tools, suffix, stream, grant.path, check=check)
            except ffmpeg_decoder.PacketProbeIncomplete:
                if not self.current(identity, grant):
                    abort(404, 'This preview is unavailable')
                abort(503, 'Measuring this long audio file did not finish. Try again.')
            except OSError:
                abort(404, 'The audio file changed. Start the preview again.')
            with self.lock:
                if self.grants.get(identity) is grant:
                    self.decodings[identity] = layout
        if layout is None:
            abort(415, 'FFmpeg cannot decode this audio file')
        source = ffmpeg_decoder.prepared_source(tools, suffix, stream, grant.path)
        return layout, source, check

    @contextmanager
    def open_decoded(self, identity):
        """Authorize decoded waveform sampling: (tools, layout, input, check, wanted, file details, slot).

        ``wanted`` is False once the grant is closed, expires or is replaced. The page closes the grant when it
        plays another track, so FFmpeg stops measuring a waveform nobody waits for and frees its slot.
        """
        grant = self.authorize(identity)
        tools = self.decoder()
        with self.open_grant(identity, grant) as (stream, _, info):
            layout, source, check = self.decoded_source(identity, grant, tools, stream)

            def wanted():
                return self.current(identity, grant)

            yield tools, layout, source, check, wanted, stream, info, self.decode_slot

    def track(self, identity, view):
        with self.lock:
            if identity in self.grants:
                self.views.setdefault(identity, set()).add(view)

    def untrack(self, identity, view):
        with self.lock:
            self.views.get(identity, set()).discard(view)

    def stream(self, app, identity, decoded=False):
        grant = self.authorize(identity)
        tools = self.decoder() if decoded else None
        lease = ExitStack()
        # A decoded stream gives its read slot back as soon as its view is closed, even while a browser keeps
        # the superseded connection open without reading it.
        slot = self.read_slot() if decoded and request.method != 'HEAD' else None
        try:
            stream, _, info = lease.enter_context(self.open_grant(identity, grant, slot))
        except BaseException:
            if slot:
                slot.release()
            raise
        size = info.st_size
        try:
            mimetype = MEDIA_TYPES[grant.path.suffix.lower()]
            if decoded:
                layout, source, check = self.decoded_source(identity, grant, tools, stream)
                seeks = ffmpeg_decoder.exact_seek(grant.path.suffix)
                view = ffmpeg_decoder.DecodedView(tools, layout, source, check=check, seeks=seeks)
                if slot:
                    # Closed before the file: FFmpeg ends first, then its descriptor. Closing the view, here or
                    # when a newer stream of the grant takes over, gives its FFmpeg and read slots back.
                    lease.callback(view.close)
                    lease.callback(self.untrack, identity, view)
                    process = self.take_decode_slot(identity)

                    def release():
                        process.release()
                        slot.release()

                    view.release = release
                    self.track(identity, view)
                stream, mimetype, size = view, 'audio/wav', view.size
            elif grant.layout:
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
            views = self.forget(identity)
        self.stop_views([views])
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
