"""Linux CI memory gate for a complete synthetic XML session (#188)."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
TRACKS = 150_000


def write_collection(source, count):
    """Same XML-shaped tracks as the 20k calibration, plus a playlist covering the collection."""
    keys = ('1A', '2A', '3A', '4A', '5A', '6A', '7A', '8A', '9A', '10A', '11A', '12A')
    with source.open('w', encoding='utf-8') as out:
        out.write(
            '<?xml version="1.0" encoding="UTF-8"?>\n<DJ_PLAYLISTS Version="1.0.0">\n'
            '<PRODUCT Name="rekordbox" Version="7.2.8" Company="AlphaTheta"/>\n<COLLECTION Entries="%d">\n' % count
        )
        for i in range(count):
            bpm = 118 + i % 20 + 0.5
            out.write(
                '<TRACK TrackID="%d" Name="Synthetic title %d" Artist="Invented artist %d" Album="Album %d" '
                'Genre="House" Kind="MP3 File" Size="%d" TotalTime="%d" Year="%d" AverageBpm="%.2f" '
                'DateAdded="2024-01-%02d" BitRate="320" SampleRate="44100" Comments="note %d" PlayCount="%d" '
                'Rating="%d" Location="file://localhost/Users/example/Music/Folder%%20%d/Track%%20%d.mp3" '
                'Tonality="%s" Label="Label %d" Colour="0xFF007F">\n'
                '<TEMPO Inizio="0.025" Bpm="%.2f" Metro="4/4" Battito="1"/>\n'
                '<TEMPO Inizio="64.025" Bpm="%.2f" Metro="4/4" Battito="1"/>\n'
                '<POSITION_MARK Name="Intro" Type="0" Start="2.000" Num="0" Red="40" Green="226" Blue="20"/>\n'
                '<POSITION_MARK Name="Drop" Type="0" Start="%d.500" Num="1" Red="255" Green="140" Blue="0"/>\n'
                '<POSITION_MARK Name="" Type="0" Start="3.000" Num="-1"/>\n</TRACK>\n'
                % (
                    i + 1,
                    i,
                    i % 3000,
                    i % 5000,
                    8000000 + i,
                    300 + i % 120,
                    1990 + i % 35,
                    bpm,
                    i % 28 + 1,
                    i,
                    i % 40,
                    i % 6 * 51,
                    i % 400,
                    i,
                    keys[i % 12],
                    i % 900,
                    bpm,
                    bpm + 0.05,
                    60 + i % 30,
                )
            )
        out.write('</COLLECTION><PLAYLISTS><NODE Type="0" Name="ROOT" Count="1">')
        out.write(f'<NODE Type="1" Name="Library" KeyType="0" Entries="{count}">')
        for index in range(1, count + 1):
            out.write(f'<TRACK Key="{index}"/>')
        out.write('</NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>')


def high_water():
    """Require VmHWM, including allocations that were freed between view requests."""
    with Path('/proc/self/status').open(encoding='ascii') as status:
        for line in status:
            if line.startswith('VmHWM:'):
                fields = line.split()
                if len(fields) == 3 and fields[2] == 'kB' and int(fields[1]) > 0:
                    return int(fields[1]) * 1024
    raise RuntimeError('Linux VmHWM is required for the XML session memory check')


def reference_page(request, query, count, first=None):
    """Read one complete page, using the service's page size for the next offset."""
    offset = first['page_size'] if first is not None else 0
    listing = request('/api/collection/references', params=dict(query, offset=offset))
    size = listing['page_size']
    rows = listing['rows']
    if (
        type(size) is not int
        or size <= 0
        or (first is not None and size != first['page_size'])
        or listing['offset'] != offset
        or listing['total'] != count
        or len(rows) != min(size, max(0, count - offset))
    ):
        raise AssertionError(f'Incomplete File references page at offset {offset}')
    ids = {row['id'] for row in rows}
    if len(ids) != len(rows) or (first is not None and any(row['id'] in ids for row in first['rows'])):
        raise AssertionError(f'Repeated File references track at offset {offset}')
    return listing


def measure(root, count, peak=high_water):
    """Run in a fresh process, in its own temporary workspace, with no external media."""
    sys.path.insert(0, str(ROOT))
    os.environ['LIBRARY_WORKBENCH_DATA_DIR'] = str(root / 'data')
    os.environ['LIBRARY_WORKBENCH_MEMORY_GIB'] = '2'
    import app
    import resource_policy
    from workbench_store import Store
    from xml_analysis import analyze_xml

    steps = []
    started = time.monotonic()

    def checkpoint(name):
        nonlocal started
        steps.append({'stage': name, 'peak_rss_bytes': peak(), 'seconds': round(time.monotonic() - started, 3)})
        started = time.monotonic()

    client = app.app.test_client()
    headers = {'X-Workbench-Token': app.TOKEN}

    def request(url, *, params=None, body=None):
        response = (
            client.get(url, query_string=params) if body is None else client.post(url, json=body, headers=headers)
        )
        if response.status_code != 200:
            raise AssertionError(f'{url} failed with HTTP {response.status_code}')
        return response.get_json()

    source = root / 'collection.xml'
    capture = uuid4().hex
    write_collection(source, count)
    checkpoint('generated_xml')
    report = analyze_xml(source, app.DATA / 'analyzers' / capture, lambda *_: None)
    counters = report['xml']['counters']
    if counters['tracks'] != count or counters['unresolved_playlist_references'] or counters['playlists'] != 1:
        raise AssertionError('The XML capture is incomplete')
    checkpoint('analysis')
    job = request('/api/lab/snapshots', body={'source': capture, 'label': 'Synthetic XML session'})['job']
    while True:
        task = request('/api/tasks/' + job)
        if task['status'] == 'complete':
            break
        if task['status'] != 'running':
            raise AssertionError(f"Snapshot failed: {task['message']}")
        time.sleep(0.1)
    snapshot = task['result']
    if snapshot['tracks'] != count:
        raise AssertionError('The saved snapshot lost tracks')
    checkpoint('snapshot')
    identity = snapshot['id']
    saved = 'snapshot:' + identity
    Store(app.DATA / 'workbench-sidecar.sqlite3').set_setting('collection_context', saved)
    page = {
        'provider': 'all',
        'mode': 'all',
        'group_by': 'none',
        'key': '',
        'q': '',
        'sort': 'title',
        'direction': 'asc',
    }
    reference_page(request, dict(page, source='capture:' + capture), count)
    checkpoint('capture_references')
    snapshot_query = dict(page, source=saved)
    first = reference_page(request, snapshot_query, count)
    checkpoint('snapshot_references')
    request('/api/journeys')
    checkpoint('header')
    request(
        '/api/insights/options',
        params={'snapshot': identity, 'key_notation': 'alpha', 'hide_unknown': 0, 'hide_metadata_sidecars': 0},
    )
    checkpoint('insights')
    request('/api/collection/duplicate-facets', params={'source': saved, 'hide_metadata_sidecars': 0})
    checkpoint('duplicate_facets')
    reference_page(request, snapshot_query, count, first)
    checkpoint('references_page_2')
    ids = [str(i + 1) for i in range(min(100, count))]
    request('/api/ratings', params={'source': saved, 'track_id': ids[:5]})
    request('/api/intelligence/options', params={'snapshot': identity})
    request('/api/lab/tracks', params={'snapshot': identity, 'offset': 30})
    checkpoint('ratings_intelligence_lab')
    for _ in range(2):
        request('/api/playback/availability', body={'snapshot': identity, 'track_ids': ids})
    checkpoint('availability')
    return {
        'tracks': count,
        'xml_bytes': source.stat().st_size,
        'peak_rss_bytes': peak(),
        'memory_target_bytes': resource_policy.MEMORY_TARGET,
        'budget_bytes': resource_policy.budget(),
        'steps': steps,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        parser.error('This memory gate needs Linux /proc/self/status')
    # The parent removes the workspace only after the worker closes all app-owned files.
    with tempfile.TemporaryDirectory(prefix='workbench-xml-') as directory:
        proc = subprocess.run(
            [sys.executable, '-B', str(Path(__file__).resolve()), '--worker'],
            cwd=directory,
            env={**os.environ, 'WORKBENCH_XML_BENCHMARK_ROOT': directory},
            stdout=subprocess.PIPE,
            text=True,
            timeout=900,
            check=True,
        )
    report = json.loads(proc.stdout.strip().splitlines()[-1])
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report))
    if report['tracks'] != TRACKS or not 0 < report['peak_rss_bytes'] <= report['memory_target_bytes']:
        raise SystemExit('The XML session exceeded its peak memory target or the measurement was incomplete')


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        if not sys.platform.startswith('linux'):
            raise SystemExit('The memory gate requires Linux')
        root = Path(os.environ['WORKBENCH_XML_BENCHMARK_ROOT']).resolve(strict=True)
        if root != Path.cwd() or any(root.iterdir()):
            raise SystemExit('The memory gate requires a fresh working directory')
        print(json.dumps(measure(root, TRACKS)))
    else:
        main()
