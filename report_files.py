"""Publish complete app-owned files without exposing a partial write."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile


@contextmanager
def atomic_file(path,mode='w',prefix='.report-'):
    """Yield a stream to a temporary file beside ``path``; publish it under ``path`` only when complete.

    The temporary file is in the same folder, so the final rename never crosses a disk. Its data
    reaches the disk before the rename. Any failure, including a full disk, leaves ``path`` as it
    was and removes the temporary file.
    """
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        options={'encoding':'utf-8'} if 'b' not in mode else {}
        with tempfile.NamedTemporaryFile(mode=mode,dir=path.parent,prefix=prefix,suffix='.tmp',delete=False,**options) as stream:
            temporary=Path(stream.name)
            yield stream
            stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if temporary is not None:
            try:temporary.unlink(missing_ok=True)
            except OSError:pass  # Never hide the original error; a stray file is ignored by its prefix.


def atomic_write(path,text):
    """Write ``text`` (str or bytes) to ``path`` as one complete replacement."""
    with atomic_file(path,'wb' if isinstance(text,bytes) else 'w') as stream:stream.write(text)


def save_json(path,value):
    with atomic_file(path) as stream:json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
