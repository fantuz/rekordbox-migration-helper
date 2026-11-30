"""Stage reviewed catalog IDs and save them to a verified local audio copy."""
from hashlib import sha256
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4

from flask import jsonify
from werkzeug.exceptions import Conflict

from audio_paths import mappings_for
from media import cloud_placeholder
from onetagger_catalog_ids import PROVIDER, catalog_ids_for_tracks, save_catalog_ids
from onetagger_catalog_tags import read_catalog_ids, write_catalog_copy
from onetagger_writeback import replace_audio
from platform_paths import linked_directory
from track_playback import _located_candidates
from workbench_store import encoded


def chosen_track(saved, values):
    snapshot_id = values.get('snapshot')
    identity = values.get('track_id')
    if not isinstance(snapshot_id, str) or not isinstance(identity, str):
        raise ValueError('Choose a track in a saved snapshot')
    snapshot = saved.snapshot(snapshot_id)
    track = next((row for row in snapshot['tracks'] if row['id'] == identity), None)
    if track is None:
        raise ValueError('Choose a track in this snapshot')
    return snapshot, track


def local_mp3(track, mappings):
    # Playback may resolve a link. A write must use an ordinary audio path.
    for path, _ in _located_candidates(track, mappings):
        if path is None or path.suffix.lower() != '.mp3' or str(path).replace('\\', '/').startswith('//'):
            continue
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or not info.st_size or cloud_placeholder(info)
                    or linked_directory(path.parent)):
                continue
            return path
        except OSError:
            continue
    raise ValueError('Connect the original local MP3 before saving Beatport IDs to it')


def review(saved, values):
    from onetagger_bridge import stamp

    snapshot, track = chosen_track(saved, values)
    confirmed = catalog_ids_for_tracks(saved, snapshot['scope_key'], [track['id']])
    current = confirmed.get(track['id'], {}).get(PROVIDER)
    revision = values.get('expected_revision')
    if current is None or type(revision) is not int or revision != current['revision']:
        raise Conflict('Stage the catalog IDs again before reviewing this file')
    path = local_mp3(track, mappings_for(saved, snapshot))
    try:
        source_stamp = stamp(path)
        before = read_catalog_ids(path, source_stamp)
    except OSError as error:
        raise Conflict('The selected MP3 is no longer available. Review it again.') from error
    after = {'track_id': current['track_id'], 'release_id': current['release_id']}
    if before['release_id'] and not after['release_id']:
        if before['track_id'] != after['track_id']:
            raise ValueError('Stage the matching release ID before replacing a track ID with an existing release')
        after['release_id'] = before['release_id']
    evidence = (snapshot['id'], snapshot['scope_key'], track['id'], str(path), source_stamp, revision, before, after)
    review_revision = sha256(encoded(evidence).encode('utf-8')).hexdigest()
    return path, source_stamp, {'review_revision': review_revision, 'filename': path.name,
                               'path': str(path), 'before': before, 'after': after, 'changed': before != after}


def register_catalog_ids(owner, store, body, cli_gate):
    @owner.app.post('/api/onetagger/catalog-ids/stage')
    def onetagger_stage_catalog_ids():
        values = body()
        saved = store()
        with owner.lock:
            snapshot, track = chosen_track(saved, values)
            assignments = save_catalog_ids(saved, snapshot, track['id'], values.get('provider'),
                                           values.get('catalog_track_id'), values.get('catalog_release_id'),
                                           values.get('expected_revision'))
        return jsonify(catalog_ids=assignments)

    @owner.app.post('/api/onetagger/catalog-ids/preview')
    def onetagger_preview_catalog_ids():
        values = body()
        _, _, payload = review(store(), values)
        return jsonify(**payload)

    @owner.app.post('/api/onetagger/catalog-ids/write')
    def onetagger_write_catalog_ids():
        values = body()
        if values.get('confirmed') is not True:
            raise ValueError('Approve the reviewed Beatport ID changes before replacing the local MP3')
        if not cli_gate.acquire(blocking=False):
            raise Conflict('A OneTagger enrichment or file write is already running')
        owns_gate = True

        def finish(_):
            nonlocal owns_gate
            if owns_gate:
                owns_gate = False
                cli_gate.release()

        try:
            saved = store()
            path, source_stamp, payload = review(saved, values)
            if values.get('review_revision') != payload['review_revision'] or not payload['changed']:
                raise Conflict('The MP3 review changed. Review the catalog IDs before saving again.')

            def work(progress):
                progress(0, 'Preparing a copy with the reviewed Beatport IDs')
                temporary = owner.TEMPORARY.folder('onetagger-catalog')
                with TemporaryDirectory(prefix='copy-', dir=temporary) as directory:
                    tagged = Path(directory) / 'tagged.mp3'
                    copy_stamp = write_catalog_copy(path, source_stamp, tagged, payload['after'],
                                                    lambda: progress(20, 'Copying the reviewed MP3'))
                    backups = owner.DATA.resolve() / 'exports' / 'onetagger-backups'
                    if linked_directory(backups):
                        raise ValueError('Choose a Workbench data folder with an ordinary exports directory')
                    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
                    if source_stamp[2] > shutil.disk_usage(backups).free:
                        raise ValueError('Free space in the Workbench data folder for the MP3 backup')
                    operation = backups / uuid4().hex
                    operation.mkdir(mode=0o700)
                    original_name = 'audio-1.mp3'
                    with (operation / 'original-paths.json').open('x', encoding='utf-8') as output:
                        output.write(encoded([{'backup': original_name, 'original_path': str(path),
                                               'track_id': values['track_id']}]))

                    def publish(commit):
                        with owner.lock:
                            live_path, live_stamp, live = review(saved, values)
                            if (live_path != path or live_stamp != source_stamp or
                                    live['review_revision'] != payload['review_revision']):
                                raise Conflict('The MP3 review changed. Review the catalog IDs again.')
                            return commit()

                    replace_audio(path, tagged, source_stamp, copy_stamp, operation / original_name,
                                  checkpoint=lambda: progress(80, 'Backing up and saving the reviewed MP3'),
                                  publish=publish)
                return {'written': 1, 'filename': path.name, 'backup_directory': str(operation),
                        'catalog_ids': {PROVIDER: payload['after']}}

            job = owner.launch(work, 'Saving reviewed Beatport IDs to a local MP3',
                               on_finished=finish, local_only=True)
        except BaseException:
            finish('error')
            raise
        return jsonify(job=job)
