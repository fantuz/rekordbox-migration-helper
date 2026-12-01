/* Recorded size totals and optional observations from the explicit File health scan. */
window.CollectionStorage = (() => {
  const label = key => esc(I18n.t(key));
  const size = value => value === null ? label('Unknown') : esc(bytes(value));
  const coverage = (known, total) => esc(I18n.t('{known} of {total} entries with size evidence', {known, total}));

  function card(key, title, row, currentPathConflicts = null) {
    let conflicts = row.conflicts ? ' · ' + esc(I18n.t('{count} recorded paths with conflicting sizes', {count: row.conflicts})) : '';
    if (currentPathConflicts !== null) {
      const summary = esc(I18n.t('{count} current paths with conflicting recorded sizes', {count: currentPathConflicts}));
      conflicts = ' · ' + (currentPathConflicts
        ? '<button type="button" class="text-button" id="stats-stale-paths">' + summary + '</button>'
        : summary);
    }
    return '<article class="stat-card" data-storage-card="' + key + '"><span>' + label(title) +
      '</span><strong>' + size(row.bytes) + '</strong><small>' + coverage(row.known, row.total) + conflicts + '</small></article>';
  }

  function formats(rows, open) {
    if (!rows?.length) return '';
    const body = rows.map(item => {
      const name = item.format === 'other' ? label('Other') : item.format === 'unknown' ? label('Unknown') : esc(item.format);
      const missing = item.known < item.total ? '<br><small class="subtle">' + coverage(item.known, item.total) + '</small>' : '';
      return '<tr data-storage-format="' + esc(item.format) + '"><th scope="row"><bdi>' + name +
        '</bdi></th><td>' + esc(num(item.total)) + '</td><td data-sort-value="' + esc(item.bytes ?? '') + '">' +
        size(item.bytes) + missing + '</td></tr>';
    }).join('');
    return '<details id="stats-storage-formats"' + (open ? ' open' : '') + '><summary>' +
      label('Recorded size by format') + '</summary><p class="subtle">' +
      label('The format uses the recorded path extension or saved format. Totals include entries with known sizes.') +
      '</p><div class="native-table"><table><thead><tr><th scope="col">' + label('Format') +
      '</th><th scope="col">' + label('Entries') + '</th><th scope="col" data-sort-type="number">' + label('Recorded total') +
      '</th></tr></thead><tbody>' + body + '</tbody></table></div></details>';
  }

  function scanCoverage(observed) {
    if (!observed.statuses) return '';
    const statusLabels = {playable: 'Accessible', missing: 'Missing', inaccessible: 'Inaccessible',
      cloud_only: 'Online-only placeholder', unverified: 'Unverified', unchecked: 'Unchecked'};
    const actionable = new Set(['playable', 'missing', 'inaccessible', 'cloud_only']);
    const items = Object.entries(statusLabels).map(([status, title]) => {
      const count = observed.statuses[status];
      const text = label(title) + ' · ' + esc(num(count));
      return count && actionable.has(status)
        ? '<button type="button" data-storage-status="' + status + '">' + text + '</button>'
        : '<span>' + text + '</span>';
    }).join('');
    return '<div class="file-health-counts" role="group" aria-label="' + label('Scan coverage') + '">' +
      '<strong>' + label('Scan coverage') + '</strong>' + items + '</div><p class="subtle">' +
      label('File health applies the status to the full saved source.') + '</p>';
  }

  function measurements(observed) {
    const names = {current: 'Found at current path', alternate: 'Found at an alternate recorded path',
      mapped: 'Found through an audio folder mapping', placeholder: 'Online-only placeholder'};
    const rows = Object.entries(names).map(([kind, title]) => {
      const item = observed.locations[kind];
      const sameEntries = item.paired && item.paired < item.entries
        ? '<br><small class="subtle">' + label('Logical size') + ' · ' + size(item.paired_bytes) + '</small>' : '';
      const mismatches = item.paired ? esc(num(item.mismatches)) + ' / ' + esc(num(item.paired)) : label('Unknown');
      return '<tr data-storage-location="' + kind + '"><th scope="row">' + label(title) +
        '</th><td data-sort-value="' + esc(item.bytes ?? '') + '">' + size(item.bytes) + ' · ' + esc(num(item.entries)) +
        '</td><td data-sort-value="' + esc(item.recorded_bytes ?? '') + '">' + size(item.recorded_bytes) +
        sameEntries + '</td><td data-sort-value="' + esc(item.paired ? item.mismatches : '') + '">' +
        mismatches + '</td></tr>';
    }).join('');
    const when = snapshotMoment(new Date(observed.checked_at * 1000).toISOString());
    return '<p class="subtle">' + label('Last checked') + ' · ' + esc(when) + ' · ' +
      label(observed.state) + ' · ' + label('Checked') + ' ' +
      esc(num(observed.checked)) + ' / ' + esc(num(observed.total)) + '</p>' +
      scanCoverage(observed) +
      '<div class="native-table"><table><thead><tr><th scope="col">' + label('Location') +
      '</th><th scope="col" data-sort-type="number">' + label('Logical size') + ' · ' + label('Entries') +
      '</th><th scope="col" data-sort-type="number">' + label('Recorded size for these entries') +
      '</th><th scope="col" data-sort-type="number">' + label('Recorded size differs') + '</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }

  function render(storage, source, filters) {
    const host = document.getElementById('stats-storage');
    host.hidden = !storage;
    if (!storage) {
      host.replaceChildren();
      return;
    }
    const openFormats = host.querySelector('#stats-storage-formats')?.open;
    const observed = storage.observed;
    const currentPathConflicts = source ? storage.current_path_conflicts ?? null : null;
    const messages = {
      workspace: 'Local observations come from the last File health scan. Capture a snapshot to check the loaded workspace.',
      mapping_changed: 'Audio folder mappings changed. Run File health again.',
      legacy: 'Run File health to collect size evidence.',
      not_started: 'Run File health to collect size evidence.'
    };
    host.innerHTML = '<h3>' + label('Storage') + '</h3><p class="subtle">' +
      label('Sizes are logical bytes. Cloud locations are path hints. Entries may share a file.') +
      '</p><div class="stats-cards">' + card('recorded', 'Recorded total', storage.recorded) +
      card('unique-paths', 'Distinct recorded paths', storage.unique_paths, currentPathConflicts) +
      card('cloud', 'Recorded cloud-location size', storage.cloud) +
      card('streaming', 'Streaming references', storage.streaming) + '</div>' +
      formats(storage.formats, openFormats) +
      (observed.locations ? measurements(observed) : '<p class="subtle">' + label(messages[observed.state]) + '</p>') +
      '<button type="button" class="button secondary small" id="stats-file-health">' + label('File health') + '</button>';
    const stalePaths = host.querySelector('#stats-stale-paths');
    if (stalePaths) stalePaths.onclick = () => {
      if (window.NativeCollection?.source() === source) showView('review', {stalePaths: filters});
    };
    for (const button of host.querySelectorAll('#stats-file-health, [data-storage-status]')) {
      button.onclick = () => {
        if (source) window.FileHealth?.forSource(source, {status: button.dataset.storageStatus});
        showView('file-health');
      };
    }
  }

  return {render};
})();
