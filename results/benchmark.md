| | PostgreSQL 17.12 | ClickHouse 25.8.33.6 |
|---|---|---|
| Report time (median of 5) | 0.670 s | 0.240 s |
| Fastest run | 0.645 s | 0.237 s |
| Table size on disk | 425 MB (+ 271 MB indexes) | 141 MB |

Rows: 5,010,000. Same result on both sides: yes. ClickHouse was **2.8x** faster on this report. Measured 2026-12-14T05:41:35+00:00 on Darwin arm64, Docker on localhost.
