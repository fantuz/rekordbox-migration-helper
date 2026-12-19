"""Download, verify, store and remove the beat tracker weights, only when a person asks.

Library Workbench is MIT and never bundles these weights. They are madmom's public
downbeat BLSTM models, folds 7 and 8, from CPJKU/madmom_models at a pinned revision,
licensed CC BY-NC-SA 4.0 (non-commercial, share-alike). The interface shows that
licence and asks for consent before ``install`` runs.

Each downloaded file must have its pinned size and SHA-256 before it is unpickled.
The unpickler then allows only the madmom and NumPy names these models use. The
networks are converted to plain NumPy arrays (npz, loaded without pickle support)
in the data folder, beside the licence file of that revision, a notice and a
manifest with the source address, revision, hashes and date. Stored files are
checked against the manifest before each use; damaged or changed files are never
used. ``LIBRARY_WORKBENCH_BEAT_MODEL_DOWNLOAD=0`` turns downloading off.

The pins and the restricted unpickler follow fetch_models.py of
fantuz/rekordbox-beatgrid-reconstruction at commit
6d179fcfdd0f3fd9fe04f78cca8f2c28102d5bdb (MIT License, Copyright (c) 2026 Jens
Berlips); see THIRD-PARTY-NOTICES.txt. That script allowed any class name as a
stub; this module allows only the twelve names the pinned files contain.
"""

from __future__ import annotations

from collections import namedtuple
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import pickle
import secrets
import shutil
import time
import urllib.error
import urllib.request
import zipfile

import numpy as np

import beat_network
from user_message import UserMessage

REVISION = '7e3dc1b0cad499792767074d03c38b194b9b0a79'
SOURCE = 'https://github.com/CPJKU/madmom_models'
RAW_BASE = f'https://raw.githubusercontent.com/CPJKU/madmom_models/{REVISION}/'
LICENCE = {
    'id': 'CC-BY-NC-SA-4.0',
    'name': 'Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International',
    'short': 'CC BY-NC-SA 4.0',
    'url': 'https://creativecommons.org/licenses/by-nc-sa/4.0/',
}
ENVIRONMENT = 'LIBRARY_WORKBENCH_BEAT_MODEL_DOWNLOAD'
FOLDER = 'beat-tracker-model'
TIMEOUT = 30
# The longest one file may take in all, however slowly a server sends it; Stop is checked between reads.
FILE_DEADLINE = 120
CHUNK = 64 * 1024
# No stored file of ours is anywhere near this; a larger one is not read.
MAX_STORED_BYTES = 4 * 1024 * 1024

ModelFile = namedtuple('ModelFile', 'name path size sha256 fold')
FILES = (
    ModelFile(
        'downbeats_blstm_7.pkl',
        'downbeats/2016/downbeats_blstm_7.pkl',
        409619,
        '371a319a66d32bee6ab8d4a15f6ae9e4ee22ff97b4276736bab93d9a994c06c1',
        7,
    ),
    ModelFile(
        'downbeats_blstm_8.pkl',
        'downbeats/2016/downbeats_blstm_8.pkl',
        409619,
        'a0d20e1922872a3e5b74df451d8b5701de6ca88d9f5739f313fb2991d7a84c77',
        8,
    ),
    ModelFile('LICENSE', 'LICENSE', 1039, '4ab453b7c3b87cfb097e6a1535b0660f2b5adf775be15651b70e3aa1cf7b1757', None),
)
OWNED = ('model7.npz', 'model8.npz', 'LICENSE.txt', 'NOTICE.txt', 'manifest.json')
USER_AGENT = 'LibraryWorkbench'


# Messages are catalogue keys (static/locales.json), so the page shows them in the chosen language.
DISABLED = 'Downloading the beat tracker model is turned off on this computer.'
UNREACHABLE = 'The model files could not be downloaded ({reason}). Nothing was stored.'
WRONG_SIZE = '{file} does not have the pinned size. Nothing was stored.'
WRONG_HASH = '{file} does not have the pinned SHA-256. Nothing was stored.'
REFUSED_NAME = '{file} names {name}, which a beat tracker model may not contain. Nothing was stored.'
WRONG_LAYOUT = '{file} is not a beat tracker model in the expected layout. Nothing was stored.'
DAMAGED = 'The stored model files are damaged or were changed ({file}). Download them again.'
NOT_DOWNLOADED = 'The beat tracker model has not been downloaded.'
LINKED = 'The model folder is a link to another place. Workbench does not use or write through it; remove the link, then download again.'


class ModelError(UserMessage):
    """A download or a stored file that cannot be used. The message says why."""


class DownloadDisabled(ModelError):
    pass


class ModelUnavailable(ModelError):
    pass


def url(spec):
    return RAW_BASE + spec.path


def model_files():
    return [spec for spec in FILES if spec.fold is not None]


def download_allowed():
    return os.environ.get(ENVIRONMENT, '1') != '0'


def description():
    """What the consent dialog shows: the files, where they come from and their licence."""
    return {
        'files': [
            {
                'name': spec.name,
                'url': url(spec),
                'bytes': spec.size,
                'sha256': spec.sha256,
                'model': spec.fold is not None,
            }
            for spec in FILES
        ],
        'model_bytes': sum(spec.size for spec in model_files()),
        'source': SOURCE,
        'revision': REVISION,
        'licence': LICENCE,
        'download_allowed': download_allowed(),
    }


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ModelError(UNREACHABLE, reason='redirect')


def fetch(address, size, timeout=TIMEOUT, check=None):
    """Up to ``size + 1`` bytes from ``address``, within FILE_DEADLINE; ``check`` runs between reads (Stop).

    Proxies come from urllib: the usual environment variables, else the system settings (Windows registry,
    macOS network settings).
    """
    deadline = time.monotonic() + FILE_DEADLINE
    opener = urllib.request.build_opener(_RefuseRedirect)
    request = urllib.request.Request(address, headers={'User-Agent': USER_AGENT, 'Accept-Encoding': 'identity'})
    try:
        with opener.open(request, timeout=min(timeout, FILE_DEADLINE)) as response:
            data = bytearray()
            while len(data) <= size:
                if check:
                    check()
                if time.monotonic() > deadline:
                    raise ModelError(UNREACHABLE, reason='timed out')
                chunk = response.read1(min(CHUNK, size + 1 - len(data)))
                if not chunk:
                    break
                data += chunk
            return bytes(data)
    except InterruptedError:
        raise  # Stop, not a network failure.
    except urllib.error.HTTPError as error:
        raise ModelError(UNREACHABLE, reason=f'HTTP {error.code}') from None
    except (urllib.error.URLError, OSError) as error:
        reason = getattr(error, 'reason', error)
        raise ModelError(UNREACHABLE, reason=str(reason)[:200]) from None


def verify(spec, data):
    """Refuse a download unless it has the pinned size and SHA-256. Runs before anything parses it."""
    if len(data) != spec.size:
        raise ModelError(WRONG_SIZE, file=spec.name)
    if sha256(data).hexdigest() != spec.sha256:
        raise ModelError(WRONG_HASH, file=spec.name)


class _Stub:
    """Holds the attributes of one madmom object; it has no behaviour of its own."""

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        elif isinstance(state, tuple) and len(state) == 2 and isinstance(state[1], dict):
            self.__dict__.update(state[1])
        else:
            self.__dict__['_state'] = state


_MADMOM = {
    ('madmom.ml.nn', 'NeuralNetwork'),
    ('madmom.ml.nn.layers', 'BidirectionalLayer'),
    ('madmom.ml.nn.layers', 'LSTMLayer'),
    ('madmom.ml.nn.layers', 'Gate'),
    ('madmom.ml.nn.layers', 'Cell'),
    ('madmom.ml.nn.layers', 'FeedForwardLayer'),
    ('madmom.ml.nn.activations', 'sigmoid'),
    ('madmom.ml.nn.activations', 'tanh'),
    ('madmom.ml.nn.activations', 'softmax'),
}
_STUBS = {key: type(key[1], (_Stub,), {'__module__': __name__}) for key in sorted(_MADMOM)}


def _numpy_names():
    try:
        from numpy._core.multiarray import _reconstruct
    except ImportError:  # NumPy 1.x
        from numpy.core.multiarray import _reconstruct
    return {
        # The pinned files were written by NumPy 1; NumPy 2 writes the second name.
        ('numpy.core.multiarray', '_reconstruct'): _reconstruct,
        ('numpy._core.multiarray', '_reconstruct'): _reconstruct,
        ('numpy', 'ndarray'): np.ndarray,
        ('numpy', 'dtype'): np.dtype,
    }


_NUMPY = _numpy_names()


def allowed_names():
    """Every (module, name) the unpickler accepts: twelve names, one of them under both NumPy spellings."""
    return set(_STUBS) | set(_NUMPY)


class RefusedName(pickle.UnpicklingError):
    def __init__(self, name):
        self.name = name
        super().__init__(f'{name} is not allowed in a beat tracker model')


class RestrictedUnpickler(pickle.Unpickler):
    """Allows only the names madmom's downbeat models use; any other name stops the load."""

    def find_class(self, module, name):
        key = (module, name)
        if key in _NUMPY:
            return _NUMPY[key]
        if key in _STUBS:
            return _STUBS[key]
        raise RefusedName(f'{module}.{name}')


def unpickle(spec, data):
    try:
        return RestrictedUnpickler(io.BytesIO(data), encoding='latin1').load()
    except RefusedName as error:
        raise ModelError(REFUSED_NAME, file=spec.name, name=error.name) from None
    except (pickle.UnpicklingError, AttributeError, EOFError, IndexError, KeyError, TypeError, ValueError, MemoryError):
        raise ModelError(WRONG_LAYOUT, file=spec.name) from None


def convert(spec, net):
    """The arrays of one network under the names beat_network uses (fetch_models.convert)."""
    out = {}
    try:
        layers = list(net.layers)
        bidis = [layer for layer in layers if type(layer).__name__ == 'BidirectionalLayer']
        feeds = [layer for layer in layers if type(layer).__name__ == 'FeedForwardLayer']
        if len(bidis) != 3 or len(feeds) != 1 or len(layers) != 4:
            raise ModelError(WRONG_LAYOUT, file=spec.name)
        for layer_index, layer in zip(beat_network.LAYERS, bidis):
            for direction in beat_network.DIRECTIONS:
                lstm = getattr(layer, 'fwd_layer' if direction == 'forward' else 'bwd_layer')
                gates = [lstm.input_gate, lstm.forget_gate, lstm.cell, lstm.output_gate]
                base = beat_network.cell_prefix(layer_index, direction)
                out[base + 'kernel'] = np.concatenate([np.asarray(g.weights) for g in gates], axis=1).astype(np.float32)
                out[base + 'recurrent_kernel'] = np.concatenate(
                    [np.asarray(g.recurrent_weights) for g in gates], axis=1
                ).astype(np.float32)
                out[base + 'bias'] = np.concatenate([np.asarray(g.bias) for g in gates]).astype(np.float32)
                for name, gate in (
                    ('input', lstm.input_gate),
                    ('forget', lstm.forget_gate),
                    ('output', lstm.output_gate),
                ):
                    out[f'{base}{name}_gate_peephole_weights'] = np.asarray(gate.peephole_weights, dtype=np.float32)
        out['dense_7/kernel'] = np.asarray(feeds[0].weights, dtype=np.float32)
        out['dense_7/bias'] = np.asarray(feeds[0].bias, dtype=np.float32)
        beat_network.check_weights(out)
    except ModelError:
        raise
    except (AttributeError, TypeError, ValueError):
        raise ModelError(WRONG_LAYOUT, file=spec.name) from None
    return out


def notice():
    return f"""Beat tracker model data, downloaded by Library Workbench at your request.

These files are not part of Library Workbench and are not covered by its MIT
licence. They are licensed under the {LICENCE['name']} licence ({LICENCE['short']}):
{LICENCE['url']}
Use them for non-commercial purposes only. If you share an adaptation, share it
under the same licence. LICENSE.txt is the licence file of the source revision.

Source: madmom's downbeat BLSTM models, folds 7 and 8, files
downbeats/2016/downbeats_blstm_7.pkl and downbeats/2016/downbeats_blstm_8.pkl
of {SOURCE} at revision {REVISION}.
Attribution: Department of Computational Perception, Johannes Kepler University
Linz, and Austrian Research Institute for Artificial Intelligence (OFAI).

Changes: Library Workbench converted the arrays of each network to 32-bit
floating point NumPy files (model7.npz and model8.npz) for its own beat tracker.
manifest.json records the addresses, sizes and SHA-256 of the downloaded files.

To remove these files, use Remove model in Library lab, or delete this folder.
"""


def npz_bytes(arrays):
    """An npz archive of ``arrays`` with fixed member times, so the same arrays always give the same bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(arrays):
            info = zipfile.ZipInfo(name + '.npy', date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            with archive.open(info, 'w', force_zip64=True) as member:
                np.lib.format.write_array(member, np.asarray(arrays[name]), allow_pickle=False)
    return buffer.getvalue()


def linked(folder):
    """True for a symbolic link or a Windows junction: Workbench neither reads nor writes through either."""
    folder = Path(folder)
    return folder.is_symlink() or folder.is_junction()


def _write(path, data):
    with open(path, 'xb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def _remove_partials(folder):
    for partial in folder.parent.glob(FOLDER + '.partial-*'):
        if partial.is_dir() and not linked(partial):
            shutil.rmtree(partial, ignore_errors=True)


def install(folder, fetch=fetch, progress=None, check=None):
    """Download, verify, convert and store the weights in ``folder``. Call only after consent."""
    folder = Path(folder)
    if linked(folder):
        raise ModelError(LINKED)
    if not download_allowed():
        raise DownloadDisabled(DISABLED)
    payloads = {}
    for index, spec in enumerate(FILES):
        if check:
            check()
        if progress:
            progress(10 + 70 * index // len(FILES), 'Downloading the beat tracker model')
        data = fetch(url(spec), spec.size, check=check)
        verify(spec, data)
        payloads[spec] = data
    converted = {f'model{spec.fold}.npz': convert(spec, unpickle(spec, payloads[spec])) for spec in model_files()}
    if check:
        check()
    if progress:
        progress(85, 'Downloading the beat tracker model')
    folder.parent.mkdir(parents=True, exist_ok=True)
    _remove_partials(folder)
    partial = folder.parent / f'{FOLDER}.partial-{secrets.token_hex(6)}'
    partial.mkdir(mode=0o700)
    try:
        digests = {}
        for name, weights in converted.items():
            data = npz_bytes(weights)
            digests[name] = sha256(data).hexdigest()
            _write(partial / name, data)
        licence = next(spec for spec in FILES if spec.fold is None)
        _write(partial / 'LICENSE.txt', payloads[licence])
        _write(partial / 'NOTICE.txt', notice().encode('utf-8'))
        manifest = {
            'schema': 1,
            'source': SOURCE,
            'revision': REVISION,
            'licence': LICENCE,
            'downloaded_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'downloaded': [{'name': s.name, 'url': url(s), 'bytes': s.size, 'sha256': s.sha256} for s in FILES],
            'converted': digests,
            'licence_file': {'name': 'LICENSE.txt', 'sha256': licence.sha256},
        }
        _write(partial / 'manifest.json', (json.dumps(manifest, indent=2) + '\n').encode('utf-8'))
        if linked(folder):
            raise ModelError(LINKED)
        if not folder.exists():
            # A first download appears whole, in one rename.
            try:
                os.replace(partial, folder)
            except OSError:
                folder.mkdir(mode=0o700, exist_ok=True)
        if partial.exists():
            # The stored files are the same bytes for the same pinned downloads, so unchanged ones stay and a
            # status read meanwhile finds them matching. The manifest is replaced last, in one step, never removed.
            for name in OWNED:
                target = folder / name
                if (
                    target.is_file()
                    and not target.is_symlink()
                    and target.read_bytes() == (partial / name).read_bytes()
                ):
                    continue
                os.replace(partial / name, target)
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    if progress:
        progress(99, 'Downloading the beat tracker model')
    return status(folder)


def _manifest(folder):
    path = folder / 'manifest.json'
    if path.is_symlink() or not path.is_file():
        raise ModelUnavailable(DAMAGED, file='manifest.json')
    try:
        manifest = json.loads(path.read_bytes()[:MAX_STORED_BYTES])
    except (OSError, ValueError):
        raise ModelUnavailable(DAMAGED, file='manifest.json') from None
    if not isinstance(manifest, dict):
        raise ModelUnavailable(DAMAGED, file='manifest.json')
    expected = [{'name': s.name, 'url': url(s), 'bytes': s.size, 'sha256': s.sha256} for s in FILES]
    converted = manifest.get('converted') if isinstance(manifest, dict) else None
    if (
        manifest.get('revision') != REVISION
        or manifest.get('downloaded') != expected
        or not isinstance(converted, dict)
        or sorted(converted) != ['model7.npz', 'model8.npz']
    ):
        raise ModelUnavailable(DAMAGED, file='manifest.json')
    return manifest


def _stored(folder, name, digest):
    path = folder / name
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_STORED_BYTES:
            raise ModelUnavailable(DAMAGED, file=name)
        data = path.read_bytes()
    except OSError:
        raise ModelUnavailable(DAMAGED, file=name) from None
    if sha256(data).hexdigest() != digest:
        raise ModelUnavailable(DAMAGED, file=name)
    return data


def _weights(name, data):
    try:
        with np.load(io.BytesIO(data), allow_pickle=False) as stored:
            weights = {key: stored[key] for key in stored.files}
        beat_network.check_weights(weights)
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as error:
        raise ModelUnavailable(DAMAGED, file=name) from error
    return weights


def _verified(folder):
    if linked(folder):
        raise ModelUnavailable(LINKED)
    if folder.exists() and not folder.is_dir():
        raise ModelUnavailable(DAMAGED, file=FOLDER)
    manifest = _manifest(folder)
    _stored(folder, 'LICENSE.txt', manifest.get('licence_file', {}).get('sha256'))
    folds = [
        _weights(name, _stored(folder, name, manifest['converted'][name])) for name in ('model7.npz', 'model8.npz')
    ]
    return manifest, folds


def status(folder):
    """``missing``, ``ready`` or ``damaged`` (with a reason). Reads and hashes the stored files; no network."""
    folder = Path(folder)
    present = folder.is_dir() and not linked(folder) and any((folder / name).exists() for name in OWNED)
    if not present and not linked(folder):
        return {'state': 'missing'}
    try:
        manifest, _ = _verified(folder)
    except ModelUnavailable as error:
        return {'state': 'damaged', 'reason': str(error), 'reason_key': error.key, 'reason_params': error.params}
    return {'state': 'ready', 'downloaded_at': manifest.get('downloaded_at'), 'revision': manifest['revision']}


def load(folder):
    """The verified weights of folds 7 and 8. Raises ModelUnavailable for missing or damaged files."""
    folder = Path(folder)
    if status(folder)['state'] == 'missing':
        raise ModelUnavailable(NOT_DOWNLOADED)
    return _verified(folder)[1]


def remove(folder):
    """Delete the files ``install`` wrote, then the folder if nothing else is in it."""
    folder = Path(folder)
    _remove_partials(folder)
    # A link is removed itself; nothing behind it is touched.
    if folder.is_symlink():
        folder.unlink()
        return
    if folder.is_junction():
        os.rmdir(folder)
        return
    if not folder.is_dir():
        return
    for name in OWNED:
        path = folder / name
        if path.is_symlink() or path.is_file():
            path.unlink()
    try:
        folder.rmdir()
    except OSError:
        pass  # A file Workbench did not write stays.
