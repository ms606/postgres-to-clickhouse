| | PostgreSQL 17.12 | ClickHouse 25.8.33.6 |
|---|---|---|
| Report time (median of 5) | 0.718 s | 0.230 s |
| Fastest run | 0.684 s | 0.201 s |
| Table size on disk | 696 MB | 140 MB |

Rows: 5,010,005. Same result on both sides: yes. ClickHouse was **3.1x** faster on this report. Measured 2026-12-13T21:26:36+00:00 on Darwin arm64, Docker on localhost.
