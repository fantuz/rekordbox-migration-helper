"""Compare recorded Rekordbox USB names without opening media or changing links."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re
import unicodedata

from cloud_candidates import CONTENT_FOLDER
from duplicate_evidence import DURATION_TOLERANCE_SECONDS
from metadata_sidecars import is_name_sidecar
from migration_readiness import finite
from reference_views import recorded_path
from storage_sizes import byte_count


PATH_FIELDS = ('current_path', 'xml_location', 'original_path')
COLLISION_SUFFIX = re.compile(r'\s*\([1-9][0-9]*\)$')
# The start of every export folder name, to rule out a path before its folders are compared.
CONTENT_NAME = re.compile('contents_', re.I)
TRUNCATION_LENGTHS = range(32, 49)
# Broad prefixes and repeated generic names cannot identify one reliable
# candidate. Mark an overflowing bucket ambiguous without comparing all pairs.
AMBIGUOUS_BUCKET_SIZE = 64


@dataclass(frozen=True, slots=True)
class _Reference:
    track: dict
    key: str
    stem: str
    raw_stem: str
    extension: str
    exported: bool
    size: int | None
    duration: float | None

    @classmethod
    def from_path(cls, track, path):
        if path is None or not path.suffix or is_name_sidecar(path.name):
            return None
        exported = _exported(path)
        # Keep punctuation and mix/version words in original names.
        stem = unicodedata.normalize('NFC', path.stem).casefold()
        stripped = COLLISION_SUFFIX.sub('', stem) if exported else stem
        if not stripped:
            return None
        key = path.as_posix()
        if isinstance(path, PureWindowsPath):
            key = key.casefold()
        return cls(track, key, stripped, stem, path.suffix.casefold(), exported,
                   byte_count(track.get('size', track.get('size_bytes')), minimum=1),
                   finite(track.get('duration', track.get('duration_seconds'))))

    @property
    def collision(self):
        return self.raw_stem != self.stem

    @property
    def name(self):
        return self.extension, self.stem


def _exported(path):
    return any(CONTENT_FOLDER.fullmatch(part) for part in path.parts[1:-1])


def _primary_path(track):
    for field in PATH_FIELDS:
        if (path := recorded_path(track.get(field))) is not None:
            return path
    return None


def _name_rules(export, original):
    if export.extension != original.extension or export.raw_stem == original.stem:
        return []
    rules = ['collision_suffix'] if export.collision else []
    if export.stem == original.stem:
        return rules
    if len(export.stem) in TRUNCATION_LENGTHS and original.stem.startswith(export.stem):
        return [*rules, 'truncated_name']
    return []


def _numeric_rules(export, original):
    rules = []
    if export.size is not None and export.size == original.size:
        rules.append('same_size')
    if (export.duration is not None and original.duration is not None
            and export.duration > 0 and original.duration > 0
            and abs(export.duration - original.duration) <= DURATION_TOLERANCE_SECONDS):
        rules.append('close_duration')
    return rules


def _add(bucket, key, ref):
    entries = bucket[key]
    if entries is not None:
        if len(entries) < AMBIGUOUS_BUCKET_SIZE:
            entries.append(ref)
        else:
            bucket[key] = None


def _original_matches(export, originals, *, needs_corroboration):
    matches = [(original, _numeric_rules(export, original)) for original in originals]
    corroborated = [(original, rules) for original, rules in matches if rules]
    return corroborated if corroborated or needs_corroboration else matches


def usb_candidates(tracks):
    """Yield anchored groups of recorded USB copies linked to one original path."""
    located, any_export = [], False
    for track in tracks:
        if (path := _primary_path(track)) is not None:
            located.append((track, path))
            any_export = any_export or (CONTENT_NAME.search(str(path)) is not None and _exported(path))
    if not any_export:
        # Every group is anchored on an exported copy. Most libraries record none, and
        # describing each of their files would be the slowest part of counting candidates.
        return
    exports, originals = [], []
    for track, path in located:
        if (ref := _Reference.from_path(track, path)) is not None:
            (exports if ref.exported else originals).append(ref)

    exact_names = {ref.name for ref in exports if ref.collision}
    literal_names = {(ref.extension, ref.raw_stem) for ref in exports if ref.collision}
    prefix_names = {ref.name for ref in exports if len(ref.stem) in TRUNCATION_LENGTHS}
    prefix_lengths = defaultdict(set)
    for extension, stem in prefix_names:
        prefix_lengths[extension].add(len(stem))

    exact, prefixes = defaultdict(list), defaultdict(list)
    for original in originals:
        if original.name in exact_names or original.name in literal_names:
            _add(exact, original.name, original)
        for length in prefix_lengths.get(original.extension, ()):
            if len(original.stem) > length:
                name = original.extension, original.stem[:length]
                if name in prefix_names:
                    _add(prefixes, name, original)

    groups = {}
    for export in exports:
        # An unchanged original filename is a competing explanation for the
        # numeric ending, which may be part of the original title.
        if export.collision and (export.extension, export.raw_stem) in exact:
            continue
        exact_matches = exact.get(export.name, []) if export.collision else []
        if exact_matches is None:
            continue
        if exact_matches:
            matches = _original_matches(export, exact_matches, needs_corroboration=False)
        else:
            prefix_matches = prefixes.get(export.name, [])
            if prefix_matches is None:
                continue
            matches = _original_matches(export, prefix_matches, needs_corroboration=True)
        paths = {candidate.key for candidate, _ in matches}
        if len(paths) != 1:
            continue
        key = paths.pop()
        members, rules = groups.setdefault(key, ({}, {}))
        export_id = export.track['id']
        members[export_id] = export.track
        name_rules = _name_rules(export, matches[0][0])
        for candidate, _ in matches:
            members[candidate.track['id']] = candidate.track
        numeric_rules = {rule for _, values in matches for rule in values}
        rules[export_id] = name_rules + [rule for rule in ('same_size', 'close_duration') if rule in numeric_rules]
    for key, (members, rules) in groups.items():
        if len(members) > 1:
            yield key, list(members.values()), rules


def usb_record_links(tracks):
    """Yield rows with explicit original paths matching their altered USB name."""
    for track in tracks:
        original_path = track.get('original_path')
        if not original_path:
            continue
        for field in ('current_path', 'xml_location'):
            export = _Reference.from_path(track, recorded_path(track.get(field)))
            if export is None or not export.exported:
                continue
            original = _Reference.from_path(track, recorded_path(original_path))
            if original and not original.exported and (rules := _name_rules(export, original)):
                yield track, [*rules, 'recorded_original']
                break
