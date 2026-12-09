# Saved-snapshot memory benchmark

The existing `packaging/benchmark_library.py` measures saved-snapshot view latency, not whole-process memory. To compare peak resident memory with and without cue, tempo, and tag evidence, run the opt-in benchmark from a Workbench development environment on Linux or macOS:

```sh
python packaging/benchmark_snapshot_rss.py --tracks 150000
```

Each profile saves two synthetic libraries in a temporary sidecar. A separate fresh process loads both through the normal immutable shared-library path and repeats a real ratings API read against each. It verifies that the readers use the same two held objects. There is no input path to a personal library, no audio-file reads and no network. The JSON records per-snapshot counts, serialized and packed payload sizes (not total database size), elapsed seconds and high-water RSS after each phase. The default is 100,000 tracks per snapshot, bounded to at most 200,000, with a three-minute timeout per child process. Run only if the machine has sufficient spare memory.

Example, Linux x86-64 / Python 3.12.16, 150,000 tracks per snapshot:

| Profile | Per snapshot | JSON / packed size per snapshot | Peak after one / two snapshots |
| --- | --- | --- | --- |
| Bare metadata | No populated cues, tempo markers or raw tags | 85 / 7 MiB | 379 / 620 MiB |
| Rich metadata | 337,500 cues, 240,000 tempo markers and 100,000 raw tag dictionaries | 133 / 12 MiB | 665 / 1,139 MiB |

The warm ratings reads did not raise either peak. In this run the richer fixture raised the two-snapshot peak by about 519 MiB, even though each compressed database payload grew by only about 5 MiB. Disk size is not a useful proxy for peak memory. Measurements include application startup and transient decoding allocations; differences between phases do not measure retained heap. These are synthetic saved-read workloads, not measurements of simultaneous analysis, capture, import, export, or audio decoding. They do not establish a 2 GB ceiling or justify raising an existing limit.
