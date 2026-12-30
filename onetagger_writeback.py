"""Publish one explicitly reviewed OneTagger copy with a retained original backup."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import stat
import sys

from werkzeug.exceptions import Conflict

from media import cloud_placeholder

CHUNK_SIZE = 1024 * 1024
_DIR_FD = os.name == 'posix' and os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW')
_NO_FOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_BINARY = getattr(os, 'O_BINARY', 0)
_CHANGED = 'An audio file changed after the OneTagger review. Refresh the review.'
# Each staged copy beside an original is recorded in the backup folder before
# it is created, so a later start can remove one that a stopped write-back left.
STAGED_RECORD = '.staged.json'
_STAGED_NAME = re.compile(r'\.workbench-onetagger-[0-9a-f]{32}\.tmp')


class UnconfirmedReplacement(Conflict):
    """The rename may have completed. The caller must report the retained backup."""
    description = 'The audio replacement could not be verified. The original backup was kept.'


def _identity(info):
    return info.st_dev, info.st_ino


def _stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _ordinary(info):
    return (not stat.S_ISLNK(info.st_mode) and not cloud_placeholder(info)
            and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _absolute(path):
    path = Path(path)
    if (not path.is_absolute() or not path.name or '..' in path.parts
            or str(path).startswith(('//', '\\\\')) or any(ord(c) < 32 for c in str(path))):
        raise ValueError('OneTagger write-back requires ordinary absolute file paths')
    if os.name == 'nt' and any(os.path.isreserved(part) for part in path.parts[1:]):
        raise ValueError('OneTagger write-back requires ordinary Windows file names')
    # macOS provides these system aliases even on clean native installations.
    if sys.platform == 'darwin' and path.parts[1] in ('var', 'tmp', 'etc'):
        prefix = Path('/', path.parts[1])
        private = Path('/private') / prefix.name
        if prefix.is_symlink() and prefix.resolve() == private:
            path = private.joinpath(*path.parts[2:])
    return path


def _directories(path):
    identities = []
    for directory in (*reversed(path.parents), path):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or not _ordinary(info):
            raise ValueError('OneTagger write-back requires ordinary folders without links or placeholders')
        identities.append((directory, _identity(info)))
    return tuple(identities)


@dataclass(frozen=True)
class _Entry:
    path: Path
    fd: int | None
    parents: tuple

    def recheck_folders(self):
        if _directories(self.path.parent) != self.parents:
            raise Conflict('An audio or backup folder changed during OneTagger write-back')

    def stat(self):
        if self.fd is None:
            return self.path.lstat()
        return os.stat(self.path.name, dir_fd=self.fd, follow_symlinks=False)

    def open(self, flags, mode=0o600):
        if self.fd is None:
            return os.open(self.path, flags, mode)
        return os.open(self.path.name, flags, mode, dir_fd=self.fd)

    def discard(self, identity):
        try:
            # Never delete somebody else's replacement of a transient file.
            if _identity(self.stat()) != identity:
                return
            if self.fd is None:
                self.path.unlink()
            else:
                os.unlink(self.path.name, dir_fd=self.fd)
        except OSError:
            pass


@contextmanager
def _entry(path):
    parents = _directories(path.parent)
    fd = None
    try:
        if _DIR_FD:
            for directory, expected in parents:
                flags = os.O_RDONLY | os.O_DIRECTORY | _NO_FOLLOW
                opened = os.open(directory, flags) if fd is None else os.open(directory.name, flags, dir_fd=fd)
                if fd is not None:
                    os.close(fd)
                fd = opened
                if _identity(os.fstat(fd)) != expected:
                    raise Conflict('An audio or backup folder changed during OneTagger write-back')
        yield _Entry(path, fd, parents)
    finally:
        if fd is not None:
            os.close(fd)


def _matches(info, expected, *, opened=False):
    if not stat.S_ISREG(info.st_mode) or not _ordinary(info):
        return False
    current = _stamp(info)
    # Windows reports different timestamp precision for descriptor and path stats.
    if opened and os.name == 'nt':
        return current[:3] == expected[:3]
    return info.st_nlink == 1 and current == expected


def _validate(entry, expected):
    info = entry.stat()
    if not _matches(info, expected):
        raise Conflict(_CHANGED)
    return info


def _transfer(source, target, expected, checkpoint, *, permissions=None):
    source_flags = os.O_RDONLY | _BINARY | _NO_FOLLOW | getattr(os, 'O_NONBLOCK', 0)
    target_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY | _NO_FOLLOW
    source.recheck_folders()
    target.recheck_folders()
    _validate(source, expected)
    identity = None
    try:
        with os.fdopen(source.open(source_flags), 'rb') as input_file:
            if not _matches(os.fstat(input_file.fileno()), expected, opened=True):
                raise Conflict(_CHANGED)
            with os.fdopen(target.open(target_flags), 'wb') as output:
                fd = output.fileno()
                identity = _identity(os.fstat(fd))
                if _identity(target.stat()) != identity:
                    raise Conflict('The temporary OneTagger output changed')
                remaining = expected[2]
                while remaining:
                    checkpoint()
                    chunk = input_file.read(min(remaining, CHUNK_SIZE))
                    if not chunk:
                        raise Conflict(_CHANGED)
                    output.write(chunk)
                    remaining -= len(chunk)
                if not _matches(os.fstat(input_file.fileno()), expected, opened=True):
                    raise Conflict(_CHANGED)
                _validate(source, expected)
                output.flush()
                if permissions is not None:
                    mode = stat.S_IMODE(permissions.st_mode) & 0o777
                    if hasattr(os, 'fchown'):
                        info = os.fstat(fd)
                        if (info.st_uid, info.st_gid) != (permissions.st_uid, permissions.st_gid):
                            os.fchown(fd, permissions.st_uid, permissions.st_gid)
                    if hasattr(os, 'fchmod'):
                        os.fchmod(fd, mode)
                    else:
                        target.recheck_folders()
                        if _identity(target.stat()) != identity:
                            raise Conflict('The temporary OneTagger output changed')
                        os.chmod(target.path, mode)
                os.fsync(fd)
    except BaseException:
        # Windows must close the output before removing it.
        if identity is not None:
            target.discard(identity)
        raise
    return identity


def _exists(entry):
    try:
        entry.stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _record_staged(journal, staged, original, original_info, size):
    """Durably note a staged copy's path before creating it; return the note's identity."""
    content = json.dumps({'staged': str(staged), 'original': str(original),
                          'device': original_info.st_dev, 'size': size}).encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY | _NO_FOLLOW
    journal.recheck_folders()
    with os.fdopen(journal.open(flags), 'wb') as output:
        identity = _identity(os.fstat(output.fileno()))
        try:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            output.close()
            journal.discard(identity)
            raise
    if journal.fd is not None:
        os.fsync(journal.fd)
    return identity


def _staged_note(note):
    """Read a staged-copy note; None when it is not one this module wrote."""
    try:
        info = note.lstat()
        if not stat.S_ISREG(info.st_mode) or not _ordinary(info) or info.st_size > 64 * 1024:
            return None
        value = json.loads(note.read_bytes())
    except (OSError, ValueError):
        return None
    if (not isinstance(value, dict) or set(value) != {'staged', 'original', 'device', 'size'}
            or not all(isinstance(value[key], str) for key in ('staged', 'original'))
            or any(type(value[key]) is not int for key in ('device', 'size'))):
        return None
    try:
        staged, original = _absolute(value['staged']), _absolute(value['original'])
    except ValueError:
        return None
    if not _STAGED_NAME.fullmatch(staged.name) or staged.parent != original.parent:
        return None
    return staged, value['device'], value['size']


def discard_staged(operation):
    """Remove staged copies that a stopped write-back left beside the originals.

    Only paths noted in this operation's backup folder are considered. A file is
    removed only while it is still an ordinary, unlinked file on the original's
    device and no larger than the tagged copy. Returns the number removed.
    """
    removed = 0
    try:
        notes = sorted(p for p in Path(operation).iterdir() if p.name.endswith(STAGED_RECORD))
    except OSError:
        return removed
    for note in notes:
        details = _staged_note(note)
        if details is None:
            continue
        staged, device, size = details
        try:
            with _entry(staged) as entry:
                try:
                    info = entry.stat()
                except FileNotFoundError:
                    info = None
                if info is not None:
                    if (not stat.S_ISREG(info.st_mode) or not _ordinary(info) or info.st_nlink != 1
                            or info.st_dev != device or info.st_size > size):
                        continue
                    entry.discard(_identity(info))
                    if _exists(entry):
                        continue
                    removed += 1
        except (OSError, ValueError, Conflict):
            # Keep the note while the folder is unavailable, for example an unmounted drive.
            continue
        try:
            note.unlink()
        except OSError:
            pass
    return removed


def replace_audio(original, tagged_copy, source_stamp, copy_stamp, backup, checkpoint=None, *, publish=None):
    """Back up original bytes, then atomically install a fresh copy of the tagged bytes.

    The optional publish callback can synchronize the final commit with the
    caller's review state. Work before that boundary can be cancelled.
    """
    original, tagged_copy, backup = map(_absolute, (original, tagged_copy, backup))
    if len({original, tagged_copy, backup}) != 3:
        raise ValueError('Choose distinct audio, tagged copy and backup paths')
    if any(not isinstance(value, (list, tuple)) or len(value) != 5
           or any(type(item) is not int for item in value) or value[2] <= 0
           for value in (source_stamp, copy_stamp)):
        raise ValueError('OneTagger write-back requires verified nonempty audio files')
    source_stamp, copy_stamp = list(source_stamp), list(copy_stamp)
    if source_stamp[:2] == copy_stamp[:2]:
        raise ValueError('The OneTagger copy must be a separate audio file')
    check = checkpoint if checkpoint is not None else lambda: None

    with _entry(original) as source, _entry(tagged_copy) as copy, _entry(backup) as saved:
        original_info = _validate(source, source_stamp)
        _validate(copy, copy_stamp)
        if not original_info.st_mode & 0o222 or not os.access(original, os.W_OK):
            raise ValueError('The original audio file is read-only')
        staged = _Entry(original.with_name('.workbench-onetagger-' + token_hex(16) + '.tmp'),
                        source.fd, source.parents)
        journal = _Entry(backup.with_name(backup.name + STAGED_RECORD), saved.fd, saved.parents)
        saved_id = staged_id = journal_id = None
        replaced = retain_backup = False
        try:
            check()
            saved_id = _transfer(source, saved, source_stamp, check)
            if saved.fd is not None:
                os.fsync(saved.fd)
            journal_id = _record_staged(journal, staged.path, original, original_info, copy_stamp[2])
            staged_id = _transfer(copy, staged, copy_stamp, check, permissions=original_info)
            staged_stamp = _stamp(staged.stat())
            if tuple(staged_stamp[:2]) != staged_id or staged_stamp[2] != copy_stamp[2]:
                raise Conflict('The temporary OneTagger output changed')
            backup_stamp = _stamp(saved.stat())
            if tuple(backup_stamp[:2]) != saved_id or backup_stamp[2] != source_stamp[2]:
                raise Conflict('The OneTagger backup changed')
            check()

            def commit():
                nonlocal replaced, retain_backup
                if replaced:
                    raise RuntimeError('OneTagger write-back was already published')
                check()
                source.recheck_folders()
                copy.recheck_folders()
                saved.recheck_folders()
                _validate(saved, backup_stamp)
                _validate(staged, staged_stamp)
                _validate(copy, copy_stamp)
                _validate(source, source_stamp)
                # An interruption can arrive after the rename but before Python
                # records success. From here on, discard a backup only if the
                # original is confirmed unchanged after a failed rename.
                retain_backup = True
                try:
                    if source.fd is None:
                        os.replace(staged.path, original)
                    else:
                        os.replace(staged.path.name, original.name, src_dir_fd=source.fd, dst_dir_fd=source.fd)
                except OSError as error:
                    try:
                        source.recheck_folders()
                        _validate(source, source_stamp)
                    except (OSError, Conflict, ValueError):
                        raise UnconfirmedReplacement() from error
                    retain_backup = False
                    raise
                replaced = True
                try:
                    info = source.stat()
                    if not _ordinary(info) or _identity(info) != staged_id or info.st_size != copy_stamp[2]:
                        raise Conflict(_CHANGED)
                    return _stamp(info)
                except (OSError, Conflict) as error:
                    raise UnconfirmedReplacement() from error

            output = publish(commit) if publish is not None else commit()
            if not replaced:
                raise RuntimeError('OneTagger write-back did not publish the reviewed audio')
            return output
        finally:
            if staged_id is not None:
                staged.discard(staged_id)
            if journal_id is not None and not _exists(staged):
                journal.discard(journal_id)
            if saved_id is not None and not retain_backup:
                saved.discard(saved_id)
