"""Downloading, verifying, storing and removing the beat tracker weights, with synthetic pickles only.

No test reaches the network: every download goes to a stand-in fetcher or a server on 127.0.0.1.
"""

from hashlib import sha256
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import pickle
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import types
import unittest
from unittest.mock import patch

import numpy as np

import beat_models
import beat_network
from test_beat_tracker import synthetic_weights

LICENCE_TEXT = b'All files in this repository are distributed under the following license:\n\nSynthetic CC text\n'
TRIPPED = []


class Tripwire:
    """A class no model needs. Unpickling it would record that it ran."""

    def __reduce__(self):
        return (TRIPPED.append, ('ran',))


def fake_madmom():
    """Modules that let pickle write the class names a real madmom model uses."""
    names = ('madmom', 'madmom.ml', 'madmom.ml.nn', 'madmom.ml.nn.layers', 'madmom.ml.nn.activations')
    modules = {name: types.ModuleType(name) for name in names}

    def define(module, name, base=object):
        value = type(name, (base,), {'__module__': module})
        setattr(modules[module], name, value)
        return value

    for name in ('sigmoid', 'tanh', 'softmax'):

        def function(x):
            return x

        function.__module__, function.__name__, function.__qualname__ = 'madmom.ml.nn.activations', name, name
        setattr(modules['madmom.ml.nn.activations'], name, function)
    classes = {
        name: define('madmom.ml.nn.layers', name)
        for name in ('BidirectionalLayer', 'LSTMLayer', 'Gate', 'Cell', 'FeedForwardLayer')
    }
    classes['NeuralNetwork'] = define('madmom.ml.nn', 'NeuralNetwork')
    return modules, classes


def madmom_pickle(weights):
    """A protocol 2 pickle with the object layout of madmom's downbeats_blstm_N.pkl."""
    modules, c = fake_madmom()
    act = modules['madmom.ml.nn.activations']

    def obj(kind, **fields):
        value = c[kind].__new__(c[kind])
        value.__dict__.update(fields)
        return value

    def lstm(layer, direction):
        base = beat_network.cell_prefix(layer, direction)
        kernel, recurrent, bias = (weights[base + name] for name in ('kernel', 'recurrent_kernel', 'bias'))
        part = [slice(i * 25, (i + 1) * 25) for i in range(4)]

        def gate(index, kind='Gate', peephole=None):
            fields = dict(
                weights=kernel[:, part[index]].astype(np.float64),
                bias=bias[part[index]].astype(np.float64),
                recurrent_weights=recurrent[:, part[index]].astype(np.float64),
                activation_fn=act.tanh if kind == 'Cell' else act.sigmoid,
            )
            if peephole:
                fields['peephole_weights'] = weights[base + peephole].astype(np.float64)
            return obj(kind, **fields)

        return obj(
            'LSTMLayer',
            input_gate=gate(0, peephole='input_gate_peephole_weights'),
            forget_gate=gate(1, peephole='forget_gate_peephole_weights'),
            cell=gate(2, 'Cell'),
            output_gate=gate(3, peephole='output_gate_peephole_weights'),
            activation_fn=act.tanh,
        )

    layers = [
        obj('BidirectionalLayer', fwd_layer=lstm(layer, 'forward'), bwd_layer=lstm(layer, 'backward'))
        for layer in beat_network.LAYERS
    ]
    layers.append(
        obj(
            'FeedForwardLayer',
            weights=weights['dense_7/kernel'].astype(np.float64),
            bias=weights['dense_7/bias'].astype(np.float64),
            activation_fn=act.softmax,
        )
    )
    output = io.BytesIO()
    with patch.dict(sys.modules, modules):
        Python2Style(output, protocol=2).dump(obj('NeuralNetwork', layers=layers))
    return output.getvalue()


class Python2Style(pickle.Pickler):
    """Writes array bytes as text, as the Python 2 pickles of madmom do, instead of through _codecs.encode."""

    def reducer_override(self, obj):
        if type(obj) is np.ndarray:
            state = (1, obj.shape, obj.dtype, False, obj.tobytes().decode('latin1'))
            return (beat_models._NUMPY[('numpy._core.multiarray', '_reconstruct')], (np.ndarray, (0,), 'b'), state)
        return NotImplemented


def pins(payloads):
    """Pinned entries for synthetic payloads, in the order of beat_models.FILES."""
    return tuple(
        beat_models.ModelFile(spec.name, spec.path, len(data), sha256(data).hexdigest(), spec.fold)
        for spec, data in zip(beat_models.FILES, payloads)
    )


class Downloads:
    """A stand-in fetcher: serves payloads by URL and records each request."""

    def __init__(self, payloads):
        self.payloads = {beat_models.url(spec): data for spec, data in zip(beat_models.FILES, payloads)}
        self.requests = []

    def __call__(self, address, size):
        self.requests.append(address)
        return self.payloads[address][: size + 1]


class ModelStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.folder = self.data / beat_models.FOLDER
        self.weights = [synthetic_weights(7), synthetic_weights(8)]
        self.payloads = [madmom_pickle(self.weights[0]), madmom_pickle(self.weights[1]), LICENCE_TEXT]
        self.pinned = patch.object(beat_models, 'FILES', pins(self.payloads))
        self.pinned.start()
        self.addCleanup(self.pinned.stop)
        environment = patch.dict('os.environ', {beat_models.ENVIRONMENT: '1'})
        environment.start()
        self.addCleanup(environment.stop)
        TRIPPED.clear()

    def install(self, payloads=None):
        downloads = Downloads(payloads or self.payloads)
        result = beat_models.install(self.folder, fetch=downloads)
        return result, downloads

    def test_nothing_is_downloaded_or_stored_until_install_is_called(self):
        self.assertEqual(beat_models.status(self.folder)['state'], 'missing')
        self.assertFalse(self.folder.exists())
        with self.assertRaises(beat_models.ModelUnavailable):
            beat_models.load(self.folder)

    def test_verified_files_are_converted_and_stored_with_licence_and_manifest(self):
        result, downloads = self.install()
        self.assertEqual(downloads.requests, [beat_models.url(spec) for spec in beat_models.FILES])
        self.assertTrue(all(address.startswith(beat_models.RAW_BASE) for address in downloads.requests))
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(
            sorted(p.name for p in self.folder.iterdir()),
            ['LICENSE.txt', 'NOTICE.txt', 'manifest.json', 'model7.npz', 'model8.npz'],
        )
        self.assertEqual((self.folder / 'LICENSE.txt').read_bytes(), LICENCE_TEXT)
        notice = (self.folder / 'NOTICE.txt').read_text(encoding='utf-8')
        self.assertIn('CC BY-NC-SA 4.0', notice)
        self.assertIn('https://creativecommons.org/licenses/by-nc-sa/4.0/', notice)
        self.assertIn(beat_models.REVISION, notice)
        manifest = json.loads((self.folder / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['revision'], beat_models.REVISION)
        self.assertEqual(manifest['source'], beat_models.SOURCE)
        self.assertEqual([f['sha256'] for f in manifest['downloaded']], [spec.sha256 for spec in beat_models.FILES])
        self.assertEqual([f['url'] for f in manifest['downloaded']], downloads.requests)
        self.assertRegex(manifest['downloaded_at'], r'^\d{4}-\d\d-\d\dT')
        for name, digest in manifest['converted'].items():
            self.assertEqual(sha256((self.folder / name).read_bytes()).hexdigest(), digest)
        # Plain arrays: the stored weights load without pickle support.
        with np.load(self.folder / 'model7.npz', allow_pickle=False) as stored:
            self.assertEqual(set(stored.files), set(beat_network.expected_shapes()))
        folds = beat_models.load(self.folder)
        self.assertEqual(len(folds), 2)
        for fold, expected in zip(folds, self.weights):
            for name, value in expected.items():
                np.testing.assert_allclose(fold[name], value, atol=1e-7, err_msg=name)
        self.assertFalse(list(self.data.glob(beat_models.FOLDER + '.*')))

    def test_a_file_of_the_wrong_size_is_refused_before_unpickling(self):
        with patch.object(beat_models.RestrictedUnpickler, 'load', side_effect=AssertionError('unpickled')) as load:
            for bad in (self.payloads[0][:-1], self.payloads[0] + b'\0'):
                with self.subTest(size=len(bad)), self.assertRaisesRegex(beat_models.ModelError, 'pinned size'):
                    self.install([bad, *self.payloads[1:]])
        load.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_a_file_with_the_wrong_hash_is_refused_before_unpickling(self):
        changed = bytearray(self.payloads[1])
        changed[-3] ^= 1
        with patch.object(beat_models.RestrictedUnpickler, 'load', side_effect=AssertionError('unpickled')) as load:
            with self.assertRaisesRegex(beat_models.ModelError, 'pinned SHA-256'):
                self.install([self.payloads[0], bytes(changed), self.payloads[2]])
        load.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_a_pickle_naming_a_class_outside_the_allowlist_is_refused(self):
        hostile = pickle.dumps({'layers': [Tripwire()]}, protocol=2)
        payloads = [hostile, *self.payloads[1:]]
        with patch.object(beat_models, 'FILES', pins(payloads)):
            with self.assertRaisesRegex(beat_models.ModelError, 'getattr, which a beat tracker model may not contain'):
                self.install(payloads)
        self.assertEqual(TRIPPED, [])
        self.assertFalse(self.folder.exists())
        with self.assertRaisesRegex(pickle.UnpicklingError, 'builtins.eval'):
            beat_models.RestrictedUnpickler.find_class(None, 'builtins', 'eval')

    def test_a_pickle_with_the_wrong_layout_is_refused(self):
        payloads = [pickle.dumps({'layers': []}, protocol=2), *self.payloads[1:]]
        with patch.object(beat_models, 'FILES', pins(payloads)):
            with self.assertRaisesRegex(beat_models.ModelError, 'expected layout'):
                self.install(payloads)
        self.assertFalse(self.folder.exists())

    def test_downloads_turned_off_by_the_environment_send_no_request(self):
        downloads = Downloads(self.payloads)
        with patch.dict('os.environ', {beat_models.ENVIRONMENT: '0'}):
            self.assertFalse(beat_models.download_allowed())
            with self.assertRaises(beat_models.DownloadDisabled):
                beat_models.install(self.folder, fetch=downloads)
        self.assertEqual(downloads.requests, [])
        self.assertFalse(self.folder.exists())

    def test_damaged_or_changed_stored_files_are_detected_and_never_used(self):
        self.install()
        model = self.folder / 'model8.npz'
        original = model.read_bytes()
        model.write_bytes(original[:-10])
        state = beat_models.status(self.folder)
        self.assertEqual(state['state'], 'damaged')
        self.assertIn('model8.npz', state['reason'])
        with self.assertRaises(beat_models.ModelUnavailable):
            beat_models.load(self.folder)
        model.unlink()
        self.assertEqual(beat_models.status(self.folder)['state'], 'damaged')
        (self.folder / 'manifest.json').write_text('{not json', encoding='utf-8')
        self.assertEqual(beat_models.status(self.folder)['state'], 'damaged')
        # Downloading again repairs it.
        self.assertEqual(self.install()[0]['state'], 'ready')
        self.assertEqual(model.read_bytes(), original)

    def test_a_manifest_for_other_pins_is_damaged(self):
        self.install()
        manifest = json.loads((self.folder / 'manifest.json').read_text(encoding='utf-8'))
        manifest['revision'] = '0' * 40
        (self.folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        self.assertEqual(beat_models.status(self.folder)['state'], 'damaged')

    def test_a_failed_download_keeps_the_model_already_stored(self):
        self.install()
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        with self.assertRaises(beat_models.ModelError):
            self.install([self.payloads[0][:-1], *self.payloads[1:]])
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, before)
        self.assertEqual(beat_models.status(self.folder)['state'], 'ready')
        self.assertFalse(list(self.data.glob(beat_models.FOLDER + '.*')))

    def test_remove_deletes_only_the_model_folder(self):
        (self.data / 'keep.txt').write_text('other data', encoding='utf-8')
        self.install()
        beat_models.remove(self.folder)
        self.assertFalse(self.folder.exists())
        self.assertEqual((self.data / 'keep.txt').read_text(encoding='utf-8'), 'other data')
        self.assertEqual(beat_models.status(self.folder)['state'], 'missing')
        beat_models.remove(self.folder)  # Removing again is harmless.

    def test_remove_keeps_a_file_it_did_not_write(self):
        self.install()
        (self.folder / 'mine.txt').write_text('x', encoding='utf-8')
        beat_models.remove(self.folder)
        self.assertEqual([p.name for p in self.folder.iterdir()], ['mine.txt'])
        self.assertEqual(beat_models.status(self.folder)['state'], 'missing')

    def test_the_real_pins_name_the_madmom_models_revision(self):
        self.pinned.stop()
        try:
            self.assertEqual([spec.size for spec in beat_models.FILES], [409619, 409619, 1039])
            self.assertEqual(sum(spec.size for spec in beat_models.FILES[:2]), 819238)
            for spec in beat_models.FILES:
                self.assertTrue(
                    beat_models.url(spec).startswith(
                        'https://raw.githubusercontent.com/CPJKU/madmom_models/7e3dc1b0cad499792767074d03c38b194b9b0a79/'
                    )
                )
        finally:
            self.pinned.start()


class FetchTests(unittest.TestCase):
    """The fetcher itself, against a server on this computer."""

    def serve(self, handler):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        no_proxy = patch.dict('os.environ', {'no_proxy': '127.0.0.1,localhost', 'NO_PROXY': '127.0.0.1,localhost'})
        no_proxy.start()
        self.addCleanup(no_proxy.stop)
        return 'http://127.0.0.1:%d' % server.server_address[1]

    def test_reads_at_most_one_byte_more_than_expected(self):
        body = b'x' * 5000

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        base = self.serve(Handler)
        self.assertEqual(beat_models.fetch(base + '/file', 5000), body)
        self.assertEqual(len(beat_models.fetch(base + '/file', 100)), 101)

    def test_a_redirect_is_not_followed(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', 'http://127.0.0.1:9/elsewhere')
                self.end_headers()

            def log_message(self, *args):
                pass

        with self.assertRaises(beat_models.ModelError):
            beat_models.fetch(self.serve(Handler) + '/file', 10)


if __name__ == '__main__':
    unittest.main()
