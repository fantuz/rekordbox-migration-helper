# Performance measurements and cache boundaries

GitHub source checks measure duplicate review with synthetic collections of **33,000 and 100,000 tracks**. They exercise the actual API filters, connected recording groups, evidence facets, a cold query and five subsequent 40-row pages. No private library is used. The `source-validation-ubuntu-24.04-attempt-N` artifact contains `performance.json` with elapsed time, incremental peak allocations and graph-build counts; `N` identifies the producing job's workflow attempt.

A generous CI budget catches accidental quadratic work: 60 seconds per cold query, 10 seconds per subsequent page and 600 MiB of incremental Python allocations. These are regression limits for the synthetic workload, not a promise about all hardware or complete library import time. Compare recorded measurements across equivalent runners before tightening them or changing the storage model. Browser rendering, audio hashing, native database extraction and archive compression need separate measurements.

Duplicate review retains **one filtered result per loaded catalog**. Paging or switching between pair and recording-group views reuses its sorted candidates and connected graphs. A changed filter, keeper policy, catalog description set, review decision, held conflict, file inventory or content verification replaces the result. Nested session changes are hashed by value, so modifying an existing dictionary cannot silently reuse stale evidence. Catalog source-derived changes must call the existing `refresh_counts()` method, which replaces the description set. Comments and other sidecar metadata do not rewrite captured duplicate evidence.

The cache retains no audio and writes nothing to source libraries. It intentionally spends linear time hashing current session evidence on every request; this is safer than relying on fragile invalidation flags scattered across mutation endpoints. If hashing becomes a measured cost, use a centralized revision model with equivalent invalidation tests before removing that check. SQLite indexes or full-text search should follow measurements of the actual query, rather than a speculative rewrite.

Per-operation cancellation is cooperative. A cancellation request takes effect at the next progress checkpoint; native libraries and individual file reads can take time to return. Completed reports, saved decisions and deliberately exported files remain available.

The native ZIP writer looks up each merged track's related rows through that track's own index. Rekordbox databases also index the deleted flag by itself and store no planner statistics. A lookup filtered on both could therefore be driven by the flag and visit most of a table for every merge. The writer keeps the flag out of index selection, so the database step grows with the number of merges. A regression test reads the query plan of each per-track statement against that index layout. Rewriting the archive then accounts for most of the export time.

The Chromium workflow-integrity test also measures the Library lab editor against a disposable **5,000-track** snapshot over the real HTTP server. It records time to the first useful table and the nearest-rank p95 of five search-to-render samples. No more than 30 track rows may be rendered at once. Initial regression ceilings are 10 seconds for the first table and 5 seconds for search p95; retain actual timings in the JSON artifact and compare equivalent runners before tightening them. This small sample and its generous ceilings do not establish a production latency SLA. See `migration_readiness` in the workflow-integrity report and its browser trace.

Completed in-memory job results expire after one hour or when more than 256 terminal records accumulate. Running jobs and completion callbacks are protected. A client polling an expired ID receives 404; saved reports, decisions and completed export files remain in their normal history views. Restarting the application also clears transient job records.

Library bubbles bounds each graph page to 60 categories. A detached canvas measures text and the browser checks final SVG bounds in one batch. Resize notifications coalesce, and the same graph at the same scale reuses its fitted labels. The track table requests only its ordered page and evidence. It skips collection-wide ranking statistics and keeps the current SVG when paged or sorted.

The Chromium, Firefox and WebKit fixtures check the request count and DOM identity after paging, sorting and recolouring. They also count live SVG text-length probes and test the standalone export’s layout, keyboard actions and empty states. These are operation counts. They do not measure GPU utilization or track playback, which Workbench delegates to the operating system.

In a focused synthetic test using a 40,000-track saved snapshot, the first
availability request took 167 ms before and 186 ms with the playback index.
After availability, issuing the first preview grant took 111 ms before and
17 ms with the index. These are local Flask timings. Browser decoding and
storage latency were outside this measurement. Normal streams still use 64
KiB chunks. A two-byte browser range probe now requests two bytes from the
file wrapper.

Visible play buttons now submit one coalesced availability request as soon as the current group of rows is ready. Workbench verifies a selected file again before issuing or serving a preview. Before adding cue markers to the projection, a synthetic 40,000-track snapshot with cue data spent about 410 ms on its cold decode and projection and about 4 ms on a warm source lookup. Holding cue timings adds cold projection work for cue-heavy collections. These timings exclude filesystem probing, HTTP transport and browser decoding. The shared on-disk file-status cache keeps up to 100,000 observations so repeated passes through a 40,000-track collection can reuse recent evidence. Cold collection reads and batches with many file-status misses remain separate targets. Audio transfers use 64 KiB chunks for ordinary reads and respect shorter browser byte-range probes.
