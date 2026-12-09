"""Opt-in peak RSS benchmark for two held bare or metadata-rich saved snapshots.

Run: python packaging/benchmark_snapshot_rss.py --tracks 150000
Linux/macOS only. Uses synthetic data; no media or network access. Compare like
platforms and Python builds. This is not a universal application memory ceiling.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from time import perf_counter

from benchmark_library import ROOT, snapshot_library

MAX_TRACKS = 200_000


def fixture(count, rich):
    document = snapshot_library(count)
    totals = dict(tracks=count, cues=0, tempo_markers=0, raw_tag_maps=0)
    if rich:
        document['capabilities']['cue_positions'] = True
        for index, row in enumerate(document['tracks']):
            if index % 4:
                row['cues'] = [
                    {'kind': kind, 'in_ms': 2000 + 15000 * kind + index % 211,
                     'out_ms': -1, 'label': name, 'color': kind, 'auto': False}
                    for kind, name in ((0, 'Intro'), (1, 'Drop'), (2, 'Outro'))
                ]
                row['manual_cues'] = 3
                totals['cues'] += 3
            if index % 5:
                row['tempo_markers'] = [
                    {'Inizio': start, 'Bpm': bpm, 'Metro': '4/4', 'Battito': 1}
                    for start, bpm in ((index % 45 / 100, row['bpm']), (64 + index % 30, row['bpm'] + .05))
                ]
                row['grid_bpms'] = [row['bpm'], row['bpm'] + .05]
                totals['tempo_markers'] += 2
            if index % 3:
                row['raw_tags'] = {key: row[key] for key in ('year', 'bpm', 'rating', 'duration')}
                totals['raw_tag_maps'] += 1
    return document, totals


def prepare(folder, count, rich):
    from stored_json import unpack
    from workbench_store import Store

    document, totals = fixture(count, rich)
    store = Store(folder / 'workbench-sidecar.sqlite3')
    ids = [store.save_snapshot(document, 'Synthetic ' + slot)['id'] for slot in ('A', 'B')]
    storage = []
    with store.connection() as db:
        for identity in ids:
            packed = db.execute('SELECT payload FROM snapshots WHERE id=?', (identity,)).fetchone()[0]
            storage.append({'packed_bytes': len(packed), 'json_utf8_bytes': len(unpack(packed).encode('utf-8'))})
    return {'per_snapshot': totals, 'storage': storage, 'ids': ids}


def peak_rss_bytes():
    import resource

    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == 'darwin' else value * 1024


def measure(folder, count, rich, ids):
    os.environ['LIBRARY_WORKBENCH_DATA_DIR'] = str(folder)
    import app as application
    import collection_sources
    import shared_library

    phases = {'app_loaded': peak_rss_bytes()}
    times = {}
    holders = []
    for index, identity in enumerate(ids, 1):
        started = perf_counter()
        source = 'snapshot:' + identity
        library = collection_sources.shared(application, source)
        stage = 'load_' + str(index)
        times[stage] = round(perf_counter() - started, 5)
        phases[stage] = peak_rss_bytes()
        rows = library['tracks']
        if (len(rows), rows[-1]['id']) != (count, str(count - 1)) or not isinstance(library, shared_library.FrozenDict):
            raise AssertionError('Synthetic snapshot count, order or immutability changed')
        if any((key in rows[1]) != rich for key in ('cues', 'tempo_markers', 'raw_tags')):
            raise AssertionError('Synthetic cue/tempo/tag evidence changed')
        holders.append((source, library))
    with application.app.test_client() as client:
        for source, library in holders:
            started = perf_counter()
            if collection_sources.shared(application, source) is not library:
                raise AssertionError('The shared holder decoded a new copy')
            response = client.get('/api/ratings', query_string={'source': source, 'track_id': '1'})
            if response.status_code != 200 or [r['track_id'] for r in response.get_json()['rows']] != ['1']:
                raise AssertionError('Shared ratings lookup did not return the requested track')
            times.setdefault('warm_ratings', []).append(round(perf_counter() - started, 5))
    phases['warm_requests'] = peak_rss_bytes()
    return {'peak_rss_bytes_after_phase': phases, 'seconds': times}


def child(mode, folder, count, profile, ids=()):
    args = [sys.executable, str(Path(__file__).resolve()), '--tracks', str(count),
            '--worker', mode, str(folder), profile, *ids]
    done = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=180)
    if done.returncode:
        raise RuntimeError(f'{profile} {mode} failed: {done.stderr[-2000:]}')
    return json.loads(done.stdout.strip().splitlines()[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--tracks', type=int, default=100_000, help=f'rows per snapshot (2–{MAX_TRACKS})')
    parser.add_argument('--worker', nargs='+', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 2 <= args.tracks <= MAX_TRACKS:
        parser.error(f'--tracks must be between 2 and {MAX_TRACKS}')
    if not (sys.platform.startswith('linux') or sys.platform == 'darwin'):
        parser.error('normalized process peak RSS is measured on Linux and macOS only')
    if args.worker:
        mode, folder, profile, *ids = args.worker
        result = (prepare(Path(folder), args.tracks, profile == 'rich') if mode == 'prepare'
                  else measure(Path(folder), args.tracks, profile == 'rich', ids))
        print(json.dumps(result))
        return
    report = {'system': platform.system(), 'machine': platform.machine(), 'python': platform.python_version(),
              'rss_scope': 'fresh process with app startup, two held saved snapshots and two warm ratings requests; excludes fixture generation',
              'profiles': {}}
    for profile in ('bare', 'rich'):
        with tempfile.TemporaryDirectory(prefix='workbench-snapshot-rss-') as folder:
            accounting = child('prepare', folder, args.tracks, profile)
            ids = accounting.pop('ids')
            report['profiles'][profile] = {**accounting, **child('measure', folder, args.tracks, profile, ids)}
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
