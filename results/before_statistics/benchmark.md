| | PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) | ClickHouse 25.8.33.6 |
|---|---|---|
| Report time (median of 5) | 3.568 s | 0.207 s |
| Fastest run | 3.404 s | 0.194 s |
| Table size on disk | 696 MB | 140 MB |

Rows: 5,010,005. Same result on both sides: yes. ClickHouse was **17.3x** faster on this report. Measured 2026-12-13T21:25:46+00:00 on Darwin arm64, Docker on localhost.
