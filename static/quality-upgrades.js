/* Low-bitrate lossy tracks in frequent use, from the selected capture or snapshot. Recorded paths are not requested. */
window.QualityUpgrades = (() => {
  const label = key => esc(I18n.t(key));
  const state = {source: '', max_bitrate: '256', min_plays: '10', offset: 0, revision: 0, language: '', result: null};
  const columns = ['Track', 'Format', 'Bitrate', 'Plays', 'Rating', 'Playlists'];
  const counted = value => value === null || value === undefined ? label('Unknown') : esc(num(value));
  const results = () => document.getElementById('stats-upgrade-results');

  function row(track) {
    return '<tr data-upgrade-track="' + esc(track.id) + '"><td><strong class="track-cell-title" dir="auto">' +
      esc(track.title || I18n.t('Untitled')) + '</strong><div class="track-cell-meta">' +
      (track.artist ? '<bdi>' + esc(track.artist) + '</bdi>' : '') + '</div></td><td><bdi>' +
      (track.format ? esc(track.format) : label('Unknown')) + '</bdi></td><td>' +
      esc(I18n.t('{value} kbps', {value: track.bitrate})) + '</td><td>' + counted(track.play_count) + '</td><td>' +
      counted(track.rating) + '</td><td>' + counted(track.playlists) + '</td></tr>';
  }

  /* The table has a bounded height and a floor for its Track column, so it can scroll both ways.
     A table that scrolls takes a place in the tab order and the arrow keys scroll it; one that fits does not. */
  function scrollStop() {
    const region = results()?.querySelector('.native-table');
    if (!region) return;
    if (region.scrollHeight > region.clientHeight + 1 || region.scrollWidth > region.clientWidth + 1) region.tabIndex = 0;
    else region.removeAttribute('tabindex');
  }
  new ResizeObserver(scrollStop).observe(document.getElementById('stats-upgrades'));

  function pager(result) {
    const first = result.rows.length ? result.offset + 1 : 0;
    const button = (direction, key, enabled) => '<button type="button" class="button secondary small" data-upgrade-page="' +
      direction + '"' + (enabled ? '' : ' disabled') + '>' + label(key) + '</button>';
    return '<nav class="native-pagination" aria-label="' + label('Results pages') + '">' +
      button('previous', 'Previous', result.offset > 0) +
      '<span class="native-page-range" role="status" tabindex="-1">' + esc(num(first)) + '–' +
      esc(num(result.offset + result.rows.length)) + ' ' + label('of') + ' ' + esc(num(result.total)) + ' ' +
      label('results') + '</span>' +
      button('next', 'Next', result.offset + result.page_size < result.total) + '</nav>';
  }

  function paint(result, focus) {
    const host = results();
    const counts = '<p class="subtle" data-upgrade-counts>' + esc(I18n.t(
      'Tracks considered: {considered} · lossless, skipped: {lossless} · no recorded bitrate, not judged: {unknown}',
      {considered: result.counts.considered, lossless: result.counts.lossless, unknown: result.counts.unknown_bitrate}
    )) + '</p>';
    if (!result.total) {
      host.innerHTML = counts + '<p role="status">' + label('No tracks match these filters.') + '</p>';
      return;
    }
    // The download repeats the limits of the list on screen and returns every candidate, not one page.
    const download = new URLSearchParams({source: result.source, max_bitrate: result.max_bitrate, min_plays: result.min_plays});
    // The order is the server's ranking of the whole list, so the page offers no sorting of its visible rows.
    host.innerHTML = counts + '<div class="native-table" role="group" aria-labelledby="stats-upgrades-title">' +
      '<table data-sort-scope="server"><thead><tr>' +
      columns.map(key => '<th scope="col">' + label(key) + '</th>').join('') + '</tr></thead><tbody>' +
      result.rows.map(row).join('') + '</tbody></table></div>' + pager(result) +
      '<a class="button secondary small" data-upgrade-csv href="/api/collection/quality-upgrades.csv?' + esc(download) +
      '">' + label('Download tracks CSV ↓') + '</a>';
    for (const button of host.querySelectorAll('[data-upgrade-page]')) {
      button.onclick = wrap(() => {
        const direction = button.dataset.upgradePage;
        state.offset = Math.max(0, result.offset + (direction === 'next' ? result.page_size : -result.page_size));
        return load(direction);
      });
    }
    scrollStop();
    if (focus && document.activeElement === document.body) {
      (host.querySelector('[data-upgrade-page="' + focus + '"]:enabled') || host.querySelector('.native-page-range'))
        .focus({preventScroll: true});
    }
  }

  async function load(focus) {
    const host = results(), source = state.source, revision = ++state.revision;
    // Keep the current page on screen while the next one is requested.
    if (!state.result) host.innerHTML = '<p role="status">' + label('Loading') + '</p>';
    host.setAttribute('aria-busy', 'true');
    let result = null;
    try {
      result = await api('/api/collection/quality-upgrades?' + new URLSearchParams({
        source, max_bitrate: state.max_bitrate, min_plays: state.min_plays, offset: state.offset
      }), {feedback: false});
    } catch {
      // The message below replaces the list; a later visit or Apply requests it again.
    }
    if (revision !== state.revision || !host.isConnected) return;
    host.removeAttribute('aria-busy');
    // A page that did not change is left as it is, so the table keeps its scroll position and keyboard focus
    // when the counters above are updated.
    const unchanged = result && state.result && JSON.stringify(result) === JSON.stringify(state.result);
    state.result = result;
    if (unchanged) return;
    if (result) {
      paint(result, focus);
      return;
    }
    host.innerHTML = '<p role="status" tabindex="-1">' + label('Quality upgrade candidates could not be loaded.') + '</p>';
    // The message replaces the pager button that had focus; keep the keyboard at the message.
    if (focus && document.activeElement === document.body) host.firstChild.focus({preventScroll: true});
  }

  function frame(section) {
    state.language = I18n.language;
    section.innerHTML = '<h3 id="stats-upgrades-title">' + label('Quality upgrade candidates') + '</h3><p class="subtle">' +
      label('Low-bitrate lossy tracks you play often are the first to buy or rip again. Ranked by plays, then rating, then playlists.') +
      '</p><form class="stats-controls" id="stats-upgrade-form"><label><span>' + label('Bitrate maximum · kbps') +
      '</span><input id="stats-upgrade-bitrate" type="number" min="1" max="2000" step="1" required value="' +
      esc(state.max_bitrate) + '"></label><label><span>' + label('Minimum plays') +
      '</span><input id="stats-upgrade-plays" type="number" min="0" max="1000000" step="1" required value="' +
      esc(state.min_plays) + '"></label><button type="submit" class="button secondary">' + label('Apply') +
      '</button></form><div id="stats-upgrade-results"></div>';
    section.querySelector('form').onsubmit = wrap(event => {
      event.preventDefault();
      // valueAsNumber turns accepted spellings such as 1e2 into the plain whole number the route expects.
      state.max_bitrate = String(document.getElementById('stats-upgrade-bitrate').valueAsNumber);
      state.min_plays = String(document.getElementById('stats-upgrade-plays').valueAsNumber);
      state.offset = 0;
      return load();
    });
  }

  /* Follow the page-wide collection selection. An empty source hides the section. */
  function show(source) {
    const section = document.getElementById('stats-upgrades');
    section.hidden = !source;
    if (!source) {
      Object.assign(state, {source: '', offset: 0, result: null});
      state.revision++;
      section.replaceChildren();
      return Promise.resolve();
    }
    if (source !== state.source) Object.assign(state, {source, offset: 0, result: null});
    if (!section.firstChild || state.language !== I18n.language) {
      frame(section);
      if (state.result) paint(state.result);
    }
    return load();
  }

  return {show};
})();
