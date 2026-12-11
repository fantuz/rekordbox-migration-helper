"""Track app-owned unpublished catalogs separately from original input files."""

from contextlib import contextmanager
import shutil
import stat

from report_files import save_json

MARKER = 'import-pending.json'
CATALOG_FILES = ('catalog.sqlite3', 'catalog.sqlite3-wal', 'catalog.sqlite3-shm', 'catalog.sqlite3-journal')


@contextmanager
def new_workspace(folder, logger):
    """Claim an unused workspace folder; remove it only if this attempt never published state."""
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError as error:
        raise ValueError('This workspace folder already exists. Open Saved workspaces or Manage investigations, or start a new import.') from error
    owned = folder.lstat()
    completed = False
    try:
        save_json(folder / MARKER, {'kind': 'paired-import'})
        yield folder
        completed = True
    finally:
        try:
            # Do not follow links, and preserve any existing state even if a later step fails.
            current = folder.lstat()
            state = folder / 'state.json'
            if (stat.S_ISDIR(current.st_mode) and not folder.is_junction()
                    and (current.st_dev, current.st_ino) == (owned.st_dev, owned.st_ino)):
                if completed and state.is_file() and not state.is_symlink() and not state.is_junction():
                    (folder / MARKER).unlink(missing_ok=True)
                elif not state.exists() and not state.is_symlink():
                    if incomplete_stamps(folder) is not None:
                        shutil.rmtree(folder)
                    elif not any(folder.iterdir()):
                        folder.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            # The marker and catalog remain visible in Manage investigations if removal fails.
            logger.warning('Could not finish cleaning a paired import folder', exc_info=True)


def incomplete_stamps(folder):
    """Recognize fingerprints for app import artifacts, without following links or unknown file trees."""
    try:
        if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            return None
        stamps, recognizable = [], False

        def record(path):
            nonlocal recognizable
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or path.is_junction():
                return False
            relative = path.relative_to(folder).as_posix()
            recognizable |= path.name in (MARKER, *CATALOG_FILES)
            stamps.append((relative, info.st_size, info.st_mtime_ns, info.st_ino))
            return True

        for path in folder.iterdir():
            if path.name in (MARKER, *CATALOG_FILES) or (path.name.startswith('.report-') and path.suffix == '.tmp'):
                if not record(path):
                    return None
            elif path.name.startswith('.catalog-') and path.is_dir() and not path.is_symlink() and not path.is_junction():
                for child in path.iterdir():
                    if child.name not in CATALOG_FILES or not record(child):
                        return None
            else:
                # A published state, a link, or unrelated data makes this ineligible.
                return None
        return sorted(stamps) if recognizable else None
    except OSError:
        return None


def sweep_stale_attempts(data, logger):
    """Remove scratch catalog attempts that an earlier run left in a workspace folder (#192).

    Only a ``.catalog-*`` folder that holds nothing but catalog files is removed, and only at start-up,
    before any import of this run can own one. A published workspace keeps its own files."""
    removed = 0
    try:
        folders = [p for p in data.iterdir() if len(p.name) == 32 and p.is_dir() and not p.is_symlink() and not p.is_junction()]
    except OSError:
        return 0
    for folder in folders:
        try:
            attempts = [p for p in folder.iterdir() if p.name.startswith('.catalog-')]
        except OSError:
            continue
        for attempt in attempts:
            try:
                if (not attempt.is_dir() or attempt.is_symlink() or attempt.is_junction()
                        or any(child.name not in CATALOG_FILES or not child.is_file() or child.is_symlink()
                               for child in attempt.iterdir())):
                    continue
                shutil.rmtree(attempt)
                removed += 1
            except OSError:
                logger.warning('Could not remove an unfinished import scratch folder', exc_info=True)
    return removed
