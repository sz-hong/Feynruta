# EAI P0 load acceptance: AC-SYNC-40 / AC-SYNC-41 (SYNC §11)

Branch `qa-load`, based on integration `de5908e`, which includes DEFECT-3/4 and the Hub guard. Reviewer role:
qa-security (W3). I changed no product code. Spec: `specs/expedition-sync.md` §11 (SYNC). Tools:
`tools/loadtest.py --scenario lab` (client), `tools/loadserver.py` (test-only launcher seam). Seam guard test:
`backend/tests/test_flow_loadseam.py`.

**Verdict: AC-SYNC-40 FAIL, AC-SYNC-41 FAIL.** All correctness targets pass: no duplicate settlement, no missing
settlement, no stuck group, no dropped report, and `queue_full > 0` under saturation. All latency targets fail, and
so do the transaction and room-lock targets. RSS stays under 400 MB but does not plateau within 30 minutes. The cause
is server CPU at 0.5 vCPU, not SQLite durability (see Profiling). The defects are DEFECT-5 to DEFECT-8 below.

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
