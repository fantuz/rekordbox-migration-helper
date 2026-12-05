"""Compare captured paths without accessing audio, volumes, or cloud providers."""
from collections import defaultdict
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from unicodedata import normalize

from cloud_candidates import recorded_content_prefix
from reference_views import path_volume, recorded_path


MAX_REVIEW_ROOTS = 64
MAX_REVIEW_ROOT_LENGTH = 4096


@dataclass(frozen=True, slots=True)
class ReviewPath:
    root: PurePath
    stripped_root: PurePath
    relative: tuple[str, ...]


def _parsed(value):
    path = value if isinstance(value, PurePath) else recorded_path(value)
    if path is not None and path.is_absolute() and '..' not in path.parts:
        return path
    return None


def validate_review_roots(values):
    """Normalize explicit recorded prefixes without interpreting them as local paths."""
    if not isinstance(values, list) or len(values) > MAX_REVIEW_ROOTS:
        raise ValueError('Choose up to 64 recorded roots')
    roots = {}
    for value in values:
        if not isinstance(value, str) or len(value) > MAX_REVIEW_ROOT_LENGTH:
            raise ValueError('Choose an absolute recorded folder')
        path = _parsed(value)
        if path is None:
            raise ValueError('Choose an absolute recorded folder')
        roots.setdefault(path, path.as_posix())
    return list(roots.values())


def _explicit_roots(roots):
    paths = [path for value in roots if (path := _parsed(value)) is not None]
    return sorted(paths, key=lambda path: -len(path.parts))


@lru_cache(maxsize=4096)
def _shared_path(kind, *segments):
    """One path object per recorded root, for each spelling of it.

    Grouping reads the parts of each track's root and adds it to a set. A pure
    path derives its parts and its hash from its text once per object, so the
    tracks under one root share that work instead of repeating it. Segments
    are text, never paths: two spellings of one Windows root are equal as
    paths, and each must keep the spelling its own records show.
    """
    return kind(*segments)


def _inferred_root(path):
    parts = path.parts
    if isinstance(path, PureWindowsPath):
        if len(parts) > 3 and parts[1].casefold() == 'users':
            return _shared_path(type(path), *parts[:3])
    elif isinstance(path, PurePosixPath):
        if len(parts) > 3 and parts[1] in ('Users', 'home'):
            return _shared_path(type(path), *parts[:3])
        if len(parts) > 2:
            first = parts[1].casefold()
            if first == 'contents' or (first.startswith('contents_') and recorded_content_prefix(path)):
                return _shared_path(type(path), *parts[:2])
    return _shared_path(type(path), path_volume(path))


def _review_path(value, explicit):
    path = _parsed(value)
    if path is None:
        return None
    parts = path.parts
    for prefix in explicit:
        if path.is_relative_to(prefix):
            tail = parts[len(prefix.parts):]
            return ReviewPath(prefix, prefix, tail) if tail else None

    root = _inferred_root(path)
    root_parts = root.parts
    tail = parts[len(root_parts):]
    if not tail:
        return None
    if len(tail) > 2 and tail[0].casefold() == 'music':
        # Keyed by text: a Windows root compares without case, and a label keeps its own spelling.
        return ReviewPath(root, _shared_path(type(root), *root_parts, tail[0]), tail[1:])
    return ReviewPath(root, root, tail)


def review_root(path, roots=()):
    return _review_path(path, _explicit_roots(roots))


def review_path_reader(roots=()):
    """Compile explicit prefixes once for a collection request."""
    explicit = _explicit_roots(roots)
    return lambda path: _review_path(path, explicit)


def _current_paths(tracks, roots, read_path=None):
    read = cache(review_path_reader(roots)) if read_path is None else read_path
    for track in tracks:
        value = track.get('current_path')
        yield track, read(value) if isinstance(value, str) else None


def _fold(value):
    return normalize('NFC', normalize('NFC', value).casefold())


def root_summary(tracks, roots=()):
    """Report one recorded root per recognized current path."""
    labels = {}
    for _, path in _current_paths(tracks, roots):
        if path is not None:
            label = path.root.as_posix()
            labels[path.root] = min(label, labels.get(path.root, label))
    return sorted(labels.values(), key=lambda label: (_fold(label), label))


def relative_groups(tracks, roots=(), *, read_path=None):
    """Require a shared folder and filename plus at least two recorded roots."""
    groups = defaultdict(list)
    origins = defaultdict(set)
    for track, path in _current_paths(tracks, roots, read_path):
        if path is not None and len(path.relative) >= 2:
            tail = tuple(_fold(part) for part in path.relative)
            groups[tail].append(track)
            origins[tail].add(path.root)
    for tail, members in groups.items():
        if len(origins[tail]) >= 2:
            yield tail, members
