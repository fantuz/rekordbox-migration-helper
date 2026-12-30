(() => {
  const details = $('#usb-integrity');
  const status = $('#usb-integrity-setup');
  const form = $('#usb-integrity-form');
  const submit = $('#usb-integrity-submit');
  const download = $('#usb-integrity-download');
  const result = $('#usb-integrity-result');
  let configured = false, running = false, report = null;

  $$('[data-open-usb-integrity]').forEach(button => button.addEventListener('click', () => {
    showView('exports', {chosen: true, keepPosition: true});
    details.open = true;
    const root = $('#usb-integrity-root');
    root.focus({preventScroll: true});
    $('#usb-set-preparation').scrollIntoView({block: 'start', behavior: 'instant'});
  }));
  const formats = {
    classic: 'Classic Device Library',
    one_library: 'OneLibrary only',
    both: 'Classic Device Library and OneLibrary',
    none: 'No supported catalog detected',
  };
  const severities = {error: 'Error', warning: 'Warning', info: 'Information'};

  function append(host, tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    host.append(el);
    return el;
  }

  details.addEventListener('toggle', wrap(async () => {
    if (!details.open || running) return;
    submit.disabled = true;
    configured = false;
    status.textContent = I18n.t('Checking prolink configuration…');
    try {
      const data = await api('/api/prolink-integrity');
      configured = data.configured === true;
      status.textContent = configured
        ? I18n.t('Choose the root of a stable local export, not a database file.')
        : I18n.t('Optional setup: configure LIBRARY_WORKBENCH_PROLINK and LIBRARY_WORKBENCH_PROLINK_SHA256, then restart.');
    } catch (error) {
      status.textContent = I18n.t('Prolink is available only from the local Workbench.');
      throw error;
    } finally {
      submit.disabled = !configured || running;
    }
  }));

  const catalogStatuses = {
    absent: 'Required catalog not detected',
    present_unchecked: 'Catalog name detected; contents not inspected',
    inspection_failed: 'Catalog detected; inspection did not succeed',
    inspected: 'Catalog inspected locally',
  };
  const audioStatuses = {
    not_checked: 'Classic audio references were not checked.',
    no_tracks: 'The inspected classic catalog lists no tracks.',
    problems_found: 'The local check found classic audio file problems.',
    inconclusive: 'Classic audio file results are incomplete.',
    no_problems_reported: 'No classic audio file problems were reported; audio was not decoded.',
  };
  const cueStatuses = {
    not_checked: 'Cue sidecars were not checked.',
    no_sidecars_found: 'No standard cue sidecars were found in PIONEER/USBANLZ.',
    no_entries_found: 'No recognized cue entries were found in the sidecars checked.',
    entries_found: 'Cue entries were verified in USB analysis sidecars.',
    unknown: 'Cue availability could not be confirmed.',
  };

  function renderCompatibility(data) {
    const compatibility = data.deck_compatibility;
    append(result, 'h5', I18n.t('Deck format compatibility'));
    const models = append(result, 'dl', '');
    for (const [key, label] of [['classic', 'Classic Device Library'], ['one_library', 'OneLibrary']]) {
      const row = compatibility[key];
      append(models, 'dt', I18n.t(label));
      const state = key === 'one_library' && row.status === 'inspection_failed'
        ? I18n.t('OneLibrary inspection failed')
        : I18n.t(catalogStatuses[row.status]);
      append(models, 'dd', state + ': ' + row.models.join(', '));
    }
    append(result, 'p', I18n.t('Only listed models are covered. Format matching does not verify playback, firmware or USB filesystem compatibility.'));

    const {classic_audio: audio, cue_sidecars: cues} = data.file_evidence;
    append(result, 'h5', I18n.t('Audio files and cue evidence'));
    append(result, 'p', I18n.t(audioStatuses[audio.status]));
    if (audio.reported_tracks_with_problems) {
      const counts = append(result, 'dl', '');
      append(counts, 'dt', I18n.t('Reported tracks with audio problems'));
      append(counts, 'dd', num(audio.reported_tracks_with_problems));
    }
    append(result, 'p', I18n.t(cueStatuses[cues.status]));
    if (cues.status !== 'not_checked') {
      const counts = append(result, 'dl', '');
      for (const [label, count] of [
        ['Sidecar files with verified cue entries', cues.files_with_verified_entries],
        ['Invalid or unreadable sidecar files', cues.files_invalid_or_unreadable],
        ['Sidecar files not checked', cues.files_not_checked],
      ]) {
        append(counts, 'dt', I18n.t(label));
        append(counts, 'dd', num(count));
      }
      if (cues.scan_limited || cues.files_invalid_or_unreadable || cues.files_not_checked)
        append(result, 'p', I18n.t('The cue scan was incomplete.'));
      // #292: a DAT and its EXT in one folder; reports saved before 1.9.0 lack these counts.
      const tables = [
        ['Beat grids with a matching sub-millisecond table', cues.grid_tables_matching || 0],
        ['Beat grids with a cleared sub-millisecond table', cues.grid_tables_cleared || 0],
        ['Beat grids whose sub-millisecond table disagrees', cues.grid_tables_mismatched || 0],
      ];
      if (tables.some(([, count]) => count)) {
        const grids = append(result, 'dl', '');
        for (const [label, count] of tables) {
          append(grids, 'dt', I18n.t(label));
          append(grids, 'dd', num(count));
        }
        if (cues.grid_tables_mismatched)
          append(result, 'p', I18n.t('A sub-millisecond table that disagrees no longer describes its beat grid.'));
      }
      append(result, 'p', I18n.t('Sidecar cues are not matched to catalog tracks or counted as unique cues.'));
    }
  }

  function render(data) {
    result.replaceChildren();
    append(result, 'h4', I18n.t(formats[data.format]));
    append(result, 'p', data.classic_inspected
      ? I18n.t('Classic Device Library was inspected. This is not a playback or deck-compatibility guarantee.')
      : I18n.t('Classic Device Library was not inspected.'));
    if (data.classic_inspected) {
      const outcome = append(result, 'p', data.counts.errors > 0
        ? I18n.t('The local check found errors. Fix them before testing the export on a deck.')
        : I18n.t('No errors were reported by the local check. The target deck still needs a playback test.'));
      outcome.id = 'usb-integrity-local-outcome';
    }
    if (data.deck_compatibility.one_library.status === 'present_unchecked')
      append(result, 'p', I18n.t('OneLibrary detected by filename only; its contents were not inspected.'));
    if (data.one_library_inspected && data.classic_inspected)
      append(result, 'p', I18n.t('The check did not compare the two catalogs.'));
    renderCompatibility(data);
    if (data.analysis_validation_budget_exhausted)
      append(result, 'p', I18n.t('The ANLZ read budget was reached. Some file framing was not checked.'));
    if (data.findings.some(finding => finding.code === 'audio_missing'))
      append(result, 'p', I18n.t('For missing audio, compare the exact catalog path with the export, including case and Unicode spelling. Do not rename files based on a close match.'));
    append(result, 'p', I18n.t('On the target deck, browse, load, play and seek a known-good stereo PCM WAV (16-bit, 44.1 kHz), then test tracks from your set.'));
    const counts = append(result, 'dl', '');
    function catalogCounts(name, tracks, playlists) {
      const prefix = name ? I18n.t(name) + ' · ' : '';
      append(counts, 'dt', prefix + I18n.t('Tracks'));
      append(counts, 'dd', num(tracks));
      append(counts, 'dt', prefix + I18n.t('Playlists'));
      append(counts, 'dd', num(playlists));
    }
    if (data.one_library_inspected) {
      if (data.classic_inspected) catalogCounts('Classic Device Library', data.tracks, data.playlists);
      catalogCounts('OneLibrary', data.one_library_tracks, data.one_library_playlists);
    } else {
      catalogCounts('', data.tracks, data.playlists);
    }
    for (const [label, value] of [
      ['Errors', data.counts.errors],
      ['Warnings', data.counts.warnings], ['Information', data.counts.information],
      ['Omitted findings', data.counts.omitted_findings],
    ]) {
      append(counts, 'dt', I18n.t(label));
      append(counts, 'dd', num(value));
    }
    if (!data.findings.length) return;
    const findings = append(result, 'details', '');
    append(findings, 'summary', I18n.t('Integrity findings'));
    const list = append(findings, 'ul', '');
    for (const finding of data.findings) {
      const row = append(list, 'li', I18n.t(severities[finding.severity]) + ': ' + finding.message);
      for (const [key, label] of [['track_id', 'Track ID'], ['playlist_id', 'Playlist ID'], ['position', 'Position']]) {
        if (finding[key] !== undefined) append(row, 'small', ' · ' + I18n.t(label) + ': ' + num(finding[key]));
      }
      if (finding.relative_path) {
        append(row, 'br', '');
        append(row, 'bdi', finding.relative_path);
      }
    }
  }

  form.addEventListener('submit', wrap(async event => {
    event.preventDefault();
    if (!configured || running) return;
    running = true;
    submit.disabled = true;
    report = null;
    download.hidden = true;
    result.textContent = I18n.t('Checking USB export integrity');
    try {
      const start = await api('/api/prolink-integrity', {
        method: 'POST',
        body: JSON.stringify({
          root: $('#usb-integrity-root').value.trim(),
          check_analysis: $('#usb-integrity-analysis').checked,
        }),
      });
      report = await poll(start.job);
      render(report);
      download.hidden = false;
    } catch (error) {
      result.textContent = error?.message || I18n.t('Integrity check did not finish.');
      throw error;
    } finally {
      running = false;
      submit.disabled = !configured;
    }
  }));

  download.addEventListener('click', () => {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2) + '\n'], {type: 'application/json'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'usb-export-integrity.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
})();
