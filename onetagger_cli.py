"""Run a trusted local OneTagger CLI against Workbench-owned audio copies."""
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
from time import monotonic

from onetagger_catalog_ids import catalog_id
from onetagger_results import MAX_BYTES, decode_report, validate_report


MAX_TRACKS = 100
MAX_AUDIO_BYTES = 16 * 1024**3
PROVIDERS = {'musicbrainz': 'MusicBrainz', 'itunes': 'iTunes', 'deezer': 'Deezer'}
ENRICH_FIELDS = ('album', 'genre', 'year', 'label')
CLI_SETTING = 'LIBRARY_WORKBENCH_ONETAGGER_CLI'
OUTPUT_LIMIT = 128 * 1024
REPORT_NAME = re.compile(r'tagging-results-([0-9a-f]{32})\.json')
WINDOWS_CLI_NAME = re.compile(r'(?:onetagger-cli|onetagger-windows-cli)(?: ?\([1-9][0-9]*\))?\.exe',
                             re.IGNORECASE | re.ASCII)


def _cli_names():
    if sys.platform == 'win32':
        return ('onetagger-cli.exe', 'OneTagger-windows-cli.exe')
    return ('onetagger-cli',)


def _cli_name(name):
    if sys.platform == 'win32':
        return WINDOWS_CLI_NAME.fullmatch(name) is not None
    return name.casefold() in _cli_names()


def _cli_candidates(folder):
    return [folder / name for name in _cli_names()]


def _local_path(path):
    value = str(path)
    if not path.is_absolute() or value.startswith(('\\\\', '//')):
        return False
    if sys.platform == 'win32' and ':' in value[len(path.anchor):]:
        return False  # Never open alternate data streams on Windows.
    return True


def _executable(path):
    if not _local_path(path) or not _cli_name(path.name):
        return None
    try:
        resolved = path.resolve(strict=True)
        if not _local_path(resolved) or not _cli_name(resolved.name):
            return None
        if resolved.is_file() and (sys.platform == 'win32' or os.access(resolved, os.X_OK)):
            return resolved
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def cli_installation_roots(data):
    """Trusted local roots for executable selection through the browser."""
    roots = [data, Path.home()]
    if sys.platform == 'win32':
        roots.extend(Path(os.environ[name]) for name in ('ProgramFiles', 'ProgramFiles(x86)') if os.environ.get(name))
    else:
        roots.extend(Path(name) for name in ('/Applications', '/opt', '/usr'))
    return tuple(root for root in roots if _local_path(root) and root.parent != root)


def _installation_path(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 4096 or any(ord(c) < 32 for c in value):
        raise ValueError('Enter an absolute local path to OneTagger CLI')
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]  # Windows Copy as path includes double quotes.
    if not _local_path(Path(value)):
        raise ValueError('Enter an absolute local path to OneTagger CLI')
    return value


def _installation_candidates(path):
    try:
        if path.is_dir():
            candidates = _cli_candidates(path)
            if path.name.casefold() == 'onetagger.app':
                candidates.extend(_cli_candidates(path / 'Contents' / 'MacOS'))
            return candidates + _cli_candidates(path.parent)
        if path.is_file():
            candidates = [path]
            if path.name.casefold() in ('onetagger', 'onetagger.exe', 'onetagger-windows.exe'):
                candidates.extend(_cli_candidates(path.parent))
            for parent in path.parents:
                if parent.name.casefold() == 'onetagger.app':
                    candidates.extend(_cli_candidates(parent.parent))
                    break
            return candidates
    except (OSError, ValueError):
        pass
    return []


def resolve_cli_path(value: str) -> Path:
    """Find a CLI selected by the local process configuration."""
    for path in _installation_candidates(Path(_installation_path(value))):
        found = _executable(path)
        if found is not None:
            return found
    raise ValueError('No OneTagger CLI was found there. Select the CLI executable or its folder.')


def resolve_browser_cli_path(value, roots):
    """Resolve browser input within a trusted installation root before accessing it."""
    requested = _installation_path(value)
    absolute = os.path.normpath(requested)
    in_allowed_root = False
    for root in roots:
        base = os.path.join(os.path.realpath(root), '')
        lexical_base = os.path.join(os.path.normpath(root), '')
        if not absolute.startswith(base) and not absolute.startswith(lexical_base):
            continue
        canonical = os.path.normpath(os.path.realpath(absolute))
        if not canonical.startswith(base):
            continue
        in_allowed_root = True
        for path in _installation_candidates(Path(canonical)):
            if not _local_path(path):
                continue
            candidate = os.path.normpath(str(path))
            if not candidate.startswith(base):
                continue
            resolved = os.path.normpath(os.path.realpath(candidate))
            if not resolved.startswith(base):
                continue
            found = _executable(Path(resolved))
            if found is not None:
                return found
    if in_allowed_root:
        raise ValueError('Choose the OneTagger CLI executable or the folder containing it')
    raise ValueError('Select a OneTagger CLI in your home, application, or Workbench folders')


def cli_executable(configured_path=None, *, allowed_roots=None):
    """Recheck the saved selection or look in trusted process configuration."""
    setting = configured_path or os.environ.get(CLI_SETTING)
    if setting is not None:
        try:
            if configured_path and allowed_roots is not None:
                return resolve_browser_cli_path(setting, allowed_roots)
            return resolve_cli_path(setting)
        except ValueError:
            return None

    current = Path.cwd().resolve()
    for value in os.environ.get('PATH', '').split(os.pathsep):
        candidate = Path(value)
        try:
            if not candidate.is_absolute() or candidate.resolve() == current:
                continue
        except (OSError, RuntimeError):
            continue
        for path in _cli_candidates(candidate):
            found = _executable(path)
            if found is not None:
                return found
    return None


def cli_status(configured_path=None, *, allowed_roots=None):
    available = cli_executable(configured_path, allowed_roots=allowed_roots) is not None
    return {'available': available, 'configured_path': configured_path or '',
            'providers': [{'id': identity, 'label': label} for identity, label in PROVIDERS.items()],
            'max_tracks': MAX_TRACKS, 'max_bytes': MAX_AUDIO_BYTES,
            'error': 'The saved OneTagger CLI is unavailable. Select the CLI again.' if configured_path and not available else None}


def _run(executable, arguments, directory, progress, timeout, *, tail=False, stdin=subprocess.DEVNULL,
         failure='OneTagger could not complete the run. Check that the installed CLI supports selection reports.'):
    """Drain the child's pipe into bounded memory while polling cancellation."""
    progress()
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    try:
        process = subprocess.Popen([str(executable), *arguments], cwd=directory, shell=False,
                                   stdin=stdin, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=flags,
                                   umask=0o077 if os.name == 'posix' else -1)
    except OSError:
        raise ValueError('Could not start the installed OneTagger CLI') from None

    output = bytearray()
    overflow = False
    read_failed = False

    def read_output():
        nonlocal overflow, read_failed
        try:
            with process.stdout as stream:
                while chunk := stream.read1(8192):
                    if tail:
                        output.extend(chunk)
                        if len(output) > OUTPUT_LIMIT:
                            del output[:len(output) - OUTPUT_LIMIT]
                    else:
                        space = OUTPUT_LIMIT - len(output)
                        output.extend(chunk[:space])
                        overflow |= len(chunk) > space
        except OSError:
            read_failed = True

    reader = Thread(target=read_output, daemon=True)
    deadline = monotonic() + timeout
    try:
        reader.start()
        while process.poll() is None:
            progress()
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ValueError('OneTagger did not finish within the time limit')
            try:
                process.wait(timeout=min(0.25, remaining))
            except subprocess.TimeoutExpired:
                continue
        progress()
        reader.join(timeout=2)
        if process.returncode != 0:
            raise ValueError(failure)
        if reader.is_alive() or read_failed or overflow:
            raise ValueError('Could not read a complete OneTagger CLI response')
        return bytes(output)
    finally:
        if process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                process.wait()
        if reader.is_alive():
            reader.join(timeout=2)


def run_catalog_lookup(catalog_track_id, *, cli_path=None, allowed_roots=None):
    """Fetch catalog evidence for one explicit ID without opening an audio file."""
    catalog_track_id = catalog_id(catalog_track_id)
    token = os.environ.get('ONETAGGER_BEATPORT_TOKEN', '')
    if not (0 < len(token) <= 8192 and all(32 < ord(ch) < 127 for ch in token)):
        raise ValueError('Configure approved Beatport API access in OneTagger before looking up a track')
    executable = cli_executable(cli_path, allowed_roots=allowed_roots)
    if executable is None:
        raise ValueError('Select the OneTagger CLI in OneTagger enrichment first')

    failure = 'Beatport lookup failed. Check your approved access and use OneTagger 2.6.1 or newer.'
    with TemporaryDirectory(prefix='workbench-onetagger-lookup-') as directory:
        with TemporaryFile(dir=directory) as payload:
            payload.write(json.dumps({'track_id': catalog_track_id}).encode('utf-8'))
            payload.seek(0)
            output = _run(executable, ['lookup', '--json', '--provider', 'beatport'], directory,
                          lambda: None, 30, stdin=payload, failure=failure)
    try:
        reply = decode_report(output)
    except ValueError:
        raise ValueError('OneTagger returned invalid catalog evidence') from None
    if not isinstance(reply, dict) or reply.get('schema') != 2 or reply.get('provider') != 'Beatport':
        raise ValueError('OneTagger returned unsupported catalog evidence')
    candidates = reply.get('candidates')
    if reply.get('status') in ('no_match', 'ambiguous') and candidates == []:
        return None
    if reply.get('status') != 'matched' or not isinstance(candidates, list) or len(candidates) != 1:
        raise ValueError('OneTagger did not return a unique Beatport track')
    candidate = candidates[0]
    if not isinstance(candidate, dict) or candidate.get('track_id') != catalog_track_id:
        raise ValueError('OneTagger returned a different Beatport track ID')
    try:
        release_id = catalog_id(candidate.get('release_id'))
    except ValueError:
        raise ValueError('OneTagger did not verify a Beatport release ID') from None
    artist, title = candidate.get('artist'), candidate.get('title')
    if not all(isinstance(value, str) and value.strip() and len(value) <= 512 for value in (artist, title)):
        raise ValueError('OneTagger returned incomplete track evidence')
    return {'track_id': catalog_track_id, 'release_id': release_id, 'artist': artist, 'title': title}


def _report_roots():
    """Mirror OneTagger's ProjectDirs preference directory on desktop platforms."""
    home = Path.home()
    if sys.platform == 'win32':
        candidates = (Path(os.environ['APPDATA']), home / 'AppData' / 'Roaming') if os.environ.get('APPDATA') else (home / 'AppData' / 'Roaming',)
        return tuple(base / 'OneTagger' / 'OneTagger' / 'config' / 'runs' for base in candidates if base.is_absolute())
    if sys.platform == 'darwin':
        return (home / 'Library' / 'Preferences' / 'com.OneTagger.OneTagger' / 'runs',)
    cfg = Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config')
    return ((cfg if cfg.is_absolute() else home / '.config') / 'onetagger' / 'runs',)


def _read_report(output, manifest, provider):
    prefix = b'Results JSON: '
    paths = [line[len(prefix):] for line in output.splitlines() if line.startswith(prefix)]
    if len(paths) != 1:
        raise ValueError('OneTagger did not identify a selection results report')

    try:
        path = Path(paths[0].decode('utf-8'))
        expected = REPORT_NAME.fullmatch(path.name)
        if not path.is_absolute() or not expected or path.is_symlink() or path.is_junction():
            raise ValueError()
        roots = {root.resolve() for root in _report_roots()}
        if path.resolve(strict=True).parent not in roots:
            raise ValueError()

        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or (hasattr(os, 'geteuid') and info.st_uid != os.geteuid()):
                raise ValueError()
            if not os.path.samestat(info, path.lstat()):
                raise ValueError()
            data = stream.read(MAX_BYTES + 1)
    except (OSError, ValueError, RuntimeError):
        raise ValueError('Could not open the OneTagger selection report from its results folder') from None

    if len(data) > MAX_BYTES:
        raise ValueError('The OneTagger selection report is larger than 8 MiB')
    report = validate_report(decode_report(data), manifest)
    if report['run_id'] != expected[1] or report['cancelled']:
        raise ValueError('OneTagger did not finish the selected enrichment run')
    if any(attempt['provider'].casefold() != provider or attempt['used_shazam']
           for row in report['rows'].values() for attempt in row['attempts']):
        raise ValueError('OneTagger reported an unexpected enrichment provider')
    report.update(digest=sha256(data).hexdigest(), digest_basis='cli_json_bytes')
    return report


def _config(executable, directory, provider, overwrite, progress):
    raw = _run(executable, ['--autotagger-config'], directory,
               lambda: progress(0, 'Checking the OneTagger CLI'), 15)
    try:
        defaults = json.loads(raw)
        if not isinstance(defaults, dict) or not isinstance(defaults.get('custom', {}), dict):
            raise ValueError()
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('The installed OneTagger CLI did not return an AutoTagger configuration') from None

    custom = defaults.get('custom', {})
    # Keep version-specific defaults. Restrict the fields and neutralize options
    # that can send more than catalog metadata or write outside the input files.
    defaults.update(platforms=[provider], tags=['album', 'genre', 'releaseDate', 'label'],
                    path=None, threads=1, providerSlowdown=2, strictness=0.9,
                    overwrite=overwrite, overwriteTags=[],
                    matchDuration=True, maxDurationDifference=5, matchById=False,
                    postCommand=None, spotify=None, custom={provider: custom[provider]} if provider in custom else {},
                    moveSuccess=False, moveSuccessPath=None, moveFailed=False, moveFailedPath=None,
                    enableShazam=False, forceShazam=False, parseFilename=False,
                    albumArtFile=False, coverFilename=None, removeAllCovers=False,
                    includeSubfolders=False, writeLrc=False, enhancedLrc=False,
                    mergeGenres=False, multiplatform=False, albumTagging=False, skipTagged=False)
    return defaults


def run_autotagger(directory: Path, manifest: dict, provider: str, overwrite: bool, progress, *,
                   cli_path=None, allowed_roots=None):
    if not isinstance(provider, str) or provider not in PROVIDERS or type(overwrite) is not bool:
        raise ValueError('Choose an available OneTagger enrichment provider')
    executable = cli_executable(cli_path, allowed_roots=allowed_roots)
    if executable is None:
        raise ValueError('Install a compatible OneTagger CLI before enriching files')

    try:
        directory = directory.resolve(strict=True)
        audio = directory / 'audio'
        if audio.resolve(strict=True) != audio:
            raise ValueError()
        if not 1 <= len(manifest['tracks']) <= MAX_TRACKS:
            raise ValueError()
        for row in manifest['tracks']:
            path = Path(row['local_path'])
            if not path.is_relative_to(audio) or path.resolve(strict=True) != path or not path.is_file():
                raise ValueError()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        raise ValueError('Choose audio copies from this OneTagger enrichment run') from None

    config = _config(executable, directory, provider, overwrite, progress)
    config_path = directory / 'config.json'
    manifest_path = directory / 'selection.json'
    try:
        with config_path.open('x', encoding='utf-8') as stream:
            json.dump(config, stream, ensure_ascii=False)
        with manifest_path.open('x', encoding='utf-8') as stream:
            json.dump(manifest, stream, ensure_ascii=False)
    except (OSError, UnicodeError):
        raise ValueError('Could not prepare the OneTagger CLI selection') from None

    output = _run(executable, ['autotagger', '--path', str(audio), '--config', str(config_path),
                               '--selection-manifest', str(manifest_path)], directory,
                  lambda: progress(50, 'Enriching audio copies with OneTagger'), 1800, tail=True)
    progress(95, 'Checking the OneTagger results report')
    return _read_report(output, manifest, provider)
