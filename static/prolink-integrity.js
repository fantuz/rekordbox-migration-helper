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
    if (data.one_library_detected)
      append(result, 'p', I18n.t('OneLibrary detected by filename only; its contents were not inspected.'));
    if (data.analysis_validation_budget_exhausted)
      append(result, 'p', I18n.t('The ANLZ read budget was reached. Some file framing was not checked.'));
    if (data.findings.some(finding => finding.code === 'audio_missing'))
      append(result, 'p', I18n.t('For missing audio, compare the exact catalog path with the export, including case and Unicode spelling. Do not rename files based on a close match.'));
    append(result, 'p', I18n.t('On the target deck, browse, load, play and seek a known-good stereo PCM WAV (16-bit, 44.1 kHz), then test tracks from your set.'));
    const counts = append(result, 'dl', '');
    for (const [label, value] of [
      ['Tracks', data.tracks], ['Playlists', data.playlists], ['Errors', data.counts.errors],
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
