# Vendored from fantuz/rekordbox-beatgrid-reconstruction, network.py at commit
# 6d179fcfdd0f3fd9fe04f78cca8f2c28102d5bdb. MIT License, Copyright (c) 2026 Jens Berlips.
# The notice is in THIRD-PARTY-NOTICES.txt and packaging/vendored-licenses/.
"""Forward pass of madmom's downbeat BLSTM networks (folds 7 and 8).

The network is madmom's `downbeats_blstm_{7,8}.pkl`: three bidirectional
peephole-LSTM layers (25 units per direction) and a dense softmax layer with
3 classes (non-beat, beat, downbeat). `activations()` returns the full softmax;
columns 1:3 are the beat/downbeat activations at 100 fps.

Changes from the source: the weights are passed in as a dictionary of arrays
(Workbench never ships them; see beat_models.py), they are checked against the
expected shapes, each step computes the recurrent product once instead of once
per gate (the same arithmetic, see test_beat_tracker.py), and
``ensemble_activations`` averages several folds as madmom's RNNDownBeatProcessor
does. The layout follows ``ruff format``.
"""

from __future__ import annotations

import numpy as np

FEATURES = 314
UNITS = 25
LAYERS = (21, 22, 23)
DIRECTIONS = ('forward', 'backward')
CELL_FIELDS = (
    'kernel',
    'recurrent_kernel',
    'bias',
    'input_gate_peephole_weights',
    'forget_gate_peephole_weights',
    'output_gate_peephole_weights',
)


def cell_prefix(layer: int, direction: str) -> str:
    return f'bidirectional_{layer}/{direction}_rnn_{layer}/peephole_lstm_cell_{layer}/'


def expected_shapes() -> dict[str, tuple[int, ...]]:
    """The name and shape of every array of one fold."""
    shapes = {}
    for layer, inputs in zip(LAYERS, (FEATURES, 2 * UNITS, 2 * UNITS)):
        for direction in DIRECTIONS:
            base = cell_prefix(layer, direction)
            shapes[base + 'kernel'] = (inputs, 4 * UNITS)
            shapes[base + 'recurrent_kernel'] = (UNITS, 4 * UNITS)
            shapes[base + 'bias'] = (4 * UNITS,)
            for gate in ('input', 'forget', 'output'):
                shapes[f'{base}{gate}_gate_peephole_weights'] = (UNITS,)
    shapes['dense_7/kernel'] = (2 * UNITS, 3)
    shapes['dense_7/bias'] = (3,)
    return shapes


def check_weights(weights: dict[str, np.ndarray]) -> None:
    """Raise ValueError unless ``weights`` holds exactly the finite float32 arrays of one fold."""
    shapes = expected_shapes()
    for name, shape in shapes.items():
        value = weights.get(name)
        if not isinstance(value, np.ndarray) or value.shape != shape or value.dtype != np.float32:
            raise ValueError(f'Beat tracker weights: unexpected or missing array {name}')
        if not np.isfinite(value).all():
            raise ValueError(f'Beat tracker weights: non-finite values in {name}')
    extra = sorted(set(weights) - set(shapes))
    if extra:
        raise ValueError(f'Beat tracker weights: unexpected array {extra[0]}')


def sigmoid(x):
    out = np.empty_like(x, dtype=np.float32)
    positive = x >= 0
    out[positive] = 1.0 / (1.0 + np.exp(-x[positive]))
    ex = np.exp(x[~positive])
    out[~positive] = ex / (1.0 + ex)
    return out


def lstm_forward(x, cell):
    """One direction of a peephole LSTM over x (frames, inputs)."""
    kernel = cell['kernel']
    recurrent = cell['recurrent_kernel']
    bias = cell['bias']
    peep_i = cell['input_gate_peephole_weights']
    peep_f = cell['forget_gate_peephole_weights']
    peep_o = cell['output_gate_peephole_weights']
    hidden = recurrent.shape[0]
    projected = x @ kernel + bias
    h = np.zeros(hidden, dtype=np.float32)
    c = np.zeros(hidden, dtype=np.float32)
    out = np.empty((x.shape[0], hidden), dtype=np.float32)
    for t in range(x.shape[0]):
        # One product for all four gates; the source sliced the matrix per gate.
        p = projected[t] + h @ recurrent
        i = sigmoid(p[:hidden] + peep_i * c)
        f = sigmoid(p[hidden : 2 * hidden] + peep_f * c)
        g = np.tanh(p[2 * hidden : 3 * hidden])
        c = g * i + c * f
        o = sigmoid(p[3 * hidden :] + peep_o * c)
        h = np.tanh(c) * o
        out[t] = h
    return out


def bidirectional(x, layer, index):
    def cell(direction):
        base = cell_prefix(index, direction)
        return {name: layer[base + name] for name in CELL_FIELDS}

    forward = lstm_forward(x, cell('forward'))
    backward = lstm_forward(x[::-1], cell('backward'))[::-1]
    return np.hstack((forward, backward))


def activations(features: np.ndarray, weights: dict[str, np.ndarray]) -> np.ndarray:
    """Return the three softmax columns: non-beat, beat and downbeat."""
    out = features.astype(np.float32)
    for index in LAYERS:
        out = bidirectional(out, weights, index)
    logits = out @ weights['dense_7/kernel'] + weights['dense_7/bias']
    probs = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs /= probs.sum(axis=1, keepdims=True)
    return probs.astype(np.float32)


def ensemble_activations(features: np.ndarray, folds, check=None) -> np.ndarray:
    """The average softmax of several folds. ``check`` runs between folds (a Stop checkpoint)."""
    total = None
    count = 0
    for weights in folds:
        if check:
            check()
        result = activations(features, weights)
        total = result if total is None else total + result
        count += 1
    if not count:
        raise ValueError('No beat tracker weights')
    return (total / count).astype(np.float32)
