# EAI P0 load acceptance: AC-SYNC-40 / AC-SYNC-41 (SYNC §11)

Reviewer role: qa-security (W3). I changed no product code. Spec: `specs/expedition-sync.md` §11 (SYNC). Tools:
`tools/loadtest.py --scenario lab` (client), `tools/loadserver.py` (test-only launcher seam). Seam guard test:
`backend/tests/test_flow_loadseam.py`. Error-classification tests: `backend/tests/test_flow_loadtest_classify.py`.

There are three rounds in this document:

- **W4 round (current): integration `4e6c541`, all four W4 flags on**, branch `qa-w4-accept`.
  **AC-SYNC-40 PASS, AC-SYNC-41 PASS, 30-minute soak PASS.** See §W4 at the end.
- **Round 2 (formal, current): integration `292f22b`** plus the probe fix `7f8ce83`, branch `qa-w3-probe`.
  **AC-SYNC-40 PASS, AC-SYNC-41 PASS, 30-minute soak PASS**, with every §11.3 row met. See §0.
- Round 1 (history): integration `de5908e`, branch `qa-load`. Both checks failed. §1–§6 keep that record, together
  with the profiling that led to DEFECT-5 to DEFECT-8.

## 0. Round 2: formal rerun at 292f22b

### 0.1 What changed since round 1

This is product code from other owners, merged at `292f22b`:

- DEFECT-5:
  - no DB waits under the room lock;
  - a per-connection inbound queue with `EXP_MOVE` coalescing;
  - each broadcast encoded once;
  - WAL, with writes inline on the event loop when the write lock is free;
  - a read-only connection;
  - permessage-deflate turned off in the image.
- DEFECT-6: an incremental per-user learning aggregate (R-1: resident memory is bounded).
- DEFECT-7: re-joining the room you are already in is idempotent.
- R-2: the large result columns are compressed.
- R-3: the anti-flood close now needs 200 drops within 60 s.
- Indexes on `events`, `session_members` and `xp_ledger`.
- §11.3 gained the 30-minute soak RSS row.

Tool changes (QA):

- R-5 (`2d348c5`, `f643bba`): a close is excused as injected only when an injection happened in that round **and**
  the close code matches it. 1008, 1009 and 1011 are always errors.
- `7f8ce83`: `_probe` no longer probes a socket that has an injected close announced but has not reconnected yet,
  or a socket that is dead. See §0.5.

### 0.2 Setup

The same §11.1 setup as round 1 (§1), with these specifics:

- **Image:** rebuilt from the `292f22b` Dockerfile, tagged `feynruta-server:qa-292f22b`. The only build difference
  is the CA bundle used for pip, which is deleted afterwards.
- **Server command:** the product flags `--ws-max-size 65536 --ws-per-message-deflate false`, run through the
  launcher seam.
- **Container:** Docker `--cpus 0.5 --memory 512m`, confirmed with `docker inspect`: `NanoCpus=500000000`,
  `Memory=536870912`.
- **Client:** a separate host process.
- **Load:** 50 rooms × 4, a 60 s warm-up, then 600 s (AC-40, AC-41) or 1800 s (soak).
- **AI:** off for AC-40 and the soak; `FEYNRUTA_FAKE_AI=saturate` for AC-41. In this tool, `--fake-ai saturate` is a
  server env var.
- **Faults (§11.2):** all on, and `--check-db` on all three runs.
- **Run order:** the three runs went one after another on the same host, from 12:10 to 13:17 UTC.

### 0.3 Verdict per §11.3 row

| §11.3 row | Threshold | AC-40 (AI off, 600 s) | AC-41 (saturate, 600 s) | Soak (AI off, 1800 s) |
| --- | --- | --- | --- | --- |
| Other messages RTT p95 | < 300 ms | **PASS** 55.0 ms (p50 3.6, p99 84.0; n 57 329) | **PASS** 49.8 ms (p50 3.1, p99 80.9; n 57 811) | **PASS** 89.3 ms (p50 4.8, p99 178.3; n 169 304) |
| `EXP_LAB` RESULT p95 / p99 | < 500 ms / < 1 s | **PASS** 52.8 / 83.1 ms (p50 2.9; n 28 691) | **PASS** 42.3 / 77.3 ms (p50 2.6; n 28 952) | **PASS** 85.3 / 169.8 ms (p50 3.7; n 83 905) |
| Transaction p95 (`tx_ms`, median / max of 10 s windows) | < 50 ms | **PASS** 0.5 / 0.7 ms | **PASS** 0.5 / 1.4 ms | **PASS** 0.5 / 2.3 ms |
| Room-lock wait p95 (median / max of windows) | < 100 ms | **PASS** < 0.01 / < 0.01 ms | **PASS** < 0.01 / < 0.01 ms | **PASS** < 0.01 / < 0.01 ms |
| Non-injected errors and disconnects | 0 | **PASS** 0 | **PASS** 0 | **PASS** 0 |
| Duplicate settlements (`--check-db`) | 0 | **PASS** 0 | **PASS** 0 | **PASS** 0 |
| Missing settlements (`--check-db`) | 0 | **PASS** 0 (3668 locked = 3668 `predicted`; 0 unsettled in flight) | **PASS** 0 (3698 = 3698) | **PASS** 0 (10 135 = 10 135) |
| RSS | < 400 MB | **PASS** 70 → 89 MB (max 92) | **PASS** 70 → 98 MB (max 101) | **PASS** 70 → 92 MB (max 92) |
| 30-min RSS: whole run < 400 MB, last 10 min growth < 1 MB/min | | n/a | n/a | **PASS**: max 92 MB; last 10 min +2.1 MB end to end, fitted slope 0.22 MB/min |
| FakeAI saturated: other rooms' `EXP_LAB` p95 | < 500 ms | n/a | **PASS** 42.3 ms | n/a |
| `queue_full > 0` (AC-SYNC-41) | > 0 | n/a | **PASS** 2616 | n/a |
| Reported without threshold | | DB 199.0 MB for 1932 groups, about 10.3 MB per 100 groups; `reject_reason` none; AI queue 0 | DB 202.1 MB for 1949 groups, about 10.4 MB per 100; `reject_reason` `queue_full` 2616 (74 %), `stale` 922 (26 %); AI queue max 8 running, 24 queued; 611 AI calls | DB 548.6 MB for 5324 groups, about 10.3 MB per 100; `reject_reason` none |

Other numbers from the same runs:

| Item | AC-40 | AC-41 | Soak |
| --- | --- | --- | --- |
| Groups run / finished by clients / stuck at end | 1932 / 1932 / 0 | 1949 / 1949 / 0 | 5324 / 5324 / 0 |
| `reports.dropped` / queued at end / `storage_retry` | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Injected: same-payload dup / changed payload / stale rev / disconnect / kick (close 4000) | 1163 / 82 / 234 / 254 / 2 (2) | 1138 / 102 / 276 / 256 / 2 (2) | 3242 / 248 / 755 / 720 / 6 (6) |
| Rounds aborted by an injected close (R-5 rule) | 0 | 0 | 2 |
| `EXP_LAB` p95 by action (ms) | take 59.6, leave 58.9, predict 52.5, move 52.2, evidence 50.9, join 43.0, start 39.9, transfer 39.9, observe 39.8 | observe 61.0, leave 47.0, take 46.1, evidence 40.4, predict 39.4, move 37.6, start 32.7, transfer 32.2, join 27.9 | move 91.7, join 87.3, predict 85.8, start 83.1, observe 78.7, transfer 78.6, take 78.0, leave 75.8, evidence 77.9 |
| Client CPU | 136.8 s | 132.4 s | 375.5 s |

Every injected close in all three runs was a kick or a disconnect fault with a matching code. No 1008, 1009 or 1011
appeared anywhere.

The volume is more than twice round 1's in the same 10 minutes: 1932 groups against 868. Rounds no longer stall
behind the server, so each room completes more of them.

### 0.4 Soak: per-minute series (minute after warm-up)

`EXP_LAB` and other p95 come from the client's RTT samples in each minute. The last bucket in the raw output is a
partial minute and is left out. tx p95, lock-wait p95 and RSS come from the `/debug/stats` and `/_loadtest/state`
poll nearest to the end of each minute.

| Min | `EXP_LAB` p95 (ms) | Other p95 (ms) | tx p95 (ms) | Lock p95 (ms) | RSS (MB) |
| --- | --- | --- | --- | --- | --- |
| 1 | 17.5 | 24.8 | 0.46 | < 0.01 | 89.4 |
| 2 | 23.6 | 31.3 | 0.45 | < 0.01 | 89.7 |
| 3 | 22.0 | 31.1 | 0.45 | < 0.01 | 90.2 |
| 4 | 24.7 | 27.9 | 0.42 | < 0.01 | 90.4 |
| 5 | 44.6 | 46.1 | 0.41 | < 0.01 | 90.9 |
| 6 | 61.6 | 61.8 | 0.47 | < 0.01 | 91.0 |
| 7 | 37.4 | 50.9 | 0.47 | < 0.01 | 91.0 |
| 8 | 69.0 | 68.0 | 0.53 | < 0.01 | 91.2 |
| 9 | 56.7 | 60.9 | 0.49 | < 0.01 | 91.3 |
| 10 | 69.6 | 65.0 | 0.50 | < 0.01 | 91.5 |
| 11 | 61.9 | 62.0 | 0.67 | < 0.01 | 92.0 |
| 12 | 62.7 | 66.1 | 0.50 | < 0.01 | 88.3 |
| 13 | 54.8 | 58.6 | 0.46 | < 0.01 | 88.4 |
| 14 | 61.2 | 62.5 | 0.71 | < 0.01 | 88.5 |
| 15 | 81.3 | 91.6 | 0.56 | < 0.01 | 89.0 |
| 16 | 74.8 | 78.6 | 0.76 | < 0.01 | 89.3 |
| 17 | 71.1 | 71.8 | 0.65 | < 0.01 | 89.5 |
| 18 | 93.0 | 98.4 | 0.56 | < 0.01 | 89.6 |
| 19 | 101.1 | 114.8 | 0.57 | < 0.01 | 89.8 |
| 20 | 84.7 | 91.3 | 0.56 | < 0.01 | 90.1 |
| 21 | 161.9 | 166.7 | 0.54 | < 0.01 | 90.3 |
| 22 | 116.8 | 110.5 | 0.52 | < 0.01 | 90.5 |
| 23 | 101.4 | 110.3 | 0.84 | < 0.01 | 90.9 |
| 24 | 99.3 | 134.0 | 0.66 | < 0.01 | 91.1 |
| 25 | 102.9 | 115.2 | 0.86 | < 0.01 | 91.1 |
| 26 | 87.1 | 93.7 | 0.76 | < 0.01 | 91.5 |
| 27 | 97.6 | 104.3 | 0.69 | < 0.01 | 91.5 |
| 28 | 121.2 | 156.6 | 1.37 | < 0.01 | 92.0 |
| 29 | 133.7 | 154.8 | 0.72 | < 0.01 | 92.1 |
| 30 | 107.7 | 134.4 | 0.82 | < 0.01 | 92.2 |

RSS is flat at 88–92 MB for the whole run, so R-1 fixed DEFECT-8. Container memory in `docker stats` includes the
SQLite page cache and the 549 MB database file, so it reads 190–290 MB. That is page cache, not process RSS.

**Observation, no threshold broken: latency still drifts upward over 30 minutes.** `EXP_LAB` p95 roughly doubles
every 10 minutes: about 20 ms in minutes 1–4, 55–70 ms in minutes 6–14, 85–160 ms in minutes 15–30. Other p95
follows the same curve, peaking at 167 ms in minute 21. tx p95 rises from 0.45 ms to 0.7–1.4 ms. All of these stay
well under §11.3. Server CPU in `docker stats` averages 40 % against the 50 % quota and is at the quota in 18 % of samples, so the
server is not saturated throughout. In round 1 it was pinned at the quota.

The DB grows by about 18 MB per minute, to 549 MB. A likely cause is per-visit work or queries that still scale
with table size. I am not proposing a defect for it, because no threshold is broken. A longer soak (60 min or
more) would show whether p95 levels off or keeps rising toward 300 ms.

### 0.5 Tool fix found during this round (`7f8ce83`)

- **Symptom.** G01's 30-minute soak (`perf/run_soak3`) recorded one non-injected `LIST_ROOMS SocketClosed`, and the
  server logged nothing for it.
- **Diagnosis, checked against the raw data.** The client logs carry no timestamps, so the evidence is by
  elimination:
  - Probes run only on the movers (C, D), and the only closes injected on movers are kicks.
  - `SocketClosed` is raised only when a socket's reader ends while a request is waiting on it.
  - The run has no "unexpected disconnect" entry. So `expect_close` was set when that reader ended, which means the
    close was the injected kick.
  - `kick_relogin` announces the close first, then the REST re-login takes a while under load. A probe that starts
    in that gap takes its mark after the announcement. The 4000 that then arrives during the wait is not excused.
- **Fix.** `_probe` does not probe a socket that is between an injected close and its reconnect, or that is not
  alive. Genuine disconnects are already counted by the reader loop.
- **Scope.** What counts as injected did not change. 1008, 1009 and 1011 on a live socket are still errors, and a
  test covers this.
- **Tests.** Written first; both failed before the fix. The fast suite exit code was 0 (2510 passed, 6 skipped,
  72 deselected).

### 0.6 Defect status after round 2

| Defect | Round 1 | Round 2 |
| --- | --- | --- |
| DEFECT-5: latency, transaction and room-lock targets | FAIL | Closed: every §11.3 row passes. |
| DEFECT-6: full-history reads per visit | Open | Closed. EXP_LAB `join` p95 is 43 ms, against 1401 ms in round 1. Latency still drifts over 30 minutes (§0.4) but stays under the thresholds. |
| DEFECT-7: non-injected errors under overload | 76 / 21 / 656+ | Closed: 0 in all three runs. |
| DEFECT-8: RSS does not plateau | 77 → 212 MB in 30 min, still rising | Closed: flat at 88–92 MB, last-10-minute slope 0.22 MB/min. |

### 0.7 Caveats for round 2

- **Single run each.** Each run was done once, on a shared host, with the client in one Python process. The client
  used about 21 % of a core in AC-40 and 20 % in the soak, on average. Server CPU averaged 38–40 % of its 50 %
  quota across the three runs.
- **Spec flags not in the tool.** §11.4 names `--fake-ai` and `--faults` flags on `tools/loadtest.py`. This tool sets
  the AI mode with the server env var `FEYNRUTA_FAKE_AI`, and the faults are always on. There is no `--faults none`
  yet.
- **Room-lock wait.** The value is p95 of `_TimedLock` waits, which is below 0.01 ms because nothing awaits the DB
  under the lock any more.
- **tx_ms.** Since `279dfb7`, writes run inline on the event loop. `tx_ms` (`transaction()` commits, including the
  wait for the write lock) therefore stays small, and any cost it adds to the loop shows up in the RTT rows instead.
  Those RTT rows pass.
- **Percentile windows.** `/debug/stats` percentiles cover the last 1000 samples, which is why I report the median
  and max of the 10-second windows.

---

The sections below are **round 1**, at `de5908e`, kept as history.

**Round 1 verdict: AC-SYNC-40 FAIL, AC-SYNC-41 FAIL.** All correctness targets passed: no duplicate settlement, no
missing settlement, no stuck group, no dropped report, and `queue_full > 0` under saturation. All latency targets
failed, and so did the transaction and room-lock targets. RSS stayed under 400 MB but did not plateau within 30
minutes. The cause was server CPU at 0.5 vCPU, not SQLite durability (see Profiling). The defects are DEFECT-5 to
DEFECT-8 below.

## 1. Setup

| Item | §11.1 asks | Used |
| --- | --- | --- |
| Server isolation | Docker `--cpus 0.5 --memory 512m` | Docker, `--cpus 0.5 --memory 512m`. `docker inspect` shows `NanoCpus=500000000 Memory=536870912`. The Docker daemon was not running on this host, so I started `dockerd` by hand (cgroupfs driver, cgroup v1). I did **not** need the `systemd-run` or `taskset` fallback. |
| Image | product image | The product `Dockerfile` content, built as `feynruta-server:qa-load`. One build-only difference: the host CA bundle is copied in for `pip install` (a TLS proxy) and deleted in the same layer. `tools/loadserver.py` is bind-mounted read-only at `/app/tools/loadserver.py`; the image itself has no `tools/`. |
| Server command | product server | `uvicorn tools.loadserver:app --factory --ws-max-size 65536` with `FEYNRUTA_LOADTEST_SEAM=1`, `FEYNRUTA_LOADTEST_TOKEN`, `FEYNRUTA_STATS_TOKEN`, `FEYNRUTA_FAKE_AI`. The app is the unmodified `create_app(get_settings())`, so `PRODUCTION_LIMITS` apply. Only the REST login and registration limits are set to 0 by env: 200 clients log in from one IP, and the kick fault logs in again. The WS rate limit (30/s) and the session action cap (20/s) stay at their production values. |
| Clients | separate from the server | One host Python process (`tools/loadtest.py`), not in the container. It used 135–150 CPU-seconds per 11-minute run. The host has spare cores, so the client is not the bottleneck: the server container sat at 49–50 % CPU, its quota, for the whole run. |
| Scale | 50 rooms × 4 = 200 connections | 50 rooms × 4. In each room, A and B run the group lab over and over. C and D move at 10 Hz, send `LIST_ROOMS` every 2 s and `EXP_CHAT` every 6 s. |
| Duration | 1 min warm-up + 10 min | 60 s warm-up (not counted) + 600 s. Plus one soak: 60 s + 1800 s, AI off. |
| AI modes | off / fast 50 ms / timeout / saturate | AC-40: `off` (`settings.ai = "off"`). AC-41: `saturate`, a backend whose calls never return, so every slot is held until the AIRunner timeout. `fast` (50 ms) and `timeout` (120 s delay) exist in the launcher but were not run for 10 min, because §11.3 sets thresholds only for off and saturate. |

### Faults (§11.2), all injected by the client

| Fault | §11.2 rate | Implementation | Expected reply |
| --- | --- | --- | --- |
| Same `action_id`, same payload | 5 % | Resend the lab action immediately | The same RESULT (idempotent) |
| Same `action_id`, changed payload | 1 % | Resend a move with another slot | `INVALID_MESSAGE` |
| Stale `rev` | 3 % | Move with `rev + 7` | `STALE_REVISION` |
| Disconnect and reconnect | per group every 2 min | During operate, the holder's socket drops. The partner takes the tool (LAB L11). The holder reconnects after 2 s and re-enters. | Close is counted as injected |
| REST re-login (kick) | every 5 min site-wide | A random mover logs in again over REST | Old socket closes with 4000, then the client reconnects |

Errors that were not injected count against the "0 non-injected errors or disconnects" target.

### Why a launcher seam and not `--inproc` or a seeded DB

The lab needs a group on an extension island past the boss gates. Playing through two bosses per round would put
non-§11 traffic into every measurement. A seeded DB is not enough, because the gates are room state (`game.opened`),
not saved state. So `tools/loadserver.py` adds `POST /_loadtest/open_gates`, which sets
`opened |= {z0-boss, z1-boss}` under the room lock, and `GET /_loadtest/state` (RSS, rooms, active labs, AI calls).
Production cannot turn it on:

- Production runs `backend.main:app`. Nothing in `backend/` or `shared/` imports `tools`. The Dockerfile copies
  only `backend/`, `shared/` and `content/`, and its CMD is `backend.main:app`. No env var or config value of the
  product app adds these routes.
- The launcher itself refuses to build the app (`SystemExit`) unless `FEYNRUTA_LOADTEST_SEAM` is exactly `1` and
  `FEYNRUTA_LOADTEST_TOKEN` has at least 16 characters. Every seam endpoint needs `Authorization: Bearer <token>`,
  compared in constant time.
- `backend/tests/test_flow_loadseam.py` proves this. The launcher refuses without the flag, with `true`, with a short
  token, and with a bad AI or SQLite mode. The production app has no `/_loadtest` routes and returns 404 for them
  even with the flag and token in the environment. `backend/` and `shared/` never import `tools`. The Dockerfile
  never copies `tools`, and its CMD is the product app. The seam returns 401 without the token. Ran 3× green.

## 2. Results (10 min measured, 50 rooms × 4, Docker 0.5 vCPU / 512 MB)

`/debug/stats` keeps only the last 1000 samples, so tx and lock-wait p95 come from one stats poll every 10 s. I
report the median and the max of those window p95 values after warm-up.

| Metric | AC-40 (AI off) | AC-41 (FakeAI saturate) |
| --- | --- | --- |
| Groups run / finished by clients / stuck at end | 868 / 868 / 0 | 1012 / 1012 / 0 |
| `EXP_LAB` RTT p50 / p95 / p99 (n) | 318.6 / **916.1** / **1384.2** ms (12 656) | 300.6 / **811.3** / **1199.9** ms (14 750) |
| Other messages (`LIST_ROOMS`, `EXP_CHAT`, per-round `CREATE_ROOM`/`JOIN_ROOM`/`LEAVE_ROOM`) RTT p50 / p95 / p99 (n) | 4 428 / **16 868** / 20 885 ms (31 667) | 3 043 / **12 747** / 16 057 ms (35 478) |
| `EXP_LAB` p95 by action | join 1401, take 1149, start/evidence 898, leave 889, transfer 850, predict 845, observe 792, move 767 ms | join 1450, take 1032, start 811, leave 789, transfer 767, evidence 718, predict 694, move 617, observe 555 ms |
| Transaction p95 (`tx_ms`), median / max of windows | **191 / 283 ms** | **180 / 197 ms** |
| Room-lock wait p95, median / max of windows | **310 / 1110 ms** | **291 / 801 ms** |
| Duplicate settlements (`--check-db`) | 0 | 0 |
| Missing settlements: locked predicts not settled in finished sessions / unsettled in in-flight sessions | 0 / 0 (1651 locked = 1651 predicted) | 0 / 0 (1917 = 1917) |
| `reports.dropped` / `queued` at end / `storage_retry` | 0 / 0 / 0 | 0 / 0 / 0 |
| `reject_reason` | none | `queue_full` 2369 (79 %), `stale` 631 (21 %) |
| AI queue depth, max running / queued | 0 / 0 | 8 / 24 |
| RSS (process, from `/_loadtest/state`) | 77 → 131 MB, about 5 MB/min, no plateau | 78 → 152 MB, no plateau |
| DB size / growth per 100 groups | 99.4 MB / 11.4 MB | 115.7 MB / 11.4 MB |
| Injected faults | dup 502, changed payload 41, stale rev 104, disconnect 243, kick 2 (close 4000 ×2) | dup 582, changed payload 53, stale rev 144, disconnect 246, kick 2 (close 4000 ×2) |
| Non-injected errors | 76, listed below | 21, listed below |

Non-injected errors in AC-40:

- 12 × `STALE_REVISION` on moves the tool meant as normal. This was a tool bug: with `rev = 0`, `rev - 1` gave
  `0`, so the fault sent a current rev, and the next real move then went stale. Fixed in `1fe7109` (`rev + 7`).
  AC-41 ran with the fix and has none.
- 26 × `RATE_LIMITED` on `LIST_ROOMS` and `EXP_CHAT`.
- 2 × close 1011 (keepalive ping timeout).
- 10 × `ConnectionError`.
- 2 × "room stopped".
- 5 × `JOIN_ROOM` `ALREADY_IN_ROOM`.
- 3 × round timeouts.

Non-injected errors in AC-41:

- 12 × `RATE_LIMITED`.
- 5 × `ALREADY_IN_ROOM`.
- 3 × round timeouts.
- 1 × socket closed.

`RATE_LIMITED` and 1011 are what overload looks like from outside: after a stall, frames queued in the socket
arrive at once, overflow the 30/s bucket, or miss the keepalive pong (DEFECT-5). I have not separated
`ALREADY_IN_ROOM` and the round timeouts from overload. They happen when a client re-joins after a reconnect while
the server has not yet processed its departure.

### Soak (AI off, 60 s + 1800 s)

Same setup, AC-40 traffic, 30 minutes measured. The py-spy GIL profile in §4.3 sampled this server for about 2 minutes, from minute 3 to minute 5, so latency in that window is slightly worse.

| Metric | Soak |
| --- | --- |
| Groups run / finished / stuck | 2411 / 2411 / 0 |
| `EXP_LAB` p50 / p95 / p99 | 396.6 / **1466.7** / **1971.2** ms (n 37 338) |
| Other p50 / p95 / p99 | 2 399 / **13 419** / 18 090 ms (n 99 187) |
| tx p95 windows over time (min 3, 6, 9, 12, 15, 18, 21, 24, 27, 30) | 95, 101, 113, 195, 193, 202, 208, 282, 273, 272 ms (median 198, max 290) |
| Lock-wait p95 windows | median 407, max 1619 ms |
| Duplicate / missing settlements (`--check-db`) | 0 / 0 (4584 locked = 4584 predicted, 0 unsettled in flight) |
| `reports.dropped` / queued at end | 0 / 2 (still in flight at the moment of the poll) |
| RSS (process) | 77 → 100 (2 min) → 138 (10 min) → 171 (18 min) → 200 (28 min) → 212 MB (31 min). Still rising about 4 MB/min at the end, **no plateau**. At this slope it crosses 400 MB after about 75 minutes. |
| Container memory (`docker stats`, includes the SQLite file page cache) | 151 → 222 → 285 → 337 → 387 MB of 512 MB, then 422 MB at the end |
| DB size | 282 MB for 2475 sessions (11.4 MB per 100 groups, the same as the 10-minute runs) |
| Non-injected errors | 386 + 270 `RATE_LIMITED`, 123 `ALREADY_IN_ROOM`, 64 round timeouts, **7 closes with 1008** on authenticated sockets (most likely the WS loop's flood close at `WS_DROP_LIMIT`), 1 × 1011, 1 × `BUSY`, 44 connection errors, 9 "room stopped" |

Latency keeps getting worse over time. `EXP_LAB` p95 is 916 ms over 10 minutes and 1467 ms over 30 minutes, and the
tx p95 nearly triples. This is consistent with DEFECT-6: the per-visit cost grows with each learner's history.
Seven legitimate clients were disconnected with 1008, the anti-flood close. Frames that piled up during a stall
emptied the WS token bucket, and enough drops reached `WS_DROP_LIMIT` (DEFECT-7).

## 3. Verdict per target (§11.3)

| Target | AC-40 | AC-41 |
| --- | --- | --- |
| Other messages RTT p95 < 300 ms | FAIL (16.9 s) | FAIL (12.7 s) |
| `EXP_LAB` RESULT p95 < 500 ms | FAIL (916 ms) | FAIL (811 ms) |
| `EXP_LAB` RESULT p99 < 1 s | FAIL (1.38 s) | FAIL (1.20 s) |
| Transaction p95 < 50 ms | FAIL (191 ms) | FAIL (180 ms) |
| Room-lock wait p95 < 100 ms | FAIL (310 ms) | FAIL (291 ms) |
| 0 non-injected errors or disconnects | FAIL (76, including 2 × 1011) | FAIL (21) |
| 0 duplicate settlements | PASS | PASS |
| 0 missing settlements | PASS | PASS |
| RSS < 400 MB | PASS for 10 min (131 MB). The 30-min soak reaches 212 MB and is still rising (DEFECT-8). | PASS for 10 min (152 MB) |
| FakeAI saturated: other rooms' `EXP_LAB` p95 < 500 ms | n/a | FAIL (811 ms). This is not caused by AI saturation: AC-41 is faster than AC-40. |
| `queue_full > 0` (AC-41) | n/a | PASS (2369) |
| Reported without threshold: DB growth, reject ratios, queue depth | reported | reported |

## 4. Profiling: SQLite, the room lock, or Python CPU?

**Python CPU at 0.5 vCPU is the main cause. SQLite durability is minor. The room lock amplifies it, because
synchronous DB work runs while the room lock is held.**

1. **CPU is saturated.** `docker stats` shows 49–50 % for the whole run in every configuration. The client host had
   spare CPU.
2. **fsync and journal mode are minor.** I ran three short A/B runs (50 rooms, 30 s warm-up + 150 s, AI off). Only
   the storage changed:

   | Storage | `EXP_LAB` p95 | Other p95 | tx p95 (median) | Lock-wait p95 (median) |
   | --- | --- | --- | --- | --- |
   | Disk, rollback journal (product default) | 298 ms | 5.0 s | 83 ms | 176 ms |
   | DB on tmpfs (no real fsync) | 281 ms | 4.0 s | 68 ms | 174 ms |
   | WAL + `synchronous=NORMAL` (seam knob, profiling only) | 279 ms | 3.9 s | 64 ms | 128 ms |

   Removing fsync completely gives about 6 % on `EXP_LAB` p95 and about 20 % on tx p95. Even then, the transaction
   target is still missed after only 3 minutes. Because these runs are short, `EXP_LAB` p95 is still under 500 ms.
   That gap leads to point 4.
3. **Where the CPU goes.** I used py-spy on the server inside the container during a 50-room run.
   - GIL-holding samples (CPU):
     - `Hub._handle` about 61 %.
     - JSON encoding, websocket send and broadcast (`dispatch`/`send`) about 30 %, of which permessage-deflate is
       about 4 %.
     - `_expedition_persist`, `_drain_reports` and `learning.record_report` about 11 %. Inside that, `load_history`
       is 6 % and `build_analysis` 4 %.
     - `_load_learning_ctx` 3 %, `Database.evidence` 3.6 %, `derive_flags` 2 %, `Lobby.list_rooms` 1.9 %.
   - All-thread samples: executor threads spend most of their time waiting on the single `Database` `threading.Lock`
     (`backend/store/db.py` `_run` / `_commit_locked`). `COMMIT` is about 11 %. `tx_ms` is measured before that
     lock is taken, so tx p95 is mostly queueing behind other transactions, not disk.
4. **It gets worse with history.** The 10-minute runs have about three times the p95 of the 3-minute runs. In the
   tx-p95 windows, AC-40 goes 121 ms (minute 1) → about 200 ms (minutes 3–11). `load_history(db, user)` reads
   **all** of the user's evidence on every island join (learning ctx) and on every leave (report). I measured it on
   the AC-40 DB on the host, without a CPU cap: about 24 µs per evidence row, linear. 32 rows take 0.8 ms; 266 rows
   take 6.7 ms. At 0.5 vCPU that is double. Each lab visit adds about 15 rows per learner, so the per-visit cost
   grows without a bound.
5. **The room lock holds DB work.** In `Hub._handle` (`backend/main.py` around lines 1164–1184), the room lock is
   held while `await self.db.log_event(...)` runs for every logged room message, `EXP_CHAT` included. That write
   waits behind the global DB lock. So a chat waits on every transaction on the server, and the whole room waits on
   the chat. The room-lock wait p95 (291–310 ms) is larger than the tx p95 (180–191 ms), and that matches this.
6. **Head-of-line blocking per connection** explains why "other" RTT is seconds while `EXP_LAB` is under 1 s. The
   WS loop (`backend/main.py` around line 1568) runs `await hub.handle(conn, raw)` one message at a time. Each mover
   sends 10 moves per second. Each move takes the room lock and fans out. Once the server falls behind, a mover's
   `LIST_ROOMS` or `EXP_CHAT` waits behind every queued move on the same socket. A/B, which do not stream moves,
   see only the lock and DB queue.
7. **RSS.** The Python heap does not grow. With `tracemalloc` (seam knob), the heap at the end is below the warm-up
   baseline. `MALLOC_ARENA_MAX=2` does not change the slope (76 → 120 MB in 6 min, the same as the default). The
   growth is outside Python objects: allocator fragmentation, SQLite page cache, or per-socket buffers in
   permessage-deflate. The 30-min soak does not plateau (212 MB, about 4 MB/min at the end).

## 5. Defects

These are §11 load targets, measured with Docker and a 10-minute harness. I did not add strict-xfail unit tests for
them: a deterministic unit test cannot measure p95 at 0.5 vCPU. The acceptance check is
`tools/loadtest.py --scenario lab` with the setup in §1. Rerun it after a fix.

### DEFECT-5: AC-SYNC-40/41 latency, transaction and room-lock targets fail at 0.5 vCPU (High)

- Owner: backend-core (`backend/main.py`, `backend/store/db.py`).
- Spec: SYNC §11.3, all five latency and timing rows.
- Repro: §1 setup, `--rooms 50 --warmup 60 --duration 600`.
- Proposed fix, in order of expected gain:
  1. Do not `await` DB writes while holding the room lock. Write `log_event` rows for chat and other non-lab
     messages after the lock is released, or batch them through a queue that one writer flushes in a single
     transaction every 50–100 ms.
  2. Coalesce `EXP_MOVE` per connection before the room lock (latest wins). Better, read moves in a separate path so
     they do not queue ahead of request/response messages on the same socket. `lab_move_coalesce_ms` exists only for
     lab moves.
  3. Group commit: one writer task drains pending `_run` and `_commit_locked` work into one `BEGIN IMMEDIATE …
     COMMIT`, instead of one fsync per call under one `threading.Lock`.
  4. WAL + `synchronous=NORMAL` gives about 20 % on tx p95 (§4.2). This is a secondary change and needs an ADR
     note on durability.
  5. Encode each broadcast frame once and send the same bytes to all recipients. Consider turning off
     permessage-deflate for small frames.

### DEFECT-6: Learning context and report read the learner's full evidence history on every visit (Medium)

- Owner: learning (`backend/learning/analysis.py` `load_history`, `service.record_report`). Also backend-core
  (`Hub._load_learning_ctx`).
- Spec: SYNC §11.3 latency, made worse over time. The learning spec (`expedition-learning.md` lines 133–135) needs
  stats across visits and keeps all deduplicated events. It does not say they must be re-read from scratch on every
  join and leave. **I am reporting this as an ambiguity and have not decided it.**
- Evidence: §4.4. Cost is O(evidence rows per user) per join and per leave, about 24 µs per row on the host and
  about 2× that at 0.5 vCPU.
- Proposed fix: keep incremental per-user and per-concept aggregates (counters for `first`, correction and so on,
  plus the derived-flag state), updated in the same transaction that writes evidence. Or cache `load_history` per
  user and invalidate it on write. Either way, join and leave cost O(1) or O(visit).

### DEFECT-7: Non-injected errors under overload (Medium)

- Owner: backend-core.
- Spec: SYNC §11.3 "0 non-injected errors or disconnects".
- What happens:
  - Legitimate clients get `RATE_LIMITED`: 26 in AC-40, 12 in AC-41, 656 in the soak.
  - Keepalive closes with 1011: 2 in AC-40.
  - In the soak, 7 legitimate clients are disconnected with 1008 by the anti-flood limit (`WS_DROP_LIMIT`).
  - `ALREADY_IN_ROOM` on re-join after a reconnect: 5 in each run, 123 in the soak.
- The first two are side effects of DEFECT-5. Frames buffered during a stall arrive together and hit the 30/s token
  bucket, and pongs are processed late.
- Proposed fix:
  - Fix DEFECT-5 first.
  - Then decide whether the WS bucket should count by arrival time at the kernel, which cannot be done, or allow a
    burst equal to `ws_msgs_per_sec`.
  - Make reconnect-then-join idempotent while the old departure is still pending.
- Re-check after DEFECT-5.

### DEFECT-8: Server RSS grows linearly and does not plateau (Medium)

- Owner: backend-core.
- Spec: SYNC §11.3 "RSS < 400 MB" over a 10-minute run. It passes there. The spec has no soak target, so I record
  this as an observation that needs an owner decision, not as a §11.3 failure.
- Evidence:
  - Process RSS rises about 4–5 MB/min in every run: 77 → 131 MB (10 min) and 77 → 212 MB (30 min). There is no
    plateau. The slope is the same with `MALLOC_ARENA_MAX=2`.
  - The `tracemalloc` heap does not grow, so the growth is not in Python objects.
  - Container memory, which includes the page cache, reached 422 of 512 MB in 31 minutes. Page cache can be
    reclaimed, so this is not the OOM risk on its own, but RSS is.
- Suspects, not yet separated:
  - glibc heap fragmentation from per-message JSON and deflate buffers;
  - the per-connection permessage-deflate zlib state;
  - the SQLite page cache inside the single connection (default `cache_size`, so at most about 2 MB);
  - the per-room state of the closed rooms that each round creates.
- Proposed next step for the owner: run the soak with `PYTHONMALLOC=malloc` plus `jemalloc` or `malloc_trim`, and
  with permessage-deflate turned off. Check `/proc/<pid>/smaps` for anonymous mappings against heap growth. Set a
  soak target (for example 60 minutes < 400 MB) in SYNC §11.

## 6. Caveats

- The host is shared, and the client runs in one Python process. The client used 22 % of one core on average. The
  server was pinned at its quota, so the numbers reflect the server cap.
- The same group cannot do the lab twice on one island. So each round creates a new room and island, and that adds
  `CREATE_ROOM`/`JOIN_ROOM`/`LEAVE_ROOM` traffic that §11.1 does not name. The tool counts those in "other" too.
  They are a small share of the "other" samples; most are the movers' `LIST_ROOMS` and `EXP_CHAT`.
- FakeAI `saturate` holds each call until the AIRunner timeouts (15/20/30 s). `timeout` mode (a 120 s delay) also
  ends at those timeouts, so the two modes put the same load on the server.
- `tx_ms` and `room_lock_wait_ms` are p95 values over the last 1000 samples at each 10 s poll. I report the median
  and max of those windows, not one percentile over the whole run.
- The storage A/B runs (§4.2) are 150 s each and a single run per configuration. They show direction, not exact
  values.

## W4. Flags-on formal round at 4e6c541

### W4.1 Setup

The setup is the same §11.1 setup as round 2 (§0.2 and §1).

- **Image.** Built from the `4e6c541` Dockerfile and tagged `feynruta-server:qa-4e6c541`. As before, the CA bundle is
  used only for pip.
- **Container.** Docker `--cpus 0.5 --memory 512m`. `docker inspect` showed `NanoCpus=500000000` and
  `Memory=536870912` for all three runs.
- **Launcher.** `tools/loadserver.py`, unchanged since W3, with the product flags `--ws-max-size 65536
  --ws-per-message-deflate false`.
- **Flags.** The server env sets `FEYNRUTA_LAB_ROLES=1`, `FEYNRUTA_LAB_CONTINUE_SOLO=1`,
  `FEYNRUTA_STRATEGY_REGISTRY_ENABLED=1` and `FEYNRUTA_CROSS_PACK_RECALL=1`. They were confirmed in the DB:
  `visit_started.detail.features` lists all four.
- **Load.** 50 rooms × 4, with every §11.2 fault on and `--check-db` on.
- **Runs.**
  - AC-40: AI off, 60 s warm-up + 600 s.
  - AC-41: `FEYNRUTA_FAKE_AI=saturate`, 60 s + 600 s.
  - Soak: AI off, 60 s + 1800 s.
- **Timing.** The three runs went one after another, from 05:33 to 06:29 UTC on 2026-12-23. The client was a separate
  host process.
- **Coverage note.** The `lab` scenario drives the P0 action set, so the flags change how groups behave but no draft
  or `continue_solo` traffic is generated. With `lab_roles` on, a holder disconnect hands `sun` to the new operator
  automatically. That is why `take` no longer appears in the per-action table.

### W4.2 Verdict per §11.3 row

| §11.3 row | Threshold | AC-40 (AI off, 600 s) | AC-41 (saturate, 600 s) | Soak (AI off, 1800 s) |
| --- | --- | --- | --- | --- |
| Other messages RTT p95 | < 300 ms | **PASS** 44.1 ms (p50 3.4, p99 67.3; n 57 633) | **PASS** 45.3 ms (p50 3.2, p99 67.1; n 57 478) | **PASS** 74.1 ms (p50 4.2, p99 125.9; n 168 883) |
| `EXP_LAB` RESULT p95 / p99 | < 500 ms / < 1 s | **PASS** 39.4 / 67.4 ms (p50 3.0; n 28 558) | **PASS** 40.3 / 67.6 ms (p50 2.9; n 28 203) | **PASS** 73.5 / 104.7 ms (p50 3.7; n 82 467) |
| Transaction p95 (median / max of 10 s windows) | < 50 ms | **PASS** 0.43 / 0.69 ms | **PASS** 0.41 / 0.56 ms | **PASS** 0.53 / 1.52 ms |
| Room-lock wait p95 (median / max) | < 100 ms | **PASS** < 0.01 / < 0.01 ms | **PASS** < 0.01 / < 0.01 ms | **PASS** < 0.01 / < 0.01 ms |
| Non-injected errors and disconnects | 0 | **PASS** 0 | **PASS** 0 | **PASS** 0 |
| Duplicate settlements | 0 | **PASS** 0 | **PASS** 0 | **PASS** 0 |
| Missing settlements | 0 | **PASS** 0 (3675 locked = 3675 `predicted`) | **PASS** 0 (3622 = 3622) | **PASS** 0 (10 043 = 10 043) |
| RSS | < 400 MB | **PASS** 73 → 98 MB (max 98) | **PASS** 73 → 106 MB (max 106) | **PASS** 73 → 103 MB (max 103) |
| 30-min RSS: whole run < 400 MB, last 10 min < 1 MB/min | | n/a | n/a | **PASS**: max 103 MB; last 10 min +2.6 MB, fitted slope 0.18 MB/min |
| FakeAI saturated: other rooms' `EXP_LAB` p95 | < 500 ms | n/a | **PASS** 40.3 ms | n/a |
| `queue_full > 0` (AC-SYNC-41) | > 0 | n/a | **PASS** 2637 | n/a |
| Reported without threshold | | DB 213.6 MB for 1931 groups; `reject_reason` none | DB 211.2 MB for 1911 groups; `reject_reason` `queue_full` 2637, `stale` 901; AI queue max 8 running / 24 queued; 608 AI calls | DB 583.1 MB for 5280 groups; `reject_reason` none |

Other numbers from the same runs:

| Item | AC-40 | AC-41 | Soak |
| --- | --- | --- | --- |
| Groups run / finished by clients / stuck at end | 1931 / 1931 / 0 | 1911 / 1911 / 0 | 5280 / 5280 / 0 |
| `reports.dropped` / `storage_retry` / events dropped | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Injected: same-payload dup / changed payload / stale rev / disconnect / kick (close 4000) | 1157 / 87 / 284 / 254 / 2 (2) | 1170 / 71 / 255 / 254 / 2 (2) | 3275 / 204 / 667 / 712 / 6 (6) |
| `EXP_LAB` p95 by action (ms) | leave 45.5, observe 40.6, predict 40.0, evidence 38.0, move 33.9, transfer 33.2, start 31.3, join 22.8 | leave 48.5, observe 43.9, evidence 39.6, predict 38.5, move 34.8, transfer 31.0, start 28.1, join 23.8 | move 77.6, join 75.8, start 74.7, predict 72.6, observe 71.1, evidence 70.4, leave 69.6, transfer 69.0 |
| Server ERROR / CRITICAL / Traceback lines | 0 | 0 | 0 |
| Client CPU | 129.6 s | 126.4 s | 353.7 s |

In the soak, server CPU in `docker stats` averaged 38.7 % against the 50 % quota, and was at the quota in 16 % of
samples. Container memory at the end was 304 MiB of 512 MiB, which includes the page cache of the SQLite file.

### W4.3 Latency drift (watch item from round 2)

| Soak minute | 1–5 | 6–10 | 11–15 | 16–20 | 21–25 | 26–30 |
| --- | --- | --- | --- | --- | --- | --- |
| `EXP_LAB` p95, mean of the minutes (ms) | 26.0 | 42.6 | 60.5 | 70.2 | 88.2 | 93.9 |
| Other p95, mean of the minutes (ms) | 31.5 | 47.5 | 60.6 | 71.0 | 89.4 | 98.3 |
| tx p95 at minute end (ms) | 0.38–0.42 | 0.41–0.51 | 0.45–0.70 | 0.47–1.34 | 0.53–0.97 | 0.64–1.06 |
| RSS (MB) | 94.6–97.2 | 98.0–98.1 | 98.2–98.7 | 98.9–100.5 | 100.6–101.6 | 101.7–103.1 |

- **The drift is still there.** It has the same shape as round 2: from about 20 ms to about 100 ms over 30 minutes,
  nearly linear. The final p95 is lower than round 2's (73.5 ms against 85.3 ms).
- **It is not the transaction or the room lock.** tx p95 stays below 1.6 ms and lock wait below 0.01 ms throughout.
  RSS rises only 9 MB.
- **What does grow is the database.** It reaches 583 MB, which is 10.4 MB per 100 groups. The most likely cause is
  per-request work that scales with stored history outside the transaction timer: report or learning reads, or the
  event writer's batches. I did not profile it this round.
- **Headroom.** The drift is about 2.6 ms per minute against a 500 ms threshold, so it would reach the threshold only
  after roughly 3 hours of continuous 50 × 4 load on one DB file.
- **Status: still a watch item.** No threshold was broken. Recommendation: a 2-hour soak with per-request profiling
  before any capacity claim beyond 30 minutes.

## W5. Latency drift: cause (qa-w5-drift, images 762c0c8 and ffe0210)

### W5.1 Method

- Each run: 50 rooms × 4, flags on, faults all, FakeAI off, Docker `--cpus 0.5 --memory 512m`, 30 s warm-up + 210 s
  measured. Every run held `suite.lock`; runs from 09:45–10:20 UTC are discarded (coordinator), and so are runs
  where other load was visible (noted below).
- New client instrument: `client_loop_lag` (how late a 50 ms tick wakes in the load client;
  `tools/loadtest.py loop_lag_probe`). Docker cgroup v1 `cpu.stat` sampled every 10 s (`nr_throttled`).
- Profile: `py-spy record --nonblocking -r 50 -d 90` on the container's uvicorn PID, main thread only
  (thread-pool workers were idle in every profile).
- Large DB = the 583 MB W4 soak file (users `w4soak*`, 105–117 earlier session reports each, about 2 000 evidence
  rows each).

### W5.2 Results

| Run | Image | DB at start | Users | EXP_LAB p50 / p95 (ms) | Groups | `Database.reports` share of main thread |
| --- | --- | --- | --- | --- | --- | --- |
| P0 | ffe0210 | empty | new | 8.5 / 102 | 676 | 0.3% |
| G1 | ffe0210 | empty | new | 9.6 / 96 | 694 | – |
| H0 | 4e6c541 | empty | new | 12.7 / 97 | 708 | – |
| P2 | ffe0210 | 583 MB | **new** | 36 / 168 | 674 | 0.6% |
| **P1** | ffe0210 | 583 MB | **w4soak (≈110 reports each)** | **245 / 473** | 496 | **17.2%** |
| **P3** | ffe0210 | 583 MB, `session_results` emptied | w4soak (same evidence) | **15.5 / 100** | – | 0.5% |
| G3 | ffe0210 | aged process (≈1 400 sessions run), empty DB | new | 22 / 108 | 670 | – |
| A1→A4 | 762c0c8 | same process, same users, 4 back-to-back segments | w5a | p95 120 → 138 → 277 → 304 | 685 → 572 | – |

- Client loop lag p95 was 1.2–2.4 ms in every run. **The load client is ruled out.**
- The server sat at its CPU quota in every run (docker CPU 43–48% of one core, throttled in 66–95% of CFS periods),
  so latency is queueing behind a saturated event loop. The throttle fraction tracks per-request CPU cost. It is
  the amplifier, not the cause.
- **DB size alone is ruled out**: P3 (583 MB, same evidence history, no stored reports) equals the empty-DB runs.
  P2's higher p95 comes from its new users accumulating reports during the run.
- **Process age is ruled out at ffe0210**: G3 (aged process, new users) ≈ G1. D at 762c0c8 (aged, 400 users
  through a 256-entry LRU) was higher at 268 ms and has no profile. It is noted, not explained.
- **The cause is the number of earlier session reports per user.** P1 against P3 differs only in `session_results`
  and moves p95 from 100 to 473 ms. The A1→A4 series shows the same growth inside one process as reports accumulate.
- Image baseline: H0 (4e6c541) ≈ P0/G1 (ffe0210), so W5 added no baseline cost. The W4 soak's 26 ms first block is
  not reproduced with this harness: every short run starts at about 90–100 ms. That is a caveat on the absolute
  numbers, not on the cause.

### W5.3 Responsible code

`Hub._write_report` (backend/main.py:846) → `learning.service.record_report` → `_read_state`
(backend/learning/service.py:93) → `Database.reports(user)` (backend/store/db.py:1162). On every session end, this
path reads and unpacks (zlib + JSON) **every** stored report of the user, then folds them in `_stats_from` for the
badge rules. `Database._read` runs on the event loop when the read lock is free, so the whole loop stalls. That is
why EXP_LAB and every other message rise together, while tx time and lock wait stay flat: the read is neither a
transaction nor under the room lock.

Microbenchmark (host CPU, a copy of the soak DB, `bench.py`): unpack plus `_stats_from` costs 0.07 ms at 1 report,
4.1 ms at 50 and 8.4 ms at 117. It is linear, at about 0.07 ms per report, and roughly doubles at 0.5 vCPU. At
about 170 sessions × 4 reports per minute and about 100 reports per user, that is about 5.4 CPU-s per minute, which
is about 18% of the 0.5-vCPU quota. That matches the 17% in the P1 profile. In the W4 soak, reports per user grew
from 0 to about 106 over 30 minutes, which produced the linear drift.

Secondary: the first landing of a user with a large evidence history loads it once (`LearningHistory.handle` →
`Database.evidence`, 7.7% of the P1 profile at start). This is one-time per process while users fit the 256-entry
LRU (DEFECT-6 family).

### W5.4 Proposed fix (owner: learning; backend-core for the storage)

Keep the badge statistics incrementally instead of re-reading history. For example, add a per-user running-stats
row with the `counts` sums, `three_star_sessions`, `daily_days` and the calibration and flag lists, or only the
aggregates `badge_rules` needs. Update it in the same transaction that inserts the `session_results` row. Then
`record_report` reads one row. Until then, a cheaper stopgap is to do the read in `asyncio.to_thread`. That keeps
it off the event loop but still costs CPU. Acceptance: P1 against P3 within noise, and a 30-minute soak with a flat
p95.

### W5.5 Extended W4 traffic (`--w4-traffic`, ffe0210, empty DB)

| Run | draft / draft_view | continue_solo | role_yield | EXP_GUIDE mode / help | follow-up | Errors | Duplicate / missing settlements |
| --- | --- | --- | --- | --- | --- | --- | --- |
| W4b | 532 / 503 | 104 | 92 | 4 644 / 127 | 0 | **0** | **0 / 0** (1 259 locked predicts = 1 259 rows) |

- W4b's host load reached 9.6 in one sample, so its latency is not used. Its correctness counts stand.
- `EXP_GUIDE help` without a hint card answers `INVALID_MESSAGE "no such item left"` (`lab_hint`). That is in spec:
  w4-companion §3 says "沒有提示卷時照現行回錯誤". The client counts it as expected (127 of 127). The first run (W4) had
  recorded them as errors before that client fix.
- **Coverage gap:** no follow-up card (`result.followup`) was offered in about 1 300 completed labs, so the EXP_TALK
  stage=followup path is wired in the client but was never exercised under load.

### W5.6 Re-measure on the fix (integration 6d6fdb5)

All runs: Docker `--cpus 0.5 --memory 512m`, 50 rooms × 4 players, under suite.lock. P runs are 30 s warm-up + 210 s
on copies of the soak DB. M runs are 30 + 150 s in one aging process (`new`, then `reuse`). EXP_LAB latency is in ms.

| Run | Image | DB / users | p50 | p95 | p99 | Main thread |
| --- | --- | --- | --- | --- | --- | --- |
| P1 before (ffe0210) | ffe0210 | soak DB, old users (~110 reports each) | 245 | 473 | — | `Database.reports` 17.2 % |
| P3 before (ffe0210) | ffe0210 | session_results emptied | 15.5 | 100 | — | 0.5 % |
| R1a | 6d6fdb5 | soak DB, old users, first session end per user included | 27 | 124 | 192 | `Database.reports` 0 %, `record_report` 0.8 % |
| R1b | 6d6fdb5 | same | 10 | 99 | 167 | — |
| R3a | 6d6fdb5 | session_results emptied | 29 | 114 | 189 | `record_report` 0.7 % |
| R3b | 6d6fdb5 | same | 67 | 173 | 220 | — |
| L1 / L2 / L3 before (ffe0210) | ffe0210 | aging process: old users → new users → old again | — | 213 / 198 / 264 | — | — |
| M1 / M2 / M3 | 6d6fdb5 | the same aging sequence | 11 / 17 / 9 | 87 / 110 / 85 | 124 / 192 / 106 | — |

- P1 ≈ P3 on the fix, inside run-to-run spread, so the drift is gone. There were no EXP_CHAT:BUSY errors and no
  multi-second stall: other-p99 ≤ 205 ms.
  - At e22dc1c, F1 had shown p99 915 ms and a 4 s minute. That did not reproduce at 6d6fdb5.
- The aggregate rebuild (`report_page_sync`) runs only in worker threads: about 1 100 samples in R1a, 15 in R3a.
  - Host load rose to 4–5 in the R1 runs, with no foreign pytest running. Throttled threads inside the container
    count toward load.
- The aging that grew within L1 (p95 125 → 270 ms per minute) is gone in M1–M3. Run D (268 ms, 400 users through
  the 256-entry LRU, 762c0c8) fits the same cause: reports piling up per user. **Run D is closed** as explained by
  W5.3.
- Other runs at e22dc1c: F3 (P3) p95 68; F4 (new users) 133; F0 (empty DB) 102.

### W5.7 Follow-up cards and the G08 boss traffic

- **Follow-ups were missing (W4b) because of the traffic, not a defect.** W4b landed `fresh: true` every round.
  - The probe outranks the follow-up (X-1 `game.ask_slot`) and is shown once per learner (`eai.probes_seen`).
    `fresh: true` clears `probes_seen`.
  - With rounds alternating fresh (9e243e8), follow-ups occur:
    - W4c (ffe0210): 349 answers + 165 skips.
    - W4d (6d6fdb5): 383 + 204, 0 errors, 0 / 0 duplicate / missing settlements, p95 100 ms.
- **`--g08-traffic`** (2bf4a55 … 397b166): after each lab the room fights the zone-3 boss. In a talk round every
  player picks compose, free, skip, no choice (timeout) or a reconnect before choosing. Choices and answers are
  resent while the round is open and must get ALREADY_SUBMITTED (ruling a).
  - Seams `boss_ready` and `boss_state` live in tools/loadserver.py.
  - Server: 8a2f600 with all W4/W5/G08 flags on, `boss_mode_timeout_s=4` and grace 1 s to keep rounds short.
    Packs dir: the seasons pack with approved test compose blocks. The shipped pack is `pending`, so it has no
    talk rounds (§G.2).

| Run | Boss battles | compose / free / skip / timeout / reconnect | Resends refused as expected | Errors | Duplicate answered / unanswered | Missing | EXP_LAB p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G2 | 268 (+245 kept islands) | 262 / 272 / 107 / 83 / 48 | 245 answer + 129 choice | 3 × resend WRONG_STEP (client race, fixed 5ff16bb) | 0 / 0 | 0 (534 / 190 = DB) | 265 |
| G3 | 276 | 275 / 313 / 128 / 103 / 67 | 245 + 142 | 1 late choice, 2 TOO_FAR, 1 seam keep-alive (client races, fixed 397b166) | 0 / 0 | 0 (DB had the one late-choice timeout: 232 vs 231) | 221 |
| G4 | 281 (+244) | 275 / 313 / 103 / 109 / 72 | 260 + 141 | **0 G08**; 1 × `EXP_LAB solo move: INVALID_MESSAGE` (W4 path, open) | **0 / 0** | **0** (588 / 212 = DB) | 240 |

- No server defect was found in the G08 traffic. Every refusal matched rulings (a) and (b).
- The p95 of G2–G4 (220–265 ms) is above W4d (100 ms). §W5.8 shows that the host causes this, not the load tool,
  G08 or the product.
- The one W4 `solo move INVALID_MESSAGE` in G4 is a product defect. See §W5.8.

### W5.8 Loose ends: G08 p95 and the solo-move INVALID_MESSAGE

#### G08 p95

`--g08-blind` (8bf16b7, 2719eeb) derives each player's boss round from the EXP_BATTLE and RESULT frames it gets,
with no `boss_state` seam call. Seam calls are now counted.

Setup for all runs:
- 50 rooms, 30 + 210 s, `new` DB, under suite.lock.
- `run3.sh` starts only after the host load is below 1.5 with no pytest running.
- G08 config = all G08 flags plus the compose pack (§W5.7).

| Run | Image | Config / traffic | EXP_LAB p50 / p95 / p99 | Throttled | Notes |
| --- | --- | --- | --- | --- | --- |
| W4d (earlier day) | 6d6fdb5 | W4 flags, W4 traffic | 19 / **100** / 139 | 0.71 | reference |
| X2 | 6d6fdb5 | same as W4d | 110 / **294** / 359 | 0.90 | the W4d image, today |
| X1 / X7 | 1b8f602 | W4 flags, W4 traffic | 84 / 198 / 286; 135 / 286 / 349 | 0.85 / — | X7 under py-spy |
| C2 | c86112e | G08 config, W4 traffic, **no G08** | 93 / 200 / 266 | 0.90 | clean host (load ≤ 1.5) |
| S1 / S2 | c86112e | + G08 traffic, seam | 106 / 213 / 281; 117 / 215 / 281 | 0.93 / 0.94 | about 9 000 seam calls |
| B2 | c86112e | + G08 traffic, blind | 135 / 262 / 299 | 0.96 | 430 battles, 1 695 answers (2.6 × S2) |
| X3 | 1b8f602 | G08 config, no G08 traffic | 155 / 298 / 374 | — | |
| X4 | 1b8f602 | + G08 traffic, seam | 171 / 287 / 332 | — | |
| X5 | 1b8f602 | + G08 traffic, blind | 213 / 322 / 388 | — | 386 battles, 1 436 answers |
| X6 | 1b8f602 | G08 config, W4 traffic, py-spy | 197 / 312 / 387 | — | profile |

What the runs show:
- **The host causes it.** The W4d image with the W4d config gave 294 ms today against 100 ms then.
  - The container is throttled in 0.85–0.96 of CFS periods now, against 0.71 in W4d.
  - Run-to-run spread is about ±50 ms even between back-to-back runs.
- **The load tool does not cause it.** In the same window:
  - Control without any G08 traffic: 200 (C2) and 298 (X3).
  - Seam mode: 213 / 215 (S1 / S2) and 287 (X4).
  - Seam polling adds at most about 15 ms.
- Blind mode sends far more boss answers per minute, because there is no polling delay. Its p95 rises with that
  load, as expected on a saturated 0.5 CPU.
- In every seam and blind run (S1, S2, B2, X4, X5):
  - 0 duplicate and 0 missing settlements;
  - client outcomes equal the DB rows;
  - 0 G08 errors.
- B1 is excluded. Its blind client missed the next round carried inside `RESULT.result` (fixed in 2719eeb, with a
  test). It let 447 offers time out unseen, so 691 DB timeouts against 244 planned. That was a client-side gap,
  not a server defect: the server did send the offer.
- B1, B2 and X5 also logged `EXP_LAB draft_view:NOT_YOUR_TURN` twice each, on the W4 path. This is not
  investigated yet.

**Profile (X6 / X7 against R1a at 6d6fdb5).**
- Main-thread busy: 61.8 % (X6) and 60.9 % (X7), against 48.6 % (R1a).
- The distribution is flat and the same in all three:
  - `Hub.handle` / `_handle_lab` / `dispatch` / `send_text` lead.
  - `Database._write` is 7.6 %.
- No new code is hot:
  - `PortMixin._port_card` 0.9 %, the follow-up / evidence paths ≤ 0.4 %, boss / fog frames < 0.4 %;
  - learning: `UserHistory.analysis` 1.5 %, `record_report` 1.2 %.
- The same work simply takes more CPU time on today's host. No product code is named.

#### Solo-move INVALID_MESSAGE (G4): product defect, owner lab-engine

Reproduced in `backend/tests/test_flow_solo_settle.py`, as a strict xfail on both flag sides, with a passing control.

Sequence:
1. amy is locked and goes into her private copy (by `continue_solo`, or by P09 + P24).
2. ben leaves the group lab, or finishes it at noon.
3. amy's revealing move in the copy gets INVALID_MESSAGE "action_id reused", with a fresh action_id, on every
   retry. A real player cannot finish the copy.

Cause:
- ben's leave settles amy's first answer: `<attempt_id>:predicted:1` is present right after it.
- The copy's reveal settles the same attempt again. The guard insert affects no row, so `_commit_ops` raises
  `Duplicate`.
- `Hub._run_action_plan` maps every `Duplicate` to "action_id reused".

Rules:
- w4-lab §2.2: settle once, skipping by `attempt_id`.
- SYNC §4.2: INVALID_MESSAGE only for the same id with another hash. The misleading label is a secondary
  backend-core issue.

The load tool now keeps up to 20 `error_samples`: the sent payload, the reply and the lab snapshots.

### W5.9 draft_view NOT_YOUR_TURN and the first soak attempt (6b9b465)

#### draft_view NOT_YOUR_TURN: legitimate, a load-client mistake

The error appeared in the blind G08 runs only. Sequence from D3's `error_samples`:
1. The viewer, low on HP after boss rounds answered at random, predicted wrong.
2. At the joint reveal the viewer is knocked out by P12 (lab.py `_w_knock`) and leaves `members`.
3. The viewer's draft_view is then refused as from a non-member (`lab_action`).

The reply carries `result.knocked_out`, so a real client is told. The load client now counts
"knocked out at reveal (P12)" and skips draft_view and evidence for that player.
`backend/tests/test_flow_lab_knockout.py` pins the server side.

P12 is specified in specs/expedition-lab.md (lab state table, row P12): after settling as P11, knock out, which releases the encounter, sends the player to the zone entrance with full HP, and removes them from the group.

#### Soak attempt: not a usable verdict, the host is saturated

Setup:
- One suite.lock hold: SREF1 (6d6fdb5, W4) → SOAK (6b9b465, all flags, W4 + G08, 1800 s) → SREF2 (6d6fdb5, W4).
- 50 rooms; aged users (soak_seed.db, w4soak).

| Run | EXP_LAB p95 per minute (ms) | Result |
| --- | --- | --- |
| SREF1 | — | lost: the final `/_loadtest/state` timed out after 60 s; server CPU 50 % to the end |
| SOAK | 388 → 1 608 → 2 695 | all 50 rooms stopped by about minute 6 (keepalive ping timeouts, 198 unexpected disconnects) |
| SREF2 | 490 → 1 525 → 2 130 → 2 704 | 99 unexpected disconnects; also the old solo-move defect, still unfixed on that image |

SOAK details:
- WAL grew to 971 MB while saturated and fell back to 64 MB once traffic stopped.
- Memory peaked at 454 MiB against a 512 MiB limit.
- Correctness held: 0 duplicate and 0 missing settlements, G08 outcomes equal to the DB.
- Shutdown was clean: exit 0, no OOM.

The reference image collapses the same way, so this is the host's capacity today, not the change. The soak needs a
load the reference sustains, or a quieter host.

Not explained: 5 × `EXP_BOSS_MODE:ALREADY_SUBMITTED` during the stall. The client counts this code as expected only
for its own resends.

### W5.10 Host speed, capacity at 25 / 35 rooms, seed effect, late boss choice

#### Host benchmarks (`scratchpad/hostbench`)

| Benchmark | 19:08 | 20:35 | Earlier baseline |
| --- | --- | --- | --- |
| cpu.py, single thread, `--cpus 0.5` (median, 3 containers) | 179 / 187 / 190 ms | 120 / 116 / 117 ms | none saved |
| cpu.py, unlimited | 70 ms | 113 ms | none saved |
| bench.py on the host, ffe0210 code, soak DB copy: `_stats_from`, 117 reports | 13.4 ms | 9.5 ms | 8.4 ms (12-23 15:10) |
| bench.py: `Database.reports`, 117 rows | 16.3 ms | 12.8 ms | 7.0 ms (12-23 15:10) |
| Data volume: fsync of 4 KiB (p50 / p95) | 0.18 / 0.58 ms | 0.12 / 0.25 ms | none saved |
| Data volume: SQLite WAL commit (p50) | 0.03 ms | 0.02 ms | none saved |

What this shows:
- The host's single-thread speed swings about 1.6× within an hour.
- Against the only saved baseline (12-23), it is 1.1–2.3× slower.
- No CPU or I/O benchmark was saved on the W4d day, so "slower than on W4d" can't be proven by a benchmark. The
  same-image re-run (X2: 294 against 100 ms) is the evidence.
- I/O is fast and not the bottleneck.

#### Capacity: W4 traffic, W4 flags, 30 + 270 s

| Run | Image | Rooms | Users | Lab p95 per minute (ms) | p50 / p95 / p99 | CPU | CPU ms per action | Throttled | WAL max | Errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A25 | 6d6fdb5 | 25 | aged | 101, 43, 61, 54, 60 | 5.5 / 68 / 103 | 36 % | 4.17 | 0.37 | 604 MB | 0 |
| B25 | 6b9b465 | 25 | aged | 60, 26, 56, 28, 48 | 4.6 / 45 / 71 | 36 % | 4.04 | 0.32 | 467 MB | 0 |
| F25 | 6b9b465 | 25 | fresh | 34, 39, 58, 33, 52 | 4.7 / 45 / 69 | 34 % | 3.79 | 0.31 | 159 MB | 0 |
| A35 | 6d6fdb5 | 35 | aged | 182, 108, 102, 93, 83 | 20 / 113 / 186 | 48 % | 4.03 | 0.78 | 1 241 MB | 0 |
| B35 | 6b9b465 | 35 | aged | 173, 65, 62, 63, 60 | 6.3 / 97 / 178 | 43 % | 3.44 | 0.57 | 586 MB | 0 |

All five runs had 0 duplicate and 0 missing settlements.

What the runs show:
- **Code cost:** the newer code is not more expensive per action (4.04 / 3.44 ms against 4.17 / 4.03 ms on 6d6fdb5).
  So today's high p95 at 50 rooms comes from host capacity (0.5 CPU on a slower host), not from our code.
- **Stability:** 25 rooms is flat on both images. 35 rooms settles after the first minute, but the reference is near
  saturation (48 % CPU, throttled 0.78).
- **Aged users:**
  - The server starts at about 430 MiB, against 60 MiB with a fresh DB.
  - They cost about 6 % more CPU per action and about 3× the WAL.
- **WAL:** it grows to 159–1 241 MB under continuous writes in every run and falls back to 64 MB only after traffic
  stops. That is a product weakness, and G01 is working on it (g01-w5j).

#### Late boss choice (the 5 ALREADY_SUBMITTED in the soak)

- The choice arrives after the player's own deadline but before the server's timer has written the timeout. The
  server refuses it by the deadline (ruling a); the mode still reads `offered`; then the one timeout row is written.
- Legitimate race, no defect. `test_flow_g08_late_choice.py` pins it.
- What the real client shows: the neutral notice "這一回合的作答方式已經定了。", then the timeout it gets pushed.
- The load client now waits for that timeout and counts the late choice as expected.

#### Soak proposal

- **Load:** 25 rooms, all flags, W4 + G08 traffic, aged users. This is the highest load where the reference stays
  flat today with headroom; G08 traffic adds load on top of the W4-only numbers above.
- **Bracket:** a 25-room 6d6fdb5 reference run before and after.
- **Pass criteria** (added): WAL at or below G01's bound on every 15 s sample, and back to 64 MB or less at the end.
- **The 50-room result is reported separately** (§W5.9): it saturates on both images today.

### W5.11 Startup memory and the 30-minute soak on 357573c

**Startup memory is page cache.** The probe ran with the aged seed (DB file 580 MB) and no traffic. Every second it
read cgroup `memory.stat` and `/proc/<pid>/status`.

| Image | anon (`rss`) | Page cache | cgroup usage | Healthy after |
| --- | --- | --- | --- | --- |
| 6d6fdb5 | 50–51 MiB | 449–454 MiB | 511 MiB (the limit) | — |
| 6b9b465 | 49–52 MiB | 451–456 MiB | 511 MiB | 20 s |
| 357573c | 49–50 MiB | 451 MiB | 511 MiB | 18 s |

- The uvicorn process RssAnon is about 52 MB.
- The roughly 430 MiB seen at start is the DB file, read into the page cache in the first 10 s. It is reclaimable,
  and no run was OOM-killed.
- A larger database is not a start-up OOM risk on this account; its page cache is reclaimed earlier.
- **What reads it:** the start-up `Database.purge`. In py-spy, 1 070 of about 1 300 db.py samples are on the
  `exp_lab_actions` DELETE (db.py:943). The seed holds 75 714 rows, with 84 MB of `result_json`.
- **WAL after start:**
  - On 6b9b465 the purge left a 367 MB WAL right after start. This is the "first WAL sample" in B25 and B35.
  - On 357573c (G01's batched purge) the WAL is 32 MB after start.

**Soak.** Each part held `suite.lock` on its own. The setup:
- 25 rooms, aged users, all flags.
- W4 + G08 traffic.
- 30 minutes on 357573c, with a 270 s 6d6fdb5 reference run before and after.
- anon and the WAL sampled every 10 s; throttling from `cpu.stat`.
- No other load: no pytest samples, host load at most 1.9.

| Run | lab p95 | p95 first 5 min (median) | p95 last 5 full min (median) | anon start → end | WAL max | samples > 64 MiB | Throttled |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SREF1 6d6fdb5 | 38 ms | per minute 59 → 14 | — | → 97 MiB | 553 MiB | 28 / 35 | 0.31 |
| SOAK 357573c | 58 ms | 65 ms | 51 ms | 79 → 112 MiB | 65 MiB | 1 / 188 | 0.43 |
| SREF2 6d6fdb5 | 12 ms | per minute 12 → 14 | — | → 97 MiB | 391 MiB | 20 / 34 | 0.23 |

- **p95 shows no upward drift.** The last minute is partial and left out. Minutes 20–22 dipped to 13–23 ms, in step
  with a quieter host (SREF2 is also far below SREF1). The absolute level is not comparable to the references: the
  soak adds G08 traffic.
- **anon memory:**
  - It climbs to 107 MiB in the first 10 minutes, then holds 110–112 MiB for the last 20 minutes (+2 MiB).
  - It plateaus; there is no steady growth.
  - The W4-only references reach 97 MiB within 5 minutes.
- **WAL:**
  - The maximum is 65 MiB, well under the 4 × 64 MB hard bound.
  - Over the bound: 0 samples. Over 64 MiB: 1 of 188 samples.
  - After the clean stop there is no `-wal` file left.
  - "could not be truncated" warnings: 0 in the full server log.
  - `wal_over_hard` is not exposed over HTTP; the warning is its only outward sign.
- **Correctness:**
  - 0 duplicate and 0 missing settlements.
  - G08 table and client agree with no duplicates or gaps: 2 528 answered, 880 unanswered.
  - BUSY 0, Traceback 0, WARNING/ERROR lines 0.
  - Stop: `docker stop` gives ExitCode 0, OOMKilled false.
- **Errors:** 4 × `EXP_INTERACT boss:TOO_FAR` out of 1 271 boss battles.
  - The same error appeared 2× each in the earlier G08 runs B1 and G3.
  - The load client already retries once after a move. A second miss is most likely its position race after a
    reconnect, not a product defect, but this is not proven: no samples were kept for this error.

### W5.12 TOO_FAR at the boss: a dropped move (defect, lab-engine)

The 4 × `EXP_INTERACT boss: TOO_FAR` in the soak are not caused by the load client.

**Evidence.** The load client now keeps samples: the server position comes from the `/_loadtest/pos` seam, and each
client keeps its recent events. All 4 TF1 cases (50 rooms, W4 + G08) show the same pattern:
1. The client walks, then sends its final position next to the boss.
2. That move reaches `_on_exp_move` 8–32 ms after the previous processed move, which is inside `MOVE_INTERVAL`
   (0.05 s).
3. The move is dropped. x, z and `last_move` keep the earlier walking position, about 15 units away.
4. EXP_INTERACT returns TOO_FAR.
5. The immediate retry move falls in the same window and is dropped too.

There was no reconnect, knock-out or zone change in any of the 4 cases.

**Real client.**
- explore.js sends EXP_MOVE at most every 100 ms while walking, and only when the position changed.
- On Enter it sends one more move, then EXP_INTERACT 80 ms later (client-ui.md §1: "按 Enter 先送一次最新位置再送
  `EXP_INTERACT`").
- If that move lands inside the window, the player standing at the Enter prompt sees "離得太遠了，再走近一點。".
  Other players see the older position. A second Enter works.

**Pin.** `backend/tests/test_flow_move_throttle.py`, 3× green:
- Strict xfail: the latest move arrives 20 ms after the previous one, at distance 2.0, and EXP_INTERACT should
  succeed.
- A passing test pins today's behaviour.

**Ruling** (coordinator): the server always keeps the newest position; the 0.05 s interval limits only the broadcast.
Assigned to lab-engine on g04-w5k.

### W5.13 Formal §11.1 run on 357573c: FAIL (WAL truncation pause)

**Setup.** As §W4.1:
- 50 rooms × 4, W4 traffic, all flags, AI off, faults all, `--check-db`.
- Docker `--cpus 0.5 --memory 512m`, fresh DB, 60 + 600 s.
- The chain was CPU bench → 6d6fdb5 reference (FAR1) → 357573c (FAM) → reference (FAR2) → CPU bench. Each step held
  `suite.lock` on its own, and no other test process ran during it.

**Host.** Fast all through the chain:
- CPU bench at 0.5 CPU: median 113 ms before and 122 ms after.
- Unlimited: 58 → 63 ms.
- `Database.reports`: 8.8 → 10.3 ms. For comparison, the slow day was 179–190 ms and 113 ms (§W5.10).

| §11.3 row | Threshold | FAM (357573c, 600 s) | Result |
| --- | --- | --- | --- |
| Other messages RTT p95 | < 300 ms | 494.5 ms (p50 117.5, p99 978.4; n 65 105) | **FAIL** |
| `EXP_LAB` RESULT p95 / p99 | < 500 ms / < 1 s | 467.2 / 782.5 ms (p50 132.9; n 25 479) | PASS |
| Transaction p95 | < 50 ms | median of 10 s windows 0.76 ms; 27 of 60 measured windows over 50 ms; max 376.87 ms | **FAIL** |
| Room-lock wait p95 | < 100 ms | median 0.003 ms; 23 of 60 windows over 100 ms; max 334.48 ms | **FAIL** |
| Non-injected errors and disconnects | 0 | 0 | PASS |
| Duplicate settlements | 0 | 0 | PASS |
| Missing settlements | 0 | 0 (2 948 locked = 2 948 `predicted`) | PASS |
| RSS | < 400 MB | 75 → 144 MB | PASS |

Other numbers from FAM:
- Groups: 1 556, all finished by clients; DB 173.8 MB.
- CPU 48.4 % of the 0.5 quota; 0.95 of CFS periods throttled.
- `EXP_LAB` p95 by minute: 307, 383, 673, 676, 515, 475, 488, 238, 214, 176 ms.

**References.**

| Run | `EXP_LAB` p95 | tx max | Lock max | Throttled |
| --- | --- | --- | --- | --- |
| FAR1 (6d6fdb5, 50 rooms, 30 + 180 s) | 105.7 ms | 2.04 ms | 0.001 ms | 0.78 |
| FAR2 (6d6fdb5, 50 rooms, 30 + 180 s) | 170.6 ms | 1.68 ms | 0.001 ms | 0.85 |

Neither reference had a tx or lock window over threshold.

**Cause of the tx and lock rows.** Two 50-room, 30 + 180 s runs on 357573c, with the WAL size sampled every 2 s:

| Run | Setup | tx max | Lock max | WAL max | Other p95 | Throttled |
| --- | --- | --- | --- | --- | --- | --- |
| FD2 | defaults, no G08 env | 190.33 ms (5 of 19 windows > 50 ms) | 106.42 ms | 63 MB | 205.5 ms | 0.90 |
| FD1 | `FEYNRUTA_DB_WAL_MAX_MB=100000` (truncation off) | 2.03 ms | 0.001 ms | 405 MB | 190.9 ms | 0.91 |

- G01's bounded WAL truncates whenever the WAL passes 64 MB. At 50 rooms that happens every few tens of seconds.
- `_truncate_wal` holds the write lock during `wal_checkpoint(TRUNCATE)`. At 0.5 CPU that takes about 100–380 ms.
- Transactions and room locks queue behind it, so the window p50 reaches 280 ms.
- Owner: G01 / backend-core, fixing on g01-w5l; G01 writes the red test. `wal_pause_ms` and `wal_truncations` are not
  yet in `/debug/stats`.

**Remaining risk.** Even with truncation off, 50 rooms with W4 traffic runs at about 0.9 of periods throttled. The
other-p95 row may still fail over 10 minutes after the fix; this needs the formal re-run on the fixed hash.

### W5.14 CPU profile on 357573c (truncation off, fast host)

**Setup.**
- Docker `--cpus 0.5 --memory 512m`, fresh DB, faults all, all flags, `FEYNRUTA_DB_WAL_MAX_MB=100000`, 30 + 150 s.
- py-spy ran at 50 Hz for 100 s from t = 50 s. Idle stacks are removed: pool workers waiting for work and the loop in
  epoll.
- Shares are of the remaining "busy" samples. Throttled time also shows up as busy, so absolute costs come from the
  CPU differences between runs, not from sample counts.

| Run | Load | CPU (of 1 core) | Throttled | `EXP_LAB` p95 | Other p95 |
| --- | --- | --- | --- | --- | --- |
| P1 | W4, 50 rooms, movers at 10/s | 47.0 % | 0.89 | 207 ms | 201 ms |
| P2 | W4, 50 rooms, movers at 0.5/s | 32.3 % | 0.41 | 56 ms | 59 ms |
| P3 | W4 + G08 `--g08-blind`, 25 rooms | 34.0 % | 0.43 | 53 ms | 53 ms |
| P4 | W4 + G08 with `boss_state` polling, 25 rooms | 34.6 % | 0.39 | 36 ms | 48 ms |

**By message (P1).**

| Message | Share |
| --- | --- |
| `EXP_LAB` (plan, commit, reply, fan-out) | 28.3 % |
| `EXP_MOVE` handle + broadcast | 14.7 % |
| WS receive, frame parsing, keepalive | 12.8 % |
| Other game messages | 8.8 % |
| `JOIN_ROOM` / `CREATE_ROOM` (tool round churn) | 6.8 % |
| DB background (checkpoint, event writer, reports drain) | 6.3 % |
| `LEAVE_ROOM` | 5.0 % |
| Room timers | 4.5 % |
| `LIST_ROOMS` | 3.7 % |
| HTTP (login, seams, stats) | 2.5 % |
| Other | 6.7 % |

**By concern (P1, inclusive, overlapping).**
- Broadcast fan-out (`Hub.dispatch` / `_deliver`): 18.6 %. Socket send (`Connection.send_text` and below): 17.5 %. Of
  that, uvicorn `WebSocketsSansIOProtocol.send` alone is 12.9 % self time.
- Lab planning copies (`_clone_player` deepcopy): 8.1 %.
- JSON encode: 7.8 %. Each push is already encoded once for all recipients.
- `LearningHistory`: 7.4 %.
- SQLite write path: 6.9 %. Checkpoint: 2.5 %.
- pydantic validation: 5.0 %.
- Logging: 0.1 %.

**Movers by themselves.** 50 rooms × 2 movers = 100 movers (not 200), about 1 000 moves/s, each broadcast to 3
others. Dropping their rate from 10/s to 0.5/s (P1 → P2) has these effects:
- CPU falls from 47.0 % to 32.3 % of a core: 14.7 points, about 29 % of the 0.5 quota. That is about 0.15 ms of CPU
  per move, including receive and the 3 sends.
- Throttling falls from 0.89 to 0.41 of periods. `EXP_LAB` p95 falls from 207 to 56 ms.
- lab-engine changes this path on g04-w5k, so this is the before number.

**G08 (P3, blind).** G08 boss code and its sends take about 7 % of busy samples. With polling (P4), the tool's
`boss_state` HTTP requests (28/s) take about 5 % (HTTP path 5.5 % against 0.5 % blind). The rest is W4 and lab work.

**The three cheapest real savings.**
1. **Coalesce the position fan-out.** Send one per-room positions frame per tick instead of one frame per move per
   recipient. Moves cost about 29 % of the quota, and most of that is per-recipient socket sends. lab-engine, g04-w5k.
2. **Copy only what a lab plan touches.** `_clone_player` deepcopies 17 player fields on every `EXP_LAB` action,
   including the growing `log`, `mistakes` and `events_mem`. That is 8–10 %, and it grows with visit length.
   lab-engine, lab.py.
3. **Cache the `LIST_ROOMS` payload** until the lobby changes: 3.7–6.4 %. backend-core.

The `LearningHistory` fold (7 %) and per-event pydantic validation (5 %) come next.

**Room churn is tool behaviour.** The tool's `JOIN_ROOM` / `LEAVE_ROOM` between rounds costs about 12 %. §11.2 does
not name that churn.

### W5.15 Formal §11.1 run on 0f365e9: FAIL, and its diagnosis (53a4277)

Setup: 50 rooms × 4 players, W4 traffic, all flags (the G env), AI off, all faults, a fresh database, 60 s warm-up plus
600 s measured. The 6d6fdb5 references ran before and after, and the CPU bench at both ends (0.5-CPU median 112.7
before and 104.1 ms after; unlimited 40.2 and 76.9 ms). No outside load was seen during any run.

**The formal condition is F5N, without room churn** (§11.2 describes the cycle without changing islands). F5M keeps
the tool's default churn and is reported next to it.

| §11.3 row | F5N (no churn, formal) | F5M (churn) | R1 / R2 (6d6fdb5) |
| --- | --- | --- | --- |
| other p95 < 300 ms | 192.0 PASS | 151.2 PASS | 106.3 / 81.9 |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 188.2 / 294.2 PASS | 174.6 / 300.5 PASS | 104.9 / 82.6 (p95) |
| tx p95 < 50 ms (max of 10 s windows) | 49.61 PASS | **216.40 FAIL** (8 of 60 windows) | 2.83 / 0.49 |
| lock wait p95 < 100 ms | 0.004 PASS | **180.187 FAIL** (1 window) | 0.001 / 0.001 |
| errors, duplicate, missing | 0 / 0 / 0 PASS | 0 / 0 / 0 PASS | 0 |
| RSS < 400 MB | **411 FAIL** | 142 PASS | 138 / 138 |
| WAL | 44 restarts, 0 truncations, pauses max 66.6 ms (5 windows > 50 ms) | 91 restarts, max 82.9 ms (12 windows) | n/a |
| CPU, throttled, core-ms per request / per request-or-move | 47.5 %, 0.77, 3.38 / 0.422 | 47.9 %, 0.87, 3.02 / 0.428 | 46.7 %, 0.77, 2.82 / 0.396 |

Other checks:
- §2.5 frozen position: 232 + 237 departed players moved while their original group predicted; 0 leaks.
- Final positions: 10450 of 10470 and 10117 of 10160 seen within 0.5 s. The cause is below; none was lost.

F5N stays FAIL as measured until a formal run passes.

**Diagnosis.** These were diagnostic runs: a6af702 (OW1, DG1, DG2) and 53a4277 (DG4–DG6), using the
`/_loadtest/owners` and `FEYNRUTA_LOADTEST_TXLOG` seams.

1. **RSS on a kept island: about 206 KB per round.**
   - Action ledger, about 109 KB per round: a full `deepcopy` of every EXP_LAB RESULT, about 7 KB per entry
     (backend/game/plan.py, called from main.py).
   - LearningHistory, about 79 KB per round: the visit's events are held three times (backend/learning/aggregate.py).
   - Player per-visit lists, about 18 KB per round.

   The ledger and player state are freed when the room ends. LearningHistory stays resident, bounded by the LRU of
   256 users. The per-round cost is constant.

   All shipped and dev packs have exactly one lab activity per island, and a room keeps one island. Per player and
   activity there are at most 3 attempts (the variant cap is per record), so at most about 6–8 group rounds per room.
   The roughly 35 rounds per island of F5N are reachable only through `reset_round`; F5M (a new island every round)
   stays at 142 MB.

   Pack authors: about 1.2 MB per lab activity per room of 4, about 60 MB per activity for 50 rooms on today's code.

2. **Rising EXP_LAB p95.** It rose on 0f365e9 and is flat on a6af702 and 53a4277: DG4 per minute 63–100 ms, and the
   profile shares are the same early and late. The incremental LearningHistory fold removed it.

3. **tx spikes: a write convoy that starts at a WAL restart.**
   - All 43 long chains (3–235 slow writes, up to 2 s) start with a write that arrived while `_finish_wal`'s
     stop-writes held the lock. After that every write takes the thread path until arrivals pause.
   - Time in slow writes with churn: lock wait 34 %, loop resume 31 %, executor wait 22 %, execution 9 %.
   - 91 % of slow writes span a CFS throttle period.
   - Churn doubles the WAL restarts and so the convoys. File: backend/store/db.py `_write`.
   - Separately, gen-2 GC pauses of 0.27–0.99 s run on the loop thread.

4. **Late final positions.** About 35,000 checks with a wait of up to 5 s found 0 missing.
   - Late arrivals (0.5–1.25 s) come in per-room clusters.
   - In DG6, 15 of 16 clusters coincide with bursts of loop stalls (250–860 ms in total) at throttled 0.90; DG4's
     single cluster matches a gen-2 GC.
   - The room's batch timer simply runs late (backend/main.py).

The load client now re-declares `pos_batch_v1` after a reconnect, as client/app.py does in 53a4277 (W5q): per-move
frames fell from about 550 k to about 500.

### W5.16 Formal §11.1 run on 3d5293a: PASS (AI off, all three variants)

The earlier FAIL records (W5.13 on 357573c, W5.15 on 0f365e9) stay as measured. This section covers 3d5293a, which
contains g01-w5r, g03-w5r and the load-tool changes of W5.15 (7f53cf5).

**Image and tools**
- Image `qa-3d5293a` was built from `git archive 3d5293a`. The branch is qa-w5s.
- The txlog seam now calls the product `_write` (7e6707f). Before, it re-implemented the old inline/thread
  logic, which 3d5293a replaced with a FIFO run on the loop (`Database._queued` / `_drain`). It now times only queue
  wait and execution. A test pins that a contended write runs on the loop thread and is logged as `queued`.
- txlog was off in every formal run. The owners seam needed no change for the JSON-text ledger.

**Setup**
- 50 rooms × 4, W4 traffic, all flags (G env), AI off, all faults, a fresh DB, 0.5 CPU / 512 MB.
- 60 s warm-up plus 600 s measured. Each run took suite.lock on its own, one after another, 21:25–22:14 UTC.
- CPU bench at 0.5 CPU: median 95.5 ms before and 93.5 ms after (stop above 150). Unlimited: 44.7 and 42.9 ms.
- No outside load was seen: host load max 1.27, no pytest samples.
- No run was cut off or repeated.
- The host was faster than on the W5.15 day (bench 112.7 / 104.1 then). The references show this: 51 against 106 ms.
  So compare latencies with W5.15 through the references, not directly. The tx and lock changes are structural and
  do not depend on host speed.

| §11.3 row | F6N (no churn, **formal**) | F6M (churn) | F6K (no churn, `--rounds-per-island 8`, additional) | R1 / R2 (6d6fdb5, 30+180 s) |
| --- | --- | --- | --- | --- |
| other p95 < 300 ms | 15.6 PASS | 48.9 PASS | 14.4 PASS | 52.0 / 53.4 |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 10.6 / 30.9 PASS | 48.7 / 72.3 PASS | 10.6 / 40.9 PASS | 51.2 / 71.0; 47.4 / 84.9 |
| tx p95 < 50 ms (median / max of 10 s windows) | 0.47 / 0.58 PASS | 0.39 / 0.49 PASS | 0.43 / 0.50 PASS | 0.38 / 0.49; 0.35 / 0.85 |
| room-lock wait p95 < 100 ms (max of windows) | 0.001 PASS | 0.001 PASS | 0.001 PASS | 0.001 / 0.001 |
| non-injected errors = 0 | 0 PASS | 0 PASS | 0 PASS | 0 / 0 |
| duplicate / missing settlements | 0 / 0 (3678 of 3678) PASS | 0 / 0 (3692) PASS | 0 / 0 (3647) PASS | 0 / 0 |
| RSS < 400 MB | 286 PASS | 158 PASS | 195 PASS | 139 / 138 |
| WAL pause (no threshold) | max 11.4 ms | max 64.8 ms, 2 windows > 50 ms | max 8.1 ms | |
| gen-2 GC pause, /debug/stats `gc` (no threshold) | 2 pauses, max 142 ms | 3 pauses, max 464 ms (p50 228) | 2 pauses, max 118 ms | |
| CPU, throttled, core-ms per request / per request-or-move | 32.3 %, 0.13, 2.25 / 0.287 | 41.8 %, 0.43, 2.48 / 0.363 | 33.4 %, 0.16, 2.28 / 0.295 | 37.4 %, 0.37, 2.20 / 0.313 (R2) |

**F5N's FAIL (W5.15) is now superseded by the PASS of F6N on 3d5293a.**

Other checks:
- Final positions: 0 missing and 0 late in all three runs (11142, 11141 and 11014 checks).
- §2.5 frozen positions: 276 / 276 / 233 departed players moved while their group predicted; no leak.
- Re-declare after reconnect: 249 / 249 / 250 RESULTs.
- F6K finished 210 islands after 8 rounds each.
- Churn no longer breaks tx and lock: 0.49 / 0.001 ms, against 216.40 / 180.187 on 0f365e9 and 192.56 / 200.454 on
  53a4277 (DG5). The write convoy of W5.15 item 3 does not occur.
- RSS: F6N still grows linearly on the kept island, about 21 MB/min (75 → 286 MB). At that slope it would reach
  400 MB at about 15.5 min, outside the §11.3 window. F6K levels off at about 187 MB once islands rotate; F6M levels
  off at 158 MB.
- Not covered by any §11.3 row: gen-2 pauses up to 464 ms under churn (one pause on the loop thread). They did not
  push EXP_LAB p99 over the limit in these runs.

#### RSS per lab activity (owners seam, OW2 and OW3)

These are diagnostic runs, not measurements: 50 rooms, 10 + 360 s, `/_loadtest/owners` every 60 s.
- OW2: kept island, 1031 rounds.
- OW3: `--rounds-per-island 8`, 936 rounds, 103 islands finished.

| Owner | OW2 at 360 s | Per kept-island round (OW2) | W5.15 (53a4277) | Freed when |
| --- | --- | --- | --- | --- |
| Action ledger | 64.3 MB, 15656 entries (4.1 KB each, JSON text) | about 62 KB | about 109 KB (7 KB per entry) | the room leaves the island (OW3: 17.5 → 8.8 MB at the change) and when the room ends |
| LearningHistory (`_win` 17.4, `_prefix` 1.9, `_keys` 2.2, `_sealed` 0.5, other 0.2 MB) | 22.2 MB | about 21 KB | about 79 KB | not on leave; bounded by the LRU of 256 users (20.7 MB resident after all rooms left in OW3) |
| Player per-visit state (`events_mem` 16.2, `log` 1.0, `visit` 0.9 MB) | 18.1 MB | about 18 KB | about 18 KB | the room ends |
| Sum of the above | 104.6 MB | about 101 KB | about 206 KB | |
| RssAnon growth from start | 165 MB | about 160 KB | | Not returned to the OS after the rooms leave (230 MB after 70 s): pymalloc keeps the arenas and reuses them, as F6K's plateau shows |

**For pack authors.** One lab activity is about 6–8 group rounds per room (3 attempts per player; W5.15 item 1).
- Per room of 4, one activity costs about 0.6–0.8 MB of live objects, or 1.0–1.3 MB of RSS (OW2's 160 KB per round).
  Before, it was about 1.2 MB of live objects.
- For 50 rooms on one island, that is 50–65 MB of RSS per activity, or 35–45 MB at F6N's own slope (about 112 KB per
  round: 75 → 286 MB over 37.8 rounds per room).
- Budget from a 75 MB start to 400 MB at 50 rooms: about 40 rounds per room on the conservative OW2 slope, and about
  58 on F6N's.
- **That is 5 lab activities per island safely, and up to about 7 at the measured slope.** Before, it was about 4.
- Unverified: no shipped pack has more than one activity per island, so this is an extrapolation from kept-island
  rounds, not a run of a multi-activity pack.

#### FakeAI modes (step 4)

AI-off passed, so FakeAI ran. The setup is as above (50 × 4, 60 + 600 s, 0.5 CPU / 512 MB, image qa-3d5293a).

**No churn exercises almost no AI.**
- F6As (saturate) and F6Af (fast) ran first on the formal no-churn condition. They made only 35 and 32 AI calls.
- The saturated queue (8 running, 16 queued) emptied after about 110 s and stayed empty.
- Cause: the expedition asks the AI for FOG when an island opens (backend/game/expedition/game.py `_request_fog`)
  and for VERIFY on talk answers. A kept island opens no new island after the start.
- Both runs pass every row; F6As's EXP_LAB p95 is 8.8 ms.
- They do not test AI load, so the AI modes were rerun with churn (F6Ms / F6Mf / F6Mt). Those are the AI verdict.
  This matches how AC-41 was run in round 2 (611 calls).
- Timeout without churn was not run, for the same reason.
- **Ambiguity for the coordinator:** §11.2 puts no churn and §11.1 puts the AI modes in the same formal setup. The two
  do not combine meaningfully today.

| §11.3 row | F6Ms saturate (churn) | F6Mf fast 50 ms (churn) | F6Mt timeout (churn) | F6As / F6Af (no churn, AI idle after 110 s) |
| --- | --- | --- | --- | --- |
| other p95 < 300 ms | 33.1 PASS | 32.6 PASS | 30.1 PASS | 13.4 / 13.7 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 28.7 / 63.7 PASS | 25.5 / 62.8 PASS | 25.2 / 62.7 PASS | 8.8 / 23.1; 9.1 / 23.5 PASS |
| **FakeAI saturated: other rooms' EXP_LAB p95 < 500 ms** | **28.7 PASS** (every room shares the saturated runner, as in AC-41) | n/a | n/a | 8.8 (not saturated) |
| tx p95 < 50 ms (max of windows) | 0.44 PASS | 0.42 PASS | 0.41 PASS | 0.54 / 0.55 PASS |
| lock wait p95 < 100 ms | 0.001 PASS | 0.001 PASS | 0.001 PASS | 0.001 PASS |
| non-injected errors | 0 PASS | 0 PASS | 0 PASS | 0 / 0 PASS |
| duplicate / missing | 0 / 0 (3623) PASS | 0 / 0 (3639) PASS | 0 / 0 (3669) PASS | 0 / 0 PASS |
| RSS < 400 MB | 159 PASS | 160 PASS | 159 PASS | 284 / 284 PASS |
| AI calls; queue max; `reject_reason` (no threshold) | 636; 8 running / 24 queued; `queue_full` 2586, `stale` 950 | 3431; 6 running / 0 queued; `queue_full` 118 | 589; 8 / 24; `queue_full` 2619, `stale` 913 | 35 / 32; `queue_full` 118 |
| gen-2 GC pause max; WAL pause max | 401 ms; 59.6 ms | 381 ms; 8.8 ms | 291 ms; 55.1 ms | 65 / 123 ms |
| CPU, throttled | 41.2 %, 0.35 | 36.9 %, 0.32 | 37.6 %, 0.32 (host load max 1.58) | 29.7 / 30.8 %, 0.11 |

- The `queue_full` 118 in every run comes from the start, when all 50 rooms open their island at once.
- Timeout and saturate put the same load on the server, as W4 noted: both end at the AIRunner timeouts.

#### G08 boss traffic with `--g08-blind` (step 4)

These runs use churn, because `--g08-traffic` refuses `--no-room-churn`. AI is off; the rest of the setup is as above.
Each run had its own lock.

| §11.3 row | F6G50 (50 rooms) | F6G50b (50 rooms, repeat) | F6G40b (40 rooms) |
| --- | --- | --- | --- |
| other p95 < 300 ms | 55.1 PASS | 53.0 PASS | 11.8 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 57.6 / 69.6 PASS | 56.4 / 68.1 PASS | 12.7 / 55.2 PASS |
| tx p95 < 50 ms (max of windows) | 0.37 PASS | 0.37 PASS | 0.36 PASS |
| lock wait p95 < 100 ms | 0.001 PASS | 0.001 PASS | 0.001 PASS |
| non-injected errors = 0 | **1 FAIL** (`g08: boss battle did not finish`) | 0 PASS | 0 PASS |
| duplicate / missing (labs; G08 rows) | 0 / 0; 0 / 0 PASS | 0 / 0; 0 / 0 PASS | 0 / 0; 0 / 0 PASS |
| RSS < 400 MB | 170 PASS | 167 PASS | 155 PASS |
| battles; gen-2 max; WAL max | 1617; 371 ms; 66.3 ms | 1611; 280 ms; 59.2 ms | 1310; 318 ms; 55.4 ms |
| CPU, throttled | 36.0 %, 0.49 | 42.1 %, 0.55 | 32.9 %, 0.27 |

**The F6G50 error is unclassified.**
- One battle of 1617 did not end within the tool's 180 s limit (`BOSS_MAX_S`).
- The tool recorded no sample for this error, and the server log has no warning.
- I cannot say whether the server or the client stalled.
- b6c315b now records, on this error, each client's state and the server's `boss_state` seam. A test pins this.
- The repeat F6G50b ran with that sample in place and did not hit the error. Both results are reported. F6G50 stays
  FAIL as measured.

**G08 room count.**
- 50 rooms passes every latency row in both runs. One run of the two had one unclassified error.
- 40 rooms passes every row.
- The largest count with all §11.3 rows passing in every run is therefore 40. 50 passes all rows in one of two runs.

Step 5 (finding the largest room count, and a 1 CPU / 1 GB run) was not needed for W4: AI-off passes at 50 rooms.

### W5.17 "g08: boss battle did not finish": the cause is the load tool, and G08 at 50 rooms is re-run (4f3461f)

**Short version:** the error came from the load tool. A player kicked after settling its round leaves the battle on
the server. The tool's blind state never learned that and waited out its own 180 s limit. The fixed tool passes G08
at 50 rooms in both formal runs on 4f3461f.

#### Reproduction

All runs use `--g08-blind`, the G env, all faults, and 30 + 600 s. Each run took suite.lock on its own. The script
stops at the first non-injected error and keeps the DB.

| Run | Image / tool | Setup | Battles | "did not finish" | Other non-injected errors |
| --- | --- | --- | --- | --- | --- |
| RP1 | 3d5293a / b6c315b | 0.5 CPU, 50 rooms, kicks every 300 s (as F6G50) | 1559 | 0 | 0 |
| RP2 | 3d5293a / b6c315b + samples | 0.5 CPU, 50 rooms, `--kick-every 10` (61 kicks) | 1488 | **5** | 1 kick 4000 classed as non-injected (tool, fixed below) |
| FX1 | 3d5293a / 06e2c55 (fixed) | same as RP2 (60 kicks) | 1450 | **0** | 1 `JOIN_ROOM ALREADY_IN_ROOM`, 1 `round TimeoutError` (no sample; stress-only, see below) |

**What the five RP2 samples show.** All five have the same pattern:
- In each, exactly one client still reads "in battle". Its round is settled: `free` in VKTW4, `compose` in 48RCK and
  WTYU3, `skip` in S606X and 67TJX.
- Its recent events show `kick_relogin`, then close 4000 and a reopen within 0.1–0.4 s.
- The server's `boss_state` for that player is `in_battle: false`.
- The other three players' last frame is round 9 with `retreat: true`: the battle ended normally.

The events table for VKTW4 gives the timeline (session 10, relative to the battle start):
- +0.28 s: rp2u0093 sends `ready` and `free` for round 4, then `EXP_ANSWER`.
- About +0.4 s: the kick. rp2u0093 sends nothing more.
- +5.0 s and +10.4 s: the other three play rounds 5–8; the battle ends in retreat after round 8.
- +210 s: the session ends `ABANDONED` when the tool gives up.

**Cause.**
- On the server, `ExpeditionGame.on_disconnect` keeps a participant in the battle only for an undecided mode round
  (`boss_keep_on_disconnect`). Anyone else is released at once (`_release` → `_coop_detach`).
- On reconnect, `boss_on_reconnect` sends no `EXP_BATTLE`, because the player no longer has a battle.
- The real client drops its battle on `EXP_WORLD` (client/app.py `_track_battle`; lab-engine checked `buildWorld`).
  The tool's blind state did not, so it kept waiting for a battle it was no longer in.
- **Fix (06e2c55):** `LabClient.boss_world()` resets the battle state on every `EXP_WORLD`. The `EXP_BATTLE` copy that
  follows for a player still kept in the battle restores it.
- Test: `test_blind_state_after_a_reconnect_follows_the_server`, server-backed. It covers a released player (settled,
  out) and a kept player (undecided, back in with `offered`).

**The original F6G50 instance.** Its DB is gone; it was overwritten by later runs, and it has no sample. The
attribution rests on the same error with no other error, 2 kicks in the run, and the battle-duration distribution:
- Over 6117 measured battles (RP2, FX1, F7G50a and F7G50b), the median is about 1 s, p99 about 11 s, and the max 16.3 s.
- That is far below the 180 s limit, so a battle that was legitimately long is ruled out.

**Lab-engine suspect 1 (a solo battle with a "wait" plan).**
- A solo battle has no mode timeout (SPEC-PROTO G08, SPEC-EXP-SYNC §9.4). `test_blind_state_knows_a_solo_battle` shows
  `offered` is still open after 60 s.
- A "wait" plan there never ends the round. The tool now picks `free` instead and counts it (bc6223a).
- `test_solo_battle_never_waits_for_a_timeout_that_does_not_exist` covers this.
- It did not cause F6G50. A battle's roster (`members`) is fixed at the start, and `_boss_multi` reads the roster, so
  a battle that shrinks keeps its deadlines. A battle that starts with fewer players than the room means another
  client's `EXP_INTERACT` gets `BUSY`, and that would have been a second error. F6G50 had only the one error, and none
  of the RP or F7 runs had a solo battle (the counter is 0).

**Second tool fix (06e2c55).** A kick announced before a round took its marks, but landing inside the round, was
classed as non-injected. `round_marks` now counts an announced, still-open injected close in the round.
`test_kick_announced_before_the_round_and_landing_in_it_is_injected` covers it.

**Not explained.** FX1's two errors appeared only at `--kick-every 10`, about 30 times the §11.2 kick rate, and had no
sample. They are unclassified, not investigated, and did not appear in the formal runs.

**Possible spec deviation (owner lab-engine; ruling pending).**
- SPEC-EXP-SYNC §9.4, offline row: an offline participant leaves the battle at grace expiry.
- The server releases an answered participant at once, even when it is back 0.5 s later.
- SPEC-PROTO G08 「重連」 says 「已作答者照現行等待結算」, and the pre-G08 rule released at once, so the two specs read
  differently.
- Pinned as strict xfail: `test_flow_boss_offline_rule.py` (8a679df).

#### G08 at 50 rooms, formal conditions, fixed tool (image qa-4f3461f)

Setup: 50 × 4, W4 + G08 traffic with `--g08-blind`, AI off, all faults (kicks every 300 s), 0.5 CPU / 512 MB, 60 + 600 s.
The bench at 0.5 CPU was 95.0 ms before and 92.8 ms after; no outside load (host load max 1.18).

| §11.3 row | F7G50a | F7G50b |
| --- | --- | --- |
| other p95 < 300 ms | 51.2 PASS | 49.1 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 54.7 / 70.5 PASS | 52.0 / 67.0 PASS |
| tx p95 < 50 ms (max of windows) | 0.39 PASS | 0.37 PASS |
| lock wait p95 < 100 ms | 0.002 PASS | 0.001 PASS |
| non-injected errors = 0 | 0 PASS | 0 PASS |
| duplicate / missing (labs; G08 rows) | 0 / 0 (2995); 0 / 0 PASS | 0 / 0 (3081); 0 / 0 PASS |
| RSS < 400 MB | 169 PASS | 168 PASS |
| battles; duration p50 / p99 / max | 1566; 0.95 / 10.9 / 16.3 s | 1618; 0.85 / 10.8 / 16.0 s |
| gen-2 max; WAL max; CPU, throttled | 325 ms; 54.1 ms; 41.3 %, 0.51 | 261 ms; 58.7 ms; 41.5 %, 0.52 |

F6G50's FAIL stays in W5.16 as measured. Its cause was the tool, and both formal runs with the fixed tool pass.

### W5.18 Kick stress: FX1's `JOIN_ROOM ALREADY_IN_ROOM` and `round TimeoutError` are the tool; nobody gets stuck

**Answer.** All three errors seen under kick stress come from the load tool. A real player kicked (re-login) at that
moment ends up in a state the protocol defines, and the normal client actions get it out. No product defect, so there
is no failing product test. The offline rule ruled in W5.17 (lab-engine g04-w5u) is a separate matter.

**FX1 (kept DB, users fx1u0090–0093).** Both errors are one event.
- Room W01W0 (session 1104) left the island at about 487 s. The new room SA9KO (session 1150) has only 0090–0092.
- fx1u0093 stays in W01W0 until 507.5 s, which is the tool's 20 s wait for EXP_WORLD.
- 0093 was mid-kick when the room left, so `leave_all` skipped its LEAVE_ROOM (it sends only on an open socket).
- The server keeps a kicked player on the island: a kick is a disconnect with grace, and AUTH reconnects it
  (SPEC-EXP-SYNC §6.2; main.py `Hub.kick`, `on_authenticated`).
- Its JOIN_ROOM to SA9KO is therefore refused with ALREADY_IN_ROOM, as specs/protocol.md requires (JOIN_ROOM in another
  room). The tool then waits 20 s for an EXP_WORLD that cannot come, which gives `round TimeoutError`.
- The except handler's LEAVE_ROOM at 507.5 s removes 0093 from W01W0, so the server recovered as soon as the client asked.

**Is a real player stuck?** No. `test_flow_kick_rejoin.py` (passes) does it on the real server:
1. kick by re-login with no LEAVE_ROOM;
2. reconnect: the player is still on the old island (§6.2);
3. JOIN_ROOM to another room → ALREADY_IN_ROOM;
4. LEAVE_ROOM → RESULT, and JOIN_ROOM → OK with EXP_WORLD.

**Tool fix.** Before LEAVE_ROOM (`leave_all`, and the loop's error path), the tool waits up to 15 s for an injected
reconnect still in progress (`back_from_injected_close`). A non-injected close is not waited for. Red then green:
`test_leave_all_waits_for_an_injected_reconnect_before_leaving`.

**Samples added.** For a JOIN_ROOM error and a non-injected round error, the sample records where each member is:
client state, recent events, and the server's view from the new `/_loadtest/room_of` seam (room, connected, grace,
in game). A boss refusal sample (`_boss_sample`) records the state the tool acted on, the reply, the server's boss state,
the reconnect count and the recent frames.

**Reproduction under kick stress** (image qa-4f3461f, 50 × 4, W4 + G08 blind, 0.5 CPU / 512 MB, 30 + 600 s; each run
stops the chain on its first error and keeps its DB):

| run | kick every | kicks | battles | errors |
| --- | --- | --- | --- | --- |
| KX1–KX3 | 10 s | 61 each | 1516 / 1495 / 1528 | 0 |
| KX4 | 10 s | 61 | 1488 | `EXP_ANSWER boss:WRONG_STEP` ×1 (before boss samples) |
| KX5–KX9 | 5 s | 119–121 | 1526 / 1524 / 1522 / 1549 / 1526 | 0 |
| KY1 (leave + stale-state fixes) | 5 s | 121 | 1552 | `EXP_INTERACT boss:BUSY` ×1 |

These runs include the leave fix, so FX1's pair did not recur (11 runs, about 1060 kicks). KX10–KX12 were not run;
the chain was stopped by hand after KX9 to apply the WRONG_STEP fix. KY2 did not run because KY1 stopped the chain.

**KX4 `EXP_ANSWER boss:WRONG_STEP`: tool, stale state.** The boss loop reads every member's state, then acts member by
member. If a member is kicked and reconnects in between, the server may have released it (game.py `on_disconnect`). The
tool then answers from the old state and is refused. A real client resets on EXP_WORLD and would not send it. There is no
sample (the run came before `_boss_sample`), so this is the likely cause rather than a proven one. The test reproduces
exactly this error without the fix: `test_state_read_before_a_reconnect_is_not_acted_on`. Fix: a state read before the
member's last reconnect is dropped and read again (counted as "state stale after a reconnect (re-read)").

**KY1 `EXP_INTERACT boss:BUSY`: tool, member in kick grace at the rally.** Session 783: 0290–0292 started the boss at
325.8 s. 0293 has no event from 323.4 s until its next session at 329.4 s, so it was offline (kicked) when the others
gathered. The rally starts once every *online* member is ready (coop.py `_rally_check`: 「所有在線的人都到了」), so 0293
was not in the battle, and its own EXP_INTERACT got BUSY "a battle is in progress" (coop.py `_boss_interact`). A real
player sees the battle in progress and can fight the boss once it ends, so it is not stuck. The tool now counts this as
expected only if the member had an injected close after the boss step began; otherwise it is still an error
(`test_member_kicked_while_the_rally_filled_is_left_out_not_an_error`). This last fix has not yet run under load.

**Setup kept for the confirmation run after g04-w5u:** `scratchpad/w5/g4f.sh` (bench, F7G50a, F7G50b, bench) and
images qa-4f3461f and the build directory `scratchpad/img4f3`. The new image is built from the merged commit.

Tests: the full load-tool and flow set is 89 passed, 1 xfailed (the offline rule), 3 runs.

### W5.19 Confirmation on 4c90d2a (lab-engine's offline fix W5u): every run passes

**Image and tool.** Image `qa-4c90d2a` was built from `git archive 4c90d2a`. The load tool is the one in 4c90d2a
(W5.18 fixes included). Branch qa-w5t. Each run took `suite.lock` on its own, 05:05–07:59 UTC, in one background chain.
Every run is listed; none was repeated or dropped. CPU bench at 0.5 CPU: 90.9 ms before and 93.2 ms after G08 (stop
above 150). No outside load: host load max 1.71, no pytest samples in any run.

**1. G08 at 50 rooms, formal conditions** (W4 + G08 traffic, `--g08-blind`, AI off, all faults, 0.5 CPU / 512 MB, 60 + 600 s)

| §11.3 row | F8G50a | F8G50b |
| --- | --- | --- |
| other p95 < 300 ms | 17.8 PASS | 27.3 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 20.0 / 57.9 PASS | 30.5 / 60.3 PASS |
| tx p95 < 50 ms (max of windows) | 0.32 PASS | 0.36 PASS |
| lock wait p95 < 100 ms | 0.001 PASS | 0.001 PASS |
| non-injected errors = 0 | 0 PASS | 0 PASS |
| duplicate / missing (labs; G08 rows) | 0 / 0 (3081); 0 / 0 PASS | 0 / 0 (3095); 0 / 0 PASS |
| RSS < 400 MB | 168 PASS | 169 PASS |
| battles; duration p50 / p99 / max | 1608; 0.79 / 10.8 / 15.7 s | 1606; 0.79 / 10.9 / 15.8 s |
| gen-2 max; WAL max; CPU, throttled | 209 ms; 5.3 ms; 34.7 %, 0.35 | 214 ms; 52.5 ms; 37.4 %, 0.40 |

Latencies are below F7G50 (W5.17, about 50 ms). This chain has no reference run next to the G08 runs, so the
difference is not attributed to the product.

**2. Kick stress** (as part 1, 30 + 600 s, `--kick-every 10` and `5`; the chain continued past errors)

| run | kicks | battles | other / EXP_LAB p95 | dup / missing (labs; G08) | RSS max | gen-2 max | WAL max | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KZ10a | 61 | 1505 | 53.2 / 55.4 | 0 / 0; 0 | 164 | 274 | 58.9 | 0 |
| KZ10b | 61 | 1512 | 45.0 / 46.5 | 0 / 0; 0 | 169 | 303 | 70.9 | 0 |
| KZ10c | 61 | 1531 | 35.4 / 39.4 | 0 / 0; 0 | 168 | 221 | 56.9 | 0 |
| KZ5a | 121 | 1525 | 37.6 / 39.2 | 0 / 0; 0 | 167 | 308 | 59.4 | 0 |
| KZ5b | 121 | 1489 | 36.9 / 42.5 | 0 / 0; 0 | 167 | 215 | 54.2 | 0 |
| KZ5c | 121 | 1544 | 24.6 / 28.3 | 0 / 0; 0 | 169 | 188 | 24.6 | 0 |

- Every §11.3 row passes in all six (tx max 0.37 ms, lock 0.002 ms, longest battle 16.1 s).
- There were no errors, so there was nothing to classify.
- The W5.18 stale-state re-read fired once each in KZ10b and KZ5b, with no error.
- The rally BUSY case ("kicked while the rally filled") did not occur in any run, so that fix is still not exercised
  under load. Its unit test passes.

**3. Regression, AI off** (formal §11.1 conditions, 60 + 600 s; references on 6d6fdb5, 30 + 180 s)

| §11.3 row | F8N (no churn, formal) | F8M (churn) | F8R1 / F8R2 |
| --- | --- | --- | --- |
| other p95 < 300 ms | 9.5 PASS | 6.1 PASS | 6.5 / 6.2 |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 5.0 / 9.0 PASS | 5.3 / 19.8 PASS | 5.7 / 16.0; 5.0 / 9.4 |
| tx p95 < 50 ms (max) | 0.39 PASS | 0.32 PASS | 0.35 / 0.26 |
| lock wait p95 < 100 ms | 0.001 PASS | 0.001 PASS | 0.001 / 0.001 |
| non-injected errors = 0 | 0 PASS | 0 PASS | 0 / 0 |
| duplicate / missing settlements | 0 / 0 (3669) PASS | 0 / 0 (3697) PASS | 0 / 0 |
| RSS < 400 MB | 286 PASS | 158 PASS | 138 / 138 |
| gen-2 max; WAL max | 91 ms; 4.5 ms | 103 ms; 6.9 ms | |

- Against its references, F8M runs at 0.96 of the reference p95. F6M on 3d5293a ran at about 0.93 (W5.16). No
  regression.
- The absolute values are low because the host was fast: the references are 6 ms today against 52 ms in W5.16.
- F8N still grows linearly on the kept island (75 → 286 MB), the same as F6N (W5.16).

**4. 30-minute soak** (25 rooms, aged users, all flags, W4 + G08 traffic, 30 + 1800 s; 270 s reference on 6d6fdb5
before and after; same setup as W5.11 on 357573c)

| Run | lab p95 | p95 first / last 5 min (median) | anon start → end (max) | RSS (/debug/stats) | WAL max; > 64 MiB | gen-2 pauses | Throttled |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S8REF1 6d6fdb5 | 3.7 ms | — | 50 → 96 MiB | — | 367 MiB; 18 / 34 | — | 0.06 |
| S8OAK 4c90d2a | 4.1 ms | 4 / 4 ms | 51 → 109 MiB (109) | 84 → 129 MB | 64 MiB; 0 / 186 | 7, max 139 ms | 0.08 |
| S8REF2 6d6fdb5 | 3.9 ms | — | 51 → 97 MiB | — | 368 MiB; 8 / 34 | — | 0.06 |

- **RSS trend.** Per 5 minutes, max: 110, 119, 124, 126, 129, 129 MB. The increase per block falls (+9, +5, +2, +3,
  0), and it is flat for the last 10 minutes. cgroup anon plateaus at 109 MiB, against 110–112 MiB on 357573c.
- **gen-2 pauses.** 7 collections. Pauses p50 19.5 ms and p95 139 ms; one 10 s window over 100 ms (139 ms at minute
  15.6). The others are 69 ms at minute 7.2, 58 ms at 24.6, and 6–12 ms during warm-up. They do not grow over time.
- **Latency.** p95 stays at 3.3–5.2 ms in every minute; there is no drift. The host was fast (references 3.7–3.9 ms,
  against 38 / 12 ms in W5.11), so compare with W5.11 through the references.
- **WAL.** Maximum 64 MiB, under the 4 × 64 MB bound. No "could not be truncated" warnings.
- **Correctness.** 0 duplicate and 0 missing settlements. G08 table and client agree with no gaps (2 518 answered,
  938 unanswered). 1 284 battles. Errors 0; BUSY, Traceback, WARNING and ERROR lines in the server log 0.
- **Stop.** `docker stop` gives ExitCode 0, OOMKilled false.

Tests on 4c90d2a: the load-tool, flow and W5u set passed (107). All 37 test files named in
`docs/plans/acceptance-matrix.md` passed (448).

### W5.20 Regression on f8917ae (W5v boss picks, `items_shown`): every run passes; boss picks measured

**What changed.** FR-EAI-07 now fires (W4-SEC-8 ruling, tier 2 `boss.sure_wrong_new_item`). A boss round builds up
to 12 extra candidates and calls `director_view_for`. Each player keeps `eai_v1.items_shown` (at most 60 ids) in the
save.

**The new path was not measured by the old traffic.** The tool predicted at level 2 only, so no player had an
unresolved confidence-3 wrong first answer. On 4c90d2a, F8G50a had 0 `suggested {source: boss}` rows; every
predicted row had confidence 2. Two smoke runs on f8917ae (10 rooms) still had 0 picks:
- With a share of predicts at level 3, only a player's *first* predict counts (learning `sure_wrong` needs
  `is_first`), and the pack has one lab item.
- A later independent ok `predicted` / `answered` / `revised` resolves the point (`build_director_view`); the
  tool's variant (`transfer`) answered ok in the same lab.

Tool change (qa-w5v): `--sure-wrong-share F`. That share of players predict wrong at level 3 on their first predict,
then keep the misconception (always the wrong choice, no variant). `check_db` reports `boss_picks` by reason_key,
`boss_pick_users` and `predicted_wrong_conf3`. Tests: `test_flow_loadtest_cli.py::test_sure_wrong_share_*`,
`::test_check_db_counts_boss_picks_by_reason`. A third smoke run had 24 picks for 6 users.

**Setup.**
- Image `qa-f8917ae` was built from `git archive f8917ae`; the tool is qa-w5v.
- Flags: W4 flags including `strategy_registry_enabled` (run3.sh), plus the G env.
- Each run took `suite.lock` on its own, 09:38–10:12 UTC: bench, F9R1, F9G50, F9M, F9R2, bench.
- Bench at 0.5 CPU: 91.1 and 92.2 ms. Host load max 1.57, no pytest samples.

| §11.3 row | F9G50 (G08, `--g08-blind`, `--sure-wrong-share 0.25`) | F9M (churn, W4 traffic) | F9R1 / F9R2 (6d6fdb5, 30+180 s) |
| --- | --- | --- | --- |
| other p95 < 300 ms | 34.8 PASS | 12.5 PASS | 10.5 / 8.5 |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 37.3 / 61.8 PASS | 9.5 / 48.0 PASS | 9.2 / 44.7; 7.6 / 38.0 |
| tx p95 < 50 ms (max) | 0.35 PASS | 0.41 PASS | 0.35 / 0.36 |
| lock wait p95 < 100 ms | 0.001 PASS | 0.001 PASS | 0.001 / 0.001 |
| non-injected errors = 0 | 0 PASS | 0 PASS | 0 / 0 |
| duplicate / missing (labs; G08) | 0 / 0 (3015); 0 / 0 PASS | 0 / 0 (3703) PASS | 0 / 0 |
| RSS < 400 MB | 167 PASS | 157 PASS | 137 / 137 |
| gen-2 max; WAL max | 293 ms; 58.0 ms | 256 ms; 42.2 ms | |
| CPU; throttled; core-ms per request | 38.8 %; 0.41; 1.64 | 35.0 %; 0.21; 2.08 | 33.6 %, 1.93 / 32.8 %, 1.92 |

**Boss picks under load (F9G50).**
- 1 579 battles (duration p50 0.86 s, p99 10.8 s, max 15.7 s).
- 21 players had a confidence-3 wrong first predict; all 21 got boss picks.
- 84 `suggested {source: boss}` rows, all `boss.sure_wrong_new_item` (tier 2); no tier 1, as expected with the
  reviewed pack.
- Saves carry on average 15.5 `items_shown` ids.
- F9M has no boss traffic (F6M type), so it has 0 picks by design. It measures the `mark_shown` and save path of the
  other encounters.

**Against the references.**
- F9M's other p95 is 1.32 × its references; F8M on 4c90d2a was 0.96 ×. EXP_LAB p95 is 1.13 ×.
- Core-ms per request relative to the references is 1.08 (F8M: 1.02), so the churn path uses about 6 % more CPU per
  request.
- All values stay far under the thresholds. One run each cannot tell the host from W5v. I have not profiled it.

Tests on f8917ae: the W5v, W4-SEC and AC-EAI-07 files passed (228). The new leak check
`test_flow_w5v_pick_leak.py` passed 3 + 5 times; see `eai-p0-review.md`.

## W6. 50-room rerun on a46dddd (W6-1 boss commit, W6-2 offline wait): §11.3 FAIL; regression W6-P1

**Setup.**
- Image `qa-a46dddd` built from `git archive a46dddd` (W6-1 boss snapshot and commit marker, W6-D1 fix,
  `BossRestoreRefused`). Tool: qa-w6. The container mounts `tools/loadserver.py` from qa-w6; the f8917ae image imports
  it without error.
- Commands as in W5.20: G50 = `--w4-traffic --g08-traffic --g08-blind --sure-wrong-share 0.25`, 50 rooms, 60+600 s,
  G env; M = W4 traffic, G env, 60+600 s; refs = image `qa-6d6fdb5`, empty env, 30+180 s. Thresholds unchanged.
- Each run took `suite.lock` on its own, 08:55–11:02 UTC 2026-12-31: bench, FAR1, FAG50, FAG50b, FAM, FAR2, bench,
  then the same-host control **FCG50** (image `qa-f8917ae`, same G50 command) and two py-spy diagnostics (20 rooms).
  The busy check saw no pytest sample during any run; host load max 1.39–2.4.
- **The host is not the W5 host.** The machine was replaced (dockerd had to be started by hand). Bench at 0.5 CPU:
  121.6 and 120.9 ms (12-26: 91.1 and 92.2); unlimited 69.5 and 69.2 ms (12-26: 41.0), about 1.3–1.7× slower per
  core. On this host even the references run at 0.89–0.91 throttled (12-26: 0.20), and their p95 is 200–253 ms
  (12-26: 9–10 ms). So absolute figures are not comparable with W5.20; only the same-host control is.

| §11.3 row | FAG50 (a46dddd) | FAG50b (a46dddd) | FCG50 control (f8917ae, same host) | FAM (a46dddd, churn) | FAR1 / FAR2 (6d6fdb5) |
| --- | --- | --- | --- | --- | --- |
| other p95 < 300 ms | 1331.7 **FAIL** | 1079.9 **FAIL** | 270.4 PASS | 366.2 **FAIL** | 237.0 / 200.8 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 983.1 / 1192.1 **FAIL** | 900.1 / 1104.8 **FAIL** | 397.7 / 581.6 PASS | 386.6 / 590.3 PASS | 253.3 / 312.5; 207.1 / 286.7 PASS |
| tx p95 < 50 ms (max of windows) | 211.6 **FAIL** | 132.4 **FAIL** | 0.85 PASS | 0.71 PASS | 3.27 / 0.54 PASS |
| room lock wait p95 < 100 ms (max of windows) | 690.7 **FAIL** (median 482) | 697.9 **FAIL** (median 401) | 281.7 **FAIL** (median 0.005) | 313.4 **FAIL** (median 0.003) | 0.001 / 0.001 PASS |
| non-injected errors = 0 | 0 PASS | 0 PASS | 0 PASS | 0 PASS | 0 / 0 PASS |
| duplicate / missing settlements; G08 dup / missing | 0 / 0 (1469); 0 / 0 PASS | 0 / 0 (1551); 0 / 0 PASS | 0 / 0 (2192); 0 / 0 PASS | 0 / 0 (2929) PASS | 0 / 0 PASS |
| RSS < 400 MB | 150 PASS | 147 PASS | 162 PASS | 156 PASS | 138 / 139 PASS |
| server log ERROR / Traceback | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| CPU; throttled; core-ms per replied request | 49.6 %; 1.00; 3.80 | 49.4 %; 0.99; 3.62 | 49.6 %; 0.99; 2.77 | 48.7 %; 0.96; 3.31 | 47.8 %, 0.91, 3.09 / 46.6 %, 0.89, 2.99 |
| battles; replied requests | 773; 78 261 | 814; 81 812 | 1 154; 107 269 | —; 88 245 | |

**Verdict.**
- **G50 on a46dddd: FAIL** on 4 rows (other p95, EXP_LAB p95/p99, tx, lock wait), both runs. The same-host control
  passes the latency and tx rows. So the latency, tx and lock-wait failures are a regression, recorded as **W6-P1**
  (owners lab-engine and backend-core, assigned by the coordinator). Correctness rows all pass: no duplicate or missing
  settlement, no duplicate G08 row, no error.
- The lock-wait row also fails on the control (max of windows 281.7 ms, median 0.005 ms) and on FAM (313.4 / 0.003).
  These are single windows on a host that runs even the references at ~0.9 throttled. For a46dddd it fails in every
  window: median 401–482 ms.
- **FAM: FAIL** on other p95 (366.2 ms) and on lock wait (single window). There is no same-host M control, so I can't
  attribute this to a46dddd. Its CPU per request relative to the references is 1.09 (F9M 1.08 on 12-26), which
  suggests the host rather than W6. The rerun should add an M control.
- The thresholds and the seams are unchanged.

**CPU per request against the same-host references** (mean of FAR1/FAR2 = 3.04 core-ms):

| Run | core-ms / request | relative to refs | 12-26 equivalent |
| --- | --- | --- | --- |
| FAG50, FAG50b (a46dddd) | 3.80, 3.62 | 1.25, 1.19 | — |
| FCG50 (f8917ae) | 2.77 | 0.91 | F9G50 0.85 |
| FAM (a46dddd) | 3.31 | 1.09 | F9M 1.08 |

With boss traffic, a46dddd costs about 34 % more CPU per request than f8917ae on the same host (3.71 / 2.77). It
saturates the 0.5 CPU quota, and the queue then grows. The client did 28 % fewer requests and 31 % fewer battles in
the same 600 s.

**Where the extra CPU goes (py-spy, 20 rooms G08, 30+120 s, not saturated; diagnostic only).**
- Per-request CPU at 20 rooms is 4.07 vs 3.80 core-ms (+7 %). Latency still passes there (other p95 73.7 vs 59.4 ms).
- Inclusive share of all samples:
  - `Hub.handle`: 6.0 % on a46dddd vs 4.1 % on f8917ae.
  - The new code under it: `Hub._boss_commit` 1.9 points, of which `boss_snapshot` plus `_jsonable` 0.8 (a deepcopy
    and a JSON round trip of the battle per transition), and `boss_dirty` → `_boss_scan` → `_boss_fingerprint` 0.6.
  - Also `_boss_due` 0.4, `put_boss_battle` 0.3, and more `json.dumps` / `loads` and `Database._write`.
- `boss_dirty` is a property that rescans and rehashes every battle (`repr()` of the battle and of each member's
  `current`, blake2b) on each read. In process, one read costs 33–54 µs on this host with one battle of 2–4 players.
  A non-move request reads it 3–5 times (`EXP_BOSS_MODE` 5, `EXP_CHAT` 3; moves and idle ticks 0). These are the
  `_boss_due` calls before and after `game.handle`, in `dispatch` and in `_boss_commit`. That is 0.1–0.27 ms per
  request before any snapshot is written, all under the room lock.
- The room lock is held across the boss upsert transaction. That explains lock-wait p95 ≈ 400–480 ms: the tx max
  rises to 132–212 ms when the writer queue backs up.
- Without a fix I can't say which part dominates at 50 rooms. The rerun will show it.

**Rerun when W6-P1 lands.** The script is ready: `scratchpad/w5/rerun_w6p1.sh <image> <prefix>`. It runs bench, ref,
then G50 new, G50 control (f8917ae), G50 new, G50 control, M new, M control, ref, bench. Each run takes the lock on
its own, and the control is interleaved so host drift shows.

### W6.1 Rerun on b3e08e5 (W6-P1 fix): latency, tx and correctness pass; lock wait fails on single windows (the control fails it once too)

**Setup.**
- Image `qa-b3e08e5` built from `git archive b3e08e5`: W6-P1 two-part boss storage, explicit dirty marks and a cheap
  gate, plus the D2/Q2 fixes. Control image `qa-f8917ae`, refs `qa-6d6fdb5`, with the same commands as §W6.
- Script `rerun_w6p1.sh qa-b3e08e5 FB`. Each run took `suite.lock` on its own, 14:36–16:38 UTC 2026-12-31. The order
  was bench, FBR1, then G50 new / control / new / control, then M new / M control, FBR2, bench, then py-spy. The
  coordinator's gate and my test runs interleaved between runs, never during one. The busy check saw no pytest sample
  during any run; host load max 1.33–1.83.
- **Host changed again** (the machine was replaced; I restarted dockerd). Bench at 0.5 CPU: 105.3 before and 101.2
  after (12-26: 91; §W6 host: 121). Unlimited: 80.8 before and 51.1 after. The refs moved during the chain (other p95
  91 → 58 ms, CPU per request 2.68 → 2.48), so I compare only with the interleaved control.

| §11.3 row | FBG50a / FBG50b (b3e08e5) | FBCG50a / FBCG50b (control f8917ae) | FBM (b3e08e5) | FBCM (control) | FBR1 / FBR2 |
| --- | --- | --- | --- | --- | --- |
| other p95 < 300 ms | 146.4 / 182.5 PASS | 108.2 / 113.5 PASS | 93.9 PASS | 74.4 PASS | 91.2 / 58.1 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 171.4/284.8; 217.6/392.5 PASS | 115.6/183.9; 123.1/198.0 PASS | 96.5/145.1 PASS | 78.6/99.8 PASS | PASS |
| tx p95 < 50 ms (max of windows) | 0.68 / 1.07 PASS | 0.59 / 0.58 PASS | 0.58 PASS | 0.55 PASS | 3.90 / 0.49 PASS |
| room lock wait p95 < 100 ms (max of windows) | 128.5 / 186.3 **FAIL**: 3 and 7 of 60 windows over 100; median 0.002 / 0.003 | 0.003 PASS / 121.6 **FAIL**: 0 and 2 of 60 windows over 100 | 88.3 PASS | 0.001 PASS | 0.001 PASS |
| non-injected errors = 0 | 0 PASS | 0 PASS | 0 PASS | 0 PASS | 0 PASS |
| duplicate / missing settlements; G08 dup / missing | 0/0 (2606, 2382); 0/0 PASS | 0/0 (2780, 2735); 0/0 PASS | 0/0 (3585) PASS | 0/0 (3561) PASS | 0/0 PASS |
| RSS < 400 MB | 161 / 160 PASS | 165 / 165 PASS | 158 PASS | 158 PASS | 139 / 137 PASS |
| server log ERROR / Traceback | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| core-ms per replied request; throttled | 2.32, 2.48; 0.94, 0.96 | 2.24, 2.22; 0.92, 0.92 | 2.81; 0.74 | 2.64; 0.62 | 2.68, 2.48; 0.73, 0.51 |
| replied requests; battles | 124 306, 115 783; 1 362, 1 250 | 130 566, 129 202; 1 449, 1 426 | 98 571 | 98 783 | |

**Verdict per row.**
- **Other p95, EXP_LAB p95/p99, tx, errors, duplicate/missing, G08 rows, RSS: PASS** on every b3e08e5 run, G50 and
  M. W6-P1 removed the §W6 failure: other p95 is 146–183 ms against 1 080–1 332 on a46dddd, and lock-wait median is
  0.002 ms against 401–482.
- **Room lock wait: FAIL on b3e08e5 G50**, both runs. Single windows go over 100 ms: 3/60 (max 128) and 7/60 (max
  186). **The control fails this row too** in one of its two runs (FBCG50b: 2/60, max 122) and passes in the other.
  On the §W6 host the control had 20/59 such windows. So this row is not met by the new image or by the previous line
  on these hosts. The new image has more spikes than the control on this host: 10 vs 2 windows over 2 runs each.
- **M (churn, no boss traffic): every row PASS**, including lock wait (max 88.3 ms). The same-host control also passes
  every row. The §W6 FAM failure on other p95 (366 ms) doesn't repeat here: 93.9 against a control of 74.4.

**Against the control.**
- The new image is still slower than f8917ae: other p95 is 1.35 and 1.61× the control in G50, and 1.26× in M.
  EXP_LAB p95 is 1.48 and 1.77× in G50, and 1.23× in M.
- CPU per request: G50 +4 % and +12 % (2.32, 2.48 vs 2.23); M +6 % (2.81 vs 2.64). Battles done in 600 s are 6 % and
  12 % fewer than the paired control.
- On a46dddd, G50 used 34 % more CPU per request. Most of the regression is gone; a smaller one remains. It also
  shows on M, which has no boss battles.

**Profile (py-spy, 20 rooms G08, 30+120 s, diagnostic only).**
- CPU per request: 2.40 vs 2.34 core-ms (+2.6 %; a46dddd was +7 %).
- Inclusive share of all samples:
  - `Hub.handle`: 2.8 % vs 2.2 % (a46dddd 6.0 vs 4.1).
  - `_boss_commit`: 0.6 points (a46dddd 1.9).
  - `boss_dirty`/scan/fingerprint and `boss_snapshot`: 0.1 each (a46dddd 0.6 and 0.8).
- The largest new item is the marking wrapper `_install_boss_marking.handle_w` → `BossSnapshotMixin._boss_around` at
  0.7 %. It wraps every expedition `handle`, which may explain why M, with no boss battles, is also about 6 % above
  the control. That attribution is unconfirmed: I didn't profile M.

**Open.** The lock-wait row stays unmet, by the new image (10 windows) and by the control (2 windows) on this host.
I'm not calling it a pass. The remaining CPU and latency gap to the control is within the other thresholds. It is for
the owners of W6-P1 to decide whether the marking wrapper should cost less.

### W6.2 Capacity at 40 rooms on b3e08e5: every §11.3 row passes, with a thin lock-wait margin

Same host, image, command and thresholds as the G50 runs in §W6.1, with `--rooms 40` (160 players). Order: new
(FCG40a), control f8917ae (FCCG40), new (FCG40b). No pytest sample during any run.

| §11.3 row | FCG40a (b3e08e5) | FCG40b (b3e08e5) | FCCG40 (control) |
| --- | --- | --- | --- |
| other p95 < 300 ms | 91.7 PASS | 97.5 PASS | 101.0 PASS |
| EXP_LAB p95 / p99 < 500 / 1000 ms | 95.5 / 171.3 PASS | 102.4 / 169.0 PASS | 106.2 / 170.6 PASS |
| tx p95 < 50 ms (max of windows) | 0.68 PASS | 0.95 PASS | 0.68 PASS |
| room lock wait p95 < 100 ms (max of windows) | 0.003 PASS | **90.5** PASS | 0.003 PASS |
| errors, duplicate / missing, G08 rows, RSS, log | PASS | PASS | PASS |

- 40 rooms is the largest size measured where every row passes. The margin on lock wait is thin (90.5 of 100 ms in one
  window), and the server still runs at 0.83–0.91 throttled on 0.5 CPU.
- **50 rooms with boss traffic is still a fail** on the lock-wait row (§W6.1). This run doesn't change that verdict.
- Tried and dropped: skipping the marking wrapper in rooms without a battle saves about 2 µs per call, roughly 0.1 %
  of a request. So the wrapper doesn't explain the remaining gap. Its cause is not proven.
