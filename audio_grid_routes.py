"""Routes of the optional check of audio against saved beat grids.

Nothing here reaches the network until a person confirms the download of the model
files after reading their licence. Every route answers only on this computer; the
changing ones also need the action token, like every other change.
"""

from copy import deepcopy

from flask import jsonify, request
from werkzeug.exceptions import Conflict

import audio_grid_check as check
import beat_models
import ffmpeg_decoder
from file_health import local_request
from user_message import UserMessage
from workbench_store import Store
from workspace_safety import WorkspaceConflict

PAGE_SIZE = 50
LOCAL_ONLY = 'Use the local application to check audio against beat grids.'
CONSENT = 'Confirm the licence of the model files before downloading.'
BUSY = 'A beat grid check or model download is already running. Wait for it to finish.'
SELECTION = 'Choose between 1 and 500 different tracks of this workspace.'
CONFIRM_REMOVAL = 'Confirm that the downloaded model files should be removed.'
TITLE = 'Checking audio against beat grids'
DOWNLOAD_TITLE = 'Downloading the beat tracker model'


def register(owner):
    app = owner.app

    def folder():
        return owner.DATA / beat_models.FOLDER

    def store():
        return Store(owner.DATA / 'workbench-sidecar.sqlite3')

    def local():
        if not local_request():
            raise UserMessage(LOCAL_ONLY)

    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise UserMessage(CONSENT if request.path.endswith('/download') else SELECTION)
        return value

    def reserve():
        """Hold the one slot shared by the check, the download and the removal."""
        if not check.RUNNING.acquire(blocking=False):
            raise Conflict(BUSY)

    def release(_status=None):
        check.RUNNING.release()

    def stored_state():
        # The card must always learn something it can act on: an unexpected failure reads as damaged.
        try:
            return beat_models.status(folder())
        except Exception as error:
            app.logger.warning('Could not check the beat tracker model: %s', error)
            damaged = beat_models.ModelUnavailable(beat_models.DAMAGED, file=beat_models.FOLDER)
            return {
                'state': 'damaged',
                'reason': str(damaged),
                'reason_key': damaged.key,
                'reason_params': damaged.params,
            }

    def model_state():
        return {
            **beat_models.description(),
            **stored_state(),
            'ffmpeg': ffmpeg_decoder.locate() is not None,
            'folder': str(folder()),
            'max_tracks': check.MAX_TRACKS,
        }

    @app.get('/api/audio-grid/model')
    def audio_grid_model():
        local()
        response = jsonify(model_state())
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post('/api/audio-grid/model/download')
    def audio_grid_download():
        local()
        value = body()
        # The consent must name the licence and revision the dialog showed.
        if (
            value.get('consent') is not True
            or value.get('licence') != beat_models.LICENCE['id']
            or value.get('revision') != beat_models.REVISION
        ):
            raise UserMessage(CONSENT)
        if not beat_models.download_allowed():
            raise beat_models.DownloadDisabled(beat_models.DISABLED)
        reserve()

        def work(progress):
            reached = [0]

            def report(amount, _text=None):
                # A Stop checkpoint repeats the amount reached, so the bar never moves back.
                reached[0] = max(reached[0], amount)
                progress(reached[0], DOWNLOAD_TITLE)

            return beat_models.install(
                folder(), fetch=beat_models.fetch, progress=report, check=lambda: report(reached[0])
            )

        try:
            job = owner.launch(work, DOWNLOAD_TITLE, on_finished=release, local_only=True, read_only=True)
        except BaseException:
            release()
            raise
        return jsonify(job=job)

    @app.post('/api/audio-grid/model/remove')
    def audio_grid_remove():
        local()
        if body().get('confirm') is not True:
            raise UserMessage(CONFIRM_REMOVAL)
        reserve()
        try:
            beat_models.remove(folder())
        finally:
            release()
        return jsonify(model_state())

    def workspace(identity):
        session = owner.sessions.get(owner.active)
        if session is None:
            raise ValueError('Load a backup and XML first')
        if identity != session['id']:
            raise WorkspaceConflict('Select the current paired workspace before reviewing its grid')
        return session

    @app.get('/api/audio-grid/tracks')
    def audio_grid_tracks():
        local()
        session = workspace(request.args.get('session_id'))
        query = request.args.get('q', '').strip().casefold()
        if len(query) > 200:
            raise ValueError('Use a search of at most 200 characters')
        rows = []
        for identity, track in session['catalog'].tracks.items():
            if not str(track.get('analysis_path') or '').upper().endswith('.DAT'):
                continue
            row = dict(id=identity, title=track.get('title') or '', artist=track.get('artist') or '')
            if not query or any(query in value.casefold() for value in row.values()):
                rows.append(row)
                if len(rows) > PAGE_SIZE:
                    break
        return jsonify(session_id=session['id'], tracks=rows[:PAGE_SIZE], has_more=len(rows) > PAGE_SIZE)

    @app.post('/api/audio-grid/check')
    def audio_grid_run():
        local()
        value = body()
        session = owner.current()
        if value.get('session_id') != session['id']:
            raise WorkspaceConflict('Select the current paired workspace before reviewing its grid')
        identities = value.get('track_ids')
        include_synced = value.get('include_synced', False)
        catalog = session['catalog'].tracks
        if (
            not isinstance(identities, list)
            or not 1 <= len(identities) <= check.MAX_TRACKS
            or len(set(map(str, identities))) != len(identities)
            or not all(isinstance(identity, str) and identity in catalog for identity in identities)
            or not isinstance(include_synced, bool)
        ):
            raise UserMessage(SELECTION)
        # The job works on copies: a later change of workspace cannot alter what it reads.
        tracks = {identity: dict(catalog[identity]) for identity in identities}
        metadata = deepcopy(session['metadata'])
        mappings = store().setting('audio_paths:session:' + session['id'], [])
        sid = session['id']
        reserve()

        def work(progress):
            summary, rows = check.run_workspace_check(
                metadata, tracks, mappings, folder(), include_synced=include_synced, progress=progress
            )
            summary.setdefault('evidence', {})['workspace'] = sid

            def saving(done, total):
                progress(90 + 9 * done // max(total, 1), TITLE)

            return store().save_report('audio grid', ['session:' + sid], summary, rows, saving)

        try:
            job = owner.launch(work, TITLE, on_finished=release, local_only=True, read_only=True)
        except BaseException:
            release()
            raise
        return jsonify(job=job)
