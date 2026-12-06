"""Own only marked temporary directories; never delete user-selected sources."""
from contextlib import contextmanager
from pathlib import Path
from threading import Condition
from uuid import uuid4
import atexit
import json
import os
import shutil
import time

OWNER='LibraryWorkbench temporary analysis v1'
MARKS=('.lock','owner.json')
LOCK_ONLY_GRACE=60  # seconds; a start takes its new lock within moments of creating it


def remove_marked(path):
    """Remove a marked folder with its marks last: a removal cut short by a kill is still recognised and finished later."""
    with os.scandir(path) as listing:entries=list(listing)
    for entry in entries:
        if entry.name in MARKS:continue
        if entry.is_dir(follow_symlinks=False) and not entry.is_junction():shutil.rmtree(entry.path)
        else:os.unlink(entry.path)
    shutil.rmtree(path)


def file_lock(path):
    if path.is_symlink():return None
    stream=path.open('a+b')
    try:
        if stream.seek(0,2)==0:stream.write(b'0');stream.flush()
        stream.seek(0)
    except BaseException:
        stream.close();raise  # On a full disk: an open stream would keep Windows from removing the file.
    try:
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:stream.close();return None
    return stream


class TemporaryWorkspace:
    def __init__(self,base):
        self.base=Path(base).resolve();self.parent=self.base/'.temporary'
        if self.parent.is_symlink():raise ValueError('The managed temporary folder cannot be a symbolic link')
        self.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.recovered=self.recover_stale();self.path=self.parent/uuid4().hex
        self.path.mkdir(mode=0o700)
        # The lock comes first: another start never takes a folder whose identity is still being written.
        self.lock=None
        try:
            self.lock=file_lock(self.path/'.lock')
            (self.path/'owner.json').write_text(json.dumps({'owner':OWNER,'id':self.path.name}),encoding='utf-8')
        except BaseException:
            # A full disk fails here. Leave nothing behind; a folder left by a kill (only a free lock, or an
            # empty or invalid identity) is recovered at the next start.
            if self.lock:self.lock.close()
            try:remove_marked(self.path)
            except OSError:pass
            raise
        self.condition=Condition();self.active=0;self.closing=False;self.cleaned=False
        atexit.register(self.best_effort_cleanup)

    def recover_stale(self):
        recovered=[]
        for path in self.parent.iterdir():
            if path.is_symlink() or not path.is_dir() or len(path.name)!=32 or any(c not in '0123456789abcdef' for c in path.name):continue
            marker=path/'owner.json';mark=path/'.lock'
            if marker.is_symlink() or mark.is_symlink():continue
            try:
                if not marker.is_file():
                    # A start killed between creating its lock and writing its identity leaves only the lock.
                    if not self.lock_only(path,mark):continue
                    owned=False
                else:
                    owned=self.identity(path,marker)
                    if owned is None:continue
                if owned and not mark.is_file():continue
                # An empty or cut-short identity is a start that failed while writing it: a start writes
                # its identity only while it holds the lock, so a folder whose lock nobody holds is abandoned.
                lock=file_lock(mark) if mark.is_file() else None
                if mark.is_file() and lock is None:continue
                if lock:lock.close()
                remove_marked(path);recovered.append(path.name)
            except OSError:continue
        return recovered

    @staticmethod
    def identity(path,marker):
        """True for this app's identity, False for one a full disk or a kill cut short (empty, or the start
        of the exact text a start writes), and None for anything else: another owner's folder is kept."""
        try:text=marker.read_bytes().decode('utf-8')
        except UnicodeDecodeError:return None
        try:
            if json.loads(text)=={'owner':OWNER,'id':path.name}:return True
        except ValueError:pass
        expected=json.dumps({'owner':OWNER,'id':path.name});written=text.strip()
        return False if expected.startswith(written) else None

    @staticmethod
    def lock_only(path,mark):
        """A folder holding nothing but an old lock file. The age check keeps a start that has just
        created its lock, and is about to take it, from losing its folder to another start."""
        with os.scandir(path) as listing:names=[entry.name for entry in listing]
        return names==['.lock'] and mark.is_file() and time.time()-mark.stat().st_mtime>LOCK_ONLY_GRACE

    def folder(self,*parts):
        path=self.path.joinpath(*parts)
        if path.is_symlink() or not path.resolve().is_relative_to(self.path):raise ValueError('Temporary path escaped its owned directory')
        path.mkdir(parents=True,exist_ok=True)
        return path

    @contextmanager
    def operation(self):
        with self.condition:
            if self.closing:raise InterruptedError('Shutdown is cleaning temporary analysis copies')
            self.active+=1
        try:yield
        finally:
            with self.condition:self.active-=1;self.condition.notify_all()

    def summary(self):
        count=size=0
        for root,dirs,files in os.walk(self.path,followlinks=False):
            dirs[:]=[d for d in dirs if not (Path(root)/d).is_symlink() and not (Path(root)/d).is_junction()]
            for name in files:
                path=Path(root)/name
                if path.is_symlink():continue
                try:size+=path.stat().st_size;count+=1
                except OSError:pass
        return {'files':count,'bytes':size,'directory':str(self.path),'recovered_stale_runs':len(self.recovered)}

    def wait_idle(self,timeout=30):
        with self.condition:
            self.closing=True
            return self.condition.wait_for(lambda:self.active==0,timeout)

    def cleanup(self):
        if self.cleaned:return
        with self.condition:
            if self.active:raise RuntimeError('Analysis is still using temporary copies; wait before cleanup')
            self.closing=True
        if self.lock:self.lock.close();self.lock=None
        for attempt in range(4):
            try:remove_marked(self.path);self.cleaned=True;return
            except FileNotFoundError:self.cleaned=True;return
            except OSError:
                if attempt==3:raise
                time.sleep(.1*(attempt+1))

    def best_effort_cleanup(self):
        if not self.active:
            try:self.cleanup()
            except OSError:pass  # The marked directory is retried at the next start.
