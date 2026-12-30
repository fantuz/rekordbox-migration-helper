"""Run the optional standalone prolink doctor against a local USB-style export."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic

from flask import abort, jsonify, request

from file_health import local_request
from usb_export_evidence import classic_audio, cue_sidecars, deck_compatibility, one_library_read_failed


HELPER_SETTING = 'LIBRARY_WORKBENCH_PROLINK'
DIGEST_SETTING = 'LIBRARY_WORKBENCH_PROLINK_SHA256'
MAX_HELPER_BYTES = 128 * 1024 * 1024
MAX_REPORT_BYTES = 2 * 1024 * 1024
MAX_FINDINGS = 500
TIMEOUT = 120
PROGRESS = 'Checking USB export integrity'
INVALID_REPORT = 'prolink did not return a supported integrity report. Use a build that supports doctor JSON v1.'
FORMATS = ('classic', 'one_library', 'both', 'none')
SEVERITIES = {'error': 'errors', 'warning': 'warnings', 'info': 'information'}


def _path(value, description):
    if not isinstance(value, str) or not 1 <= len(value) <= 4096 or any(ord(x) < 32 for x in value):
        raise ValueError(description)
    path = Path(value)
    if not path.is_absolute() or value.startswith(('\\\\', '//')) or ':' in value[len(path.anchor):]:
        raise ValueError(description)
    if os.name == 'nt':
        from ctypes import windll
        if windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
            raise ValueError(description)
    return path


def _regular(path, mode):
    try:
        info = path.lstat()
    except OSError:
        return False
    return mode(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400  # Windows reparse point


def _helper_config():
    executable = os.environ.get(HELPER_SETTING, '')
    digest = os.environ.get(DIGEST_SETTING, '')
    return executable, digest


def checked_helper(executable, digest):
    path = _path(executable, 'Configure an absolute local path to the trusted prolink executable.')
    if re.fullmatch(r'[0-9a-fA-F]{64}', digest) is None:
        raise ValueError('Configure the SHA-256 of the trusted prolink executable.')
    suffix = '.exe' if os.name == 'nt' else ''
    names = ('prolink' + suffix, 'prolink-offline' + suffix)
    if path.name.casefold() not in names or not _regular(path, stat.S_ISREG):
        raise ValueError('Select an installed prolink or prolink-offline executable, not a symbolic link.')
    try:
        path = _path(str(path.resolve(strict=True)), 'Select prolink on a local filesystem.')
        # The administrator authenticates the executable before launch. The ZIP
        # digest and the extracted executable digest are intentionally distinct.
        with path.open('rb') as source:
            if os.fstat(source.fileno()).st_size > MAX_HELPER_BYTES:
                raise ValueError('The configured prolink executable exceeds the size limit.')
            hasher, total = sha256(), 0
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_HELPER_BYTES:
                    raise ValueError('The configured prolink executable exceeds the size limit.')
                hasher.update(chunk)
            actual = hasher.hexdigest()
    except (OSError, RuntimeError):
        raise ValueError('The configured prolink executable could not be read.') from None
    if actual != digest.lower():
        raise ValueError('The configured prolink executable does not match its expected SHA-256.')
    return path


def _number(value, *, minimum=0):
    return type(value) is int and minimum <= value <= 2**53 - 1


def _pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError(INVALID_REPORT)
    return result


def _constant(_value):
    raise ValueError(INVALID_REPORT)


def _one_library_fields(data, findings):
    # Older schema 1 helpers only report detection. Never invent zero counts for them.
    keys = ('one_library_inspected', 'one_library_tracks', 'one_library_playlists')
    if not any(key in data for key in keys):
        return {}
    inspected, tracks, playlists = (data[key] for key in keys)
    if (type(inspected) is not bool or not _number(tracks) or not _number(playlists)
            or (inspected and (not data['one_library_detected'] or one_library_read_failed(findings)))
            or (not inspected and (tracks or playlists))):
        raise ValueError
    return {key: data[key] for key in keys}


def decode_report(raw, status, check_analysis):
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_constant)
        if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
            raise ValueError
        fmt = data['format']
        classic = data['classic_inspected']
        one = data['one_library_detected']
        budget = data['analysis_validation_budget_exhausted']
        if (fmt not in FORMATS or any(type(item) is not bool for item in (classic, one, budget))
                or data['analysis_validation_requested'] is not check_analysis or (budget and not check_analysis)
                or one != (fmt in ('one_library', 'both')) or (classic and fmt not in ('classic', 'both'))):
            raise ValueError
        tracks, playlists = data['tracks'], data['playlists']
        counts = data['counts']
        output_counts = {key: counts[key] for key in (*SEVERITIES.values(), 'omitted_findings')}
        if not all(_number(value) for value in (tracks, playlists, *output_counts.values())):
            raise ValueError
        if not classic and (tracks or playlists):
            raise ValueError
        items = data['findings']
        if not isinstance(items, list) or len(items) > MAX_FINDINGS:
            raise ValueError
        findings = []
        reported_counts = dict.fromkeys(SEVERITIES.values(), 0)
        for item in items:
            severity, code, message = item['severity'], item['code'], item['message']
            if severity not in SEVERITIES or not isinstance(code, str) or not re.fullmatch(r'[a-z0-9_]{1,80}', code):
                raise ValueError
            if not isinstance(message, str) or not 1 <= len(message) <= 4096:
                raise ValueError
            reported_counts[SEVERITIES[severity]] += 1
            finding = dict(severity=severity, code=code, message=message)
            for key in ('track_id', 'playlist_id', 'position'):
                if key in item:
                    if not _number(item[key], minimum=1 if key == 'position' else 0):
                        raise ValueError
                    finding[key] = item[key]
            if 'relative_path' in item:
                value = item['relative_path']
                if not isinstance(value, str) or len(value) > 4096:
                    raise ValueError
                # Older helpers included the rejected path itself in this warning.
                # Retain the diagnostic, never that path, even if it looks portable here.
                if code == 'one_library_unsafe_path':
                    if severity != 'warning' or not one:
                        raise ValueError
                else:
                    if any(not part or part in ('.', '..') or any(c in part for c in ('\\', ':', '\0'))
                           for part in value.split('/')):
                        raise ValueError
                    finding['relative_path'] = value
            findings.append(finding)
        one_library = _one_library_fields(data, findings)
        omitted = output_counts['omitted_findings']
        if (any(output_counts[key] < count for key, count in reported_counts.items())
                or sum(output_counts[key] - count for key, count in reported_counts.items()) != omitted
                or (omitted and len(items) != MAX_FINDINGS)
                or status != (0 if classic and not output_counts['errors'] else 1)):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ValueError(INVALID_REPORT) from None
    return dict(schema_version=1, format=fmt, classic_inspected=classic, one_library_detected=one,
                analysis_validation_requested=check_analysis, analysis_validation_budget_exhausted=budget,
                tracks=tracks, playlists=playlists, counts=output_counts, findings=findings, **one_library)


def _run(executable, root, check_analysis, progress):
    argv = [str(executable), 'doctor', '--json']
    if check_analysis:
        argv.append('--check-analysis')
    argv.extend(('--', str(root)))
    with TemporaryDirectory(prefix='workbench-prolink-') as child_directory:
        try:
            child = subprocess.Popen(
                argv, cwd=child_directory, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            )
        except OSError:
            raise ValueError('Could not start the configured prolink executable.') from None
        overflow = Event()
        read_failed = Event()
        output = bytearray()

        def read():
            try:
                with child.stdout as stream:
                    while chunk := stream.read1(8192):
                        if len(output) + len(chunk) > MAX_REPORT_BYTES:
                            overflow.set()
                            return
                        output.extend(chunk)
            except OSError:
                read_failed.set()

        reader = Thread(target=read, daemon=True)
        reader.start()
        deadline = monotonic() + TIMEOUT
        try:
            while child.poll() is None:
                progress(25, PROGRESS)
                if overflow.is_set() or read_failed.is_set():
                    raise ValueError('The prolink report was too large or could not be read.')
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise ValueError('The prolink integrity check exceeded its time limit.')
                try:
                    child.wait(timeout=min(remaining, 0.25))
                except subprocess.TimeoutExpired:
                    continue
            progress(90, 'Reading integrity report')
            reader.join(timeout=1)
            if reader.is_alive() or overflow.is_set() or read_failed.is_set():
                raise ValueError('The prolink report was too large or could not be read.')
            if child.returncode not in (0, 1):
                raise ValueError(INVALID_REPORT)
            return decode_report(output, child.returncode, check_analysis)
        finally:
            if child.poll() is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
                child.wait(timeout=2)
            reader.join(timeout=1)


def check_export(root, check_analysis, configuration, progress):
    progress(5, 'Verifying trusted prolink executable')
    if not _regular(root, stat.S_ISDIR):
        raise ValueError('Choose an accessible local USB export directory, not a link.')
    executable = checked_helper(*configuration)
    report = _run(executable, root, check_analysis, progress)
    report['deck_compatibility'] = deck_compatibility(report)
    progress(95, 'Reading integrity report')
    report['file_evidence'] = {
        'classic_audio': classic_audio(report),
        'cue_sidecars': cue_sidecars(root, requested=check_analysis and report['format'] != 'none'),
    }
    return report


def register(owner):
    active = Lock()

    def require_local():
        origin = request.headers.get('Origin', '')
        if (not local_request() or request.headers.get('Sec-Fetch-Site') == 'cross-site'
                or origin and origin.rstrip('/') != request.host_url.rstrip('/')):
            abort(403)

    @owner.app.get('/api/prolink-integrity')
    def prolink_status():
        require_local()
        response = jsonify(configured=all(_helper_config()))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @owner.app.post('/api/prolink-integrity')
    def prolink_check():
        require_local()
        configuration = _helper_config()
        if not all(configuration):
            raise ValueError('Configure a trusted prolink executable and SHA-256, then restart Library Workbench.')
        request.max_content_length = 16 * 1024  # Only a path and a Boolean, not an upload.
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {'root', 'check_analysis'} or type(data['check_analysis']) is not bool:
            raise ValueError('Provide the local USB export path and an analysis-check choice.')
        root = _path(data['root'], 'Enter the absolute local path of a USB export directory.')
        if not active.acquire(blocking=False):
            abort(409, description='A prolink export integrity check is already queued or running.')
        try:
            job = owner.launch(
                lambda progress: check_export(root, data['check_analysis'], configuration, progress),
                PROGRESS, on_finished=lambda _status: active.release(), local_only=True,
            )
        except Exception:
            active.release()
            raise
        return jsonify(job=job), 202
