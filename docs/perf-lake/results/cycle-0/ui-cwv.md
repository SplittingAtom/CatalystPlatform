# UI Core Web Vitals (Cycle 0 baseline)

UI: https://catalyst.atom.splittingatom.io · settle 4500ms · cold=first visit, warm=reload · TBT = INP lab proxy

| route | LCP cold/warm ms | FCP cold ms | CLS | TBT ms | TTFB ms | load cold ms | JS KB |
|---|---|---|---|---|---|---|---|
| login | 212/192 | 48 | 0.001 | 0 | 14 | 59 | 0 |
| home_dashboard | 196/196 | 44 | 0.001 | 0 | 8 | 67 | 0 |
| admin_config | 0/1520 | 48 | 0 | 0 | 25 | 481 | 252 |
| user_management | 188/148 | 76 | 0 | 0 | 55 | 105 | 53 |
| compute | 48/196 | 48 | 0 | 0 | 15 | 61 | 67 |
| gists | 676/172 | 384 | 0 | 0 | 330 | 558 | 170 |
| settings | 92/68 | 92 | 0 | 0 | 51 | 100 | 50 |

Query time-to-first-row: {"note":"query editor (.cm-content) not found — skipped"}
