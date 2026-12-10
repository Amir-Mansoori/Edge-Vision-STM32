# Baseline measurements

## Build size

Output of `arm-none-eabi-size Hello_World.elf` (STM32F767ZI, 2 MB flash, 512 KB RAM):

| text | data | bss | dec | hex | file |
| ---: | ---: | ---: | ---: | ---: | --- |
| 92284 | 496 | 55416 | 148196 | 242e4 | Hello_World.elf |

Derived values:

| Memory | Sections | Bytes | KB | Share of device |
| --- | --- | ---: | ---: | ---: |
| Flash | `text` + `data` | 92780 | 90.6 | 4.4 % of 2 MB |
| Static RAM | `data` + `bss` | 55912 | 54.6 | 10.7 % of 512 KB |

Notes:

- KB means 1024 bytes in this document.
- `text` holds code and constants, `data` holds initialised variables (stored in flash and copied to RAM at start-up), and `bss` holds zero-initialised variables.
- The reserved minimum heap and stack are part of `bss`.
- The lwIP heap at a fixed address (`LWIP_RAM_HEAP_POINTER`) is not part of the ELF, so add `MEM_SIZE` (16384 B) to the RAM figure.

## UDP image round trip

Measured with the benchmark in the monitor app (`tools/monitor/stm32_eth_monitor.py`), PC to board and back, over UDP.

Setup:

| Item | Value |
| --- | --- |
| Image | 128 x 128 grayscale, 16 384 B |
| Chunks | 16 chunks of 1024 B, each with an 8-byte header |
| Runs | 20, one after another (100 ms between runs) |
| Result | 20 of 20 frames complete, 16 of 16 chunks in every run, all pixels correct |

Definitions (all times are measured on the PC clock, `time.perf_counter()`):

| Metric | Meaning |
| --- | --- |
| `send_ms` | First chunk sent to last chunk sent |
| `frame_ms` | First chunk sent to last reply received |
| chunk round trip (`rtt`) | One chunk sent to its own reply received; the CSV stores the min, median and max of the 16 chunks in each run |

Results over the 20 runs:

| Metric | Min | Median | Mean | p95 | Max |
| --- | ---: | ---: | ---: | ---: | ---: |
| `send_ms` (ms) | 18.2 | 22.0 | 23.0 | 27.7 | 32.4 |
| `frame_ms` (ms) | 21.9 | 25.5 | 26.7 | 31.9 | 36.4 |
| `rtt_min_ms` (ms) | 1.34 | 1.55 | 1.70 | 2.47 | 2.59 |
| `rtt_median_ms` (ms) | 1.76 | 3.15 | 3.10 | 3.91 | 3.97 |
| `rtt_max_ms` (ms) | 4.49 | 5.60 | 6.42 | 9.26 | 13.70 |

Each row summarises that column of the CSV, so the `rtt` rows are statistics of per-run values, not of all 320 individual chunks. Image throughput at the median frame time is about 627 KB/s (16 KB in 25.5 ms).

Observations:

- `send_ms` is about 1.5 ms per chunk gap, which is the app's pacing (pause plus timer overhead), not the board. Most of `frame_ms` is this pacing.
- `frame_ms` is about 3.7 ms longer than `send_ms` (range 1.3 to 5.0 ms), which is about one chunk round trip after the last chunk is sent.
- A typical chunk takes about 3.1 ms to come back, the fastest about 1.5 ms. The wire time for a 1 KB packet at 100 Mbit/s is only about 0.09 ms, so the rest is software on the PC (PySide6/Qt event loop, Windows timer) and on the board (main-loop polling of `MX_LWIP_Process()`).
- The worst chunk (13.7 ms) was in run 15, which was also the slowest frame (36.4 ms).

Limit of this measurement: the times include PC-side delays (PySide6/Qt event loop, Windows timer), so they are an upper bound for the network and board part.
