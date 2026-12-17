# EAI P0 security review: same-island shadow-dial lab

Scope: the island-expedition AI expansion at P0 (extension rooms `exp_ai_v1`, `EXP_LAB` group and solo lab, deferred
settlement, learning reports, REST profile and replay). Branch `qa-w3`, based on `0be8406`. Reviewer role: qa-security
(W3). I fixed no product code. Each defect has a strict-xfail test that turns green when someone fixes it. The remediation status of every finding is in "Remediation status" below. The "Load test" section is
the early in-process picture; the formal §11 verdict is `docs/security/eai-p0-load.md`.

Method: I read `backend/main.py`, `backend/store/db.py`, `backend/config.py`, `shared/protocol.py`,
`backend/game/expedition/{game,lab,coop,world}.py`, `backend/learning/service.py`, `backend/packs/loader.py`,
`backend/ai/fake.py`, the `client/web/js` renderers and the `Dockerfile`. I ran attacks through the real Hub over
WebSockets (FastAPI TestClient, FakeAI, fake clock) and measured the results. Specs used: `specs/expedition-sync.md`
(SYNC), `specs/expedition-lab.md` (LAB), `specs/deployment.md` (資安與防濫用), `specs/protocol.md`.

Severity scale. **High**: one unauthenticated or low-privilege actor can read another learner's data, change
another learner's state, or take the server down with little effort. **Medium**: resource exhaustion, or a
privacy weakness that needs sustained effort, an authenticated account, or an operator-side failure.
**Low**: defence in depth, a missing operational control, or an issue that only matters under future changes.

## Summary

| Severity | Count | Items |
| --- | --- | --- |
| High | 2 | S-9 room timer busy-loops on a real clock after anyone leaves an extension island (DEFECT-3); S-10 batched departures lose each other's removals, so the group gets stuck and a locked first answer is never settled (DEFECT-4) |
| Medium | 3 | S-1 chunked REST body bypasses the 16 KB limit (DEFECT-1); S-2 lab action spam grows the ledger, evidence and events without a per-session cap; S-3 report retry queue is unbounded while storage keeps failing |
| Low | 5 | S-4 `/debug/stats` missing (DEFECT-2); S-5 `events` keeps raw answer text forever; S-6 homoglyph and case-variant usernames; S-7 chat accepts bidi and control characters; S-8 `esc()` does not escape `'` |

## Remediation status (W3 close-out, integration `fe0ab2a`)

Status as of `fe0ab2a`, checked on branch `qa-w3-close`.

- **Fixed** means that the product fix is merged and the named regression tests pass in the fast suite.
  No strict xfail is left in `backend/tests` or `client/tests`.
- **Deferred** means that the item was handed to PM in the W3 rulings (`docs/plans/eai-delivery-plan.md`,
  "延後交 PM").
- Test paths are relative to the repository root.

| Finding | Severity | Status | Fix commit(s) | Regression tests |
| --- | --- | --- | --- | --- |
| S-1 chunked REST body bypasses 16 KB (DEFECT-1) | Medium | **Fixed** | `f25c513` (backend-core) | `backend/tests/test_core_rest_limits.py::test_chunked_body_over_16_kb_gets_413_and_reading_stops`, `::test_chunked_body_under_limit_is_processed`, `::test_content_length_over_limit_still_413_without_reading`; QA repro `backend/tests/test_flow_security.py::test_rest_body_limit_applies_to_chunked_bodies` (strict xfail removed in `f25c513`) |
| S-2 lab `move` spam grows ledger, evidence and events | Medium | **Fixed** as ruled: per-session action cap of 20/s with burst 20, `RATE_LIMITED` before the room lock with nothing written or pushed, and 100 ms `move` coalescing for peers (SYNC §4.3, AC-SYNC-44). The ruling chose a rate cap, not a total per-attempt cap. | Spec `8c3db56`; tests `a946ec3`; fix `ed5d053` (backend-core) | `backend/tests/test_core_action_cap.py::test_ac_sync_44_300_moves_in_one_second_write_at_most_20_ledger_rows`, `::test_rate_limited_action_writes_nothing_pushes_nothing_and_can_be_resent`, `::test_cap_is_per_member_and_refills_on_the_injected_clock`, `::test_moves_within_100ms_are_coalesced_for_peers_and_the_latest_is_sent` |
| S-3 report retry queue unbounded | Medium | **Fixed** as ruled: `report_queue_max` 1000; overflow drops the oldest, logs only ids and counts `reports_dropped`; shutdown flush is bounded to 5 s (SYNC §2.3). | Spec `8c3db56`; fix `0311f75` (backend-core) | `backend/tests/test_core_report_queue.py::test_report_queue_max_defaults_to_1000`, `::test_full_queue_drops_the_oldest_and_logs_only_ids`, `::test_shutdown_flush_is_bounded`, `::test_shutdown_flush_writes_pending_reports` |
| S-4 `/debug/stats` missing (DEFECT-2) | Low | **Fixed** | `ec38130` (backend-core) | `backend/tests/test_core_debug_stats.py::test_debug_stats_is_404_without_a_configured_token`, `::test_debug_stats_requires_the_bearer_token`, `::test_debug_stats_reports_the_spec_metrics`; QA repro `backend/tests/test_flow_security.py::test_debug_stats_endpoint_requires_token_and_reports_metrics` (strict xfail removed in `ec38130`) |
| S-5 `events` keeps raw answer text forever | Low | **Deferred to PM**: retention is an open item in SYNC §2.5. Owner: PM, then backend-core for the purge. It must be decided before real student data is collected (PM Q10). | none | none (no spec clause yet) |
| S-6 homoglyph and case-variant usernames | Low | **Deferred to PM**. Owner: PM, then backend-core. Bidi and control characters in usernames are already stripped by `027ad03`, see S-7. | none (partial: `027ad03`) | partial: `backend/tests/test_core_sanitize.py::test_usernames_are_stripped_on_register_and_login`, `::test_username_of_only_control_characters_is_rejected` |
| S-7 chat accepts bidi and control characters | Low | **Fixed**: bidi overrides and isolates and C0/C1 controls are stripped from `EXP_CHAT` text and usernames before validation; `\n` is kept in chat (deployment.md 登入與註冊). | `027ad03` (backend-core) | `backend/tests/test_core_sanitize.py::test_strip_unsafe_removes_every_listed_code_point`, `::test_chat_text_strips_each_bidi_and_control_character`, `::test_chat_spoof_reordering_is_removed`, `::test_chat_keeps_newline_and_rejects_text_that_becomes_empty` |
| S-8 `esc()` does not escape `'` | Low | **Fixed** | `62d5892` (client) | `client/tests/test_analysis_web.py::test_analysis_web[unit-esc_escapes_single_quote_in_attribute_context]` (case in `client/tests/web/analysis_cases.js`) |
| S-9 room timer busy-loops on a real clock (DEFECT-3) | High | **Fixed** | `90d3258` (lab-engine: stable pending deadline); `646ad03` (backend-core: one clock read per firing, no re-arm of a due deadline) | QA repros `backend/tests/test_flow_lab_timers.py::test_island_departure_flushes_events_without_spinning`, `::test_last_member_leaving_island_closes_and_settles_promptly` (strict xfail removed in `3b1308c`); `backend/tests/test_lab_timers_w3.py::test_sync_8_ticking_clock_departure_flushes_in_one_fire_without_spinning`; `backend/tests/test_core_timer_ticking.py::test_deadline_read_as_now_fires_once_with_a_moving_clock`, `::test_idle_firing_never_rearms_at_or_before_its_read_time` |
| S-10 batched departures lose removals and settlement (DEFECT-4) | High | **Fixed** | `90d3258` (lab-engine: departures folded in order into one timer plan) | QA repro `backend/tests/test_flow_lab_timers.py::test_departures_handled_in_one_timer_firing_still_settle` (strict xfail removed in `3b1308c`); `backend/tests/test_lab_timers_w3.py::test_ac_lab_p09_l15_three_departures_in_one_firing_close_and_settle_once`; load check: 0 missing settlements in AC-SYNC-40/41 and the 30-min soak (`docs/security/eai-p0-load.md` §0) |
| Spec ambiguity 1: lab villager behind two bosses (no remote repeat) | — | **Deferred to PM**. Owner: PM, then content-model. Worked around for load tests by the test-only launcher seam `tools/loadserver.py`, which cannot be enabled in production (`backend/tests/test_flow_loadseam.py`). | none (workaround `8eb9924`) | `backend/tests/test_flow_loadseam.py` |
| Spec ambiguity 5: §11.4 `--faults none`, `--fake-ai saturate`, disconnect and kick faults | — | **Fixed** (tool) | `8eb9924` (disconnect and kick faults); `5db5c1f` (`--faults all\|none`, `--fake-ai`, `--launch-server`) | `backend/tests/test_flow_loadtest_cli.py`, `backend/tests/test_flow_loadtest_classify.py` |
| Load defects DEFECT-5 to DEFECT-8 (see `docs/security/eai-p0-load.md`) | High / Medium | **Fixed**: every §11.3 row passes in the formal AC-SYNC-40, AC-SYNC-41 and 30-min soak at `292f22b` (merged at `fe0ab2a`). | See `eai-p0-load.md` §0.1 | `tools/loadtest.py --scenario lab` (§0 numbers); not unit-testable at 0.5 vCPU |

**W3 exit condition: "no unaddressed High/Medium". Met.**

- Both Highs, S-9 and S-10, are fixed.
- All three Mediums, S-1, S-2 and S-3, are fixed.
- The load Highs and Mediums, DEFECT-5 to DEFECT-8, are closed by the formal round.
- The open items are all Low or spec questions: S-5, S-6 and the villager placement, all three deferred to PM by
  ruling.
- Nothing is open without an owner.

**Watch item for W4, no threshold broken.** Latency drifts upward over the 30-minute soak (`eai-p0-load.md` §0.4).

## Verified controls (no finding)

Each row has a test that passes on this branch.

| Control | Spec clause | Evidence |
| --- | --- | --- |
| Only group members can act on a lab. Non-members get `NOT_YOUR_TURN`/`BUSY`. Players in other rooms or the harbor get `WRONG_STEP`. A join after start gets `BUSY`. The state does not change. | LAB L01/L02/L04; SYNC §4.1 | `test_flow_security.py::test_lab_authz_non_member_other_room_and_harbor` |
| The ledger is keyed by `(username, action_id)`. Replaying another user's `action_id` counts as a new action of the sender, so nobody can replay another user's result. | SYNC §4.2 (AC-SYNC-10) | `test_forged_action_id_of_another_user_is_a_new_action` |
| A frame over 64 KB, bad JSON, injection-shaped `lab_id`, a non-int `level` (`"2"`, `True`, `2.0`) or a traversal-shaped `encounter_id` is rejected with `INVALID_MESSAGE` or an error and no state change. | protocol §1; deployment WebSocket | `test_oversized_and_malformed_ws_frames` |
| Markup in usernames is rejected at registration (422). | deployment 登入與註冊 | `test_registration_rejects_markup_in_usernames` |
| Chat markup is relayed verbatim as data, and the client renders it through text nodes. `CHAT_INTERVAL` applies. | deployment; SYNC §7.5 | `test_chat_markup_is_relayed_as_plain_data_and_rate_limited` |
| The per-connection rate limit also covers `EXP_LAB`. Rejected actions write no ledger rows. | deployment WebSocket | `test_ws_rate_limit_covers_exp_lab` |
| No other player's choice, confidence, verdict, talk text or AI text appears in any frame, REST response (`/me/*`, replay incl. `?user=`) or log line. Other rooms cannot read the replay (404). | LAB §3.1/§3.5, AC-EAI-13e, SYNC §7.5 | `test_flow_privacy.py::test_canary_sweep_every_frame_and_rest_response` |
| Pre-reveal: no `EXP_SHARED` before reveal, the member list in `EXP_LAB` is limited to `{user,status,online}`, and the departed position stays frozen while the gate is active. | LAB §2.3/§2.5 (P24/P30), AC-LAB-37 | `test_flow_journey.py`, `test_flow_resilience.py::test_ac_lab_37_*` |
| A REST login kicks the old socket (close 4000), and the old token gets 401. A second WebSocket with the same token replaces the first. | AC-SYNC-23/24 | `test_flow_resilience.py` |
| SQL is parameterised. The only f-strings build `?` placeholder lists or `PRAGMA` with an int. The evidence insert uses a column whitelist. | deployment 注入 | review of `backend/store/db.py` |
| Packs load only from the operator-configured `packs_dir`. `_read_json` refuses files that resolve outside the pack folder, and split packs refuse unknown files. Clients pick packs by `pack_id` dictionary lookup, never by path. | content-pack §2 | `backend/packs/loader.py:65-80` |
| AI: the per-room (8) and global (32) pending caps reject extra jobs with `queue_full`. The FakeAI call log keeps each user's text separate. | SYNC §10 | `test_canary_sweep...` (FakeAI `calls` per user) |
| Evidence size: `evidence_max_rows` (250,000) plus an hourly purge. `exp_lab_actions` is purged 24 h after the session ends. | SYNC §2.5 | `backend/store/db.py:610-660` |
| Labs per room: each lab encounter has one group, up to `lab_group_max` (4) members; a fifth join gets `BUSY`. Variants are capped at `lab_variant_max_per_island` (2). | LAB L02, §12 | `lab.py:339,648` |

## Findings

### S-1 (Medium, DEFECT-1, owner backend-core): chunked REST bodies bypass the 16 KB limit

- **Clause.** deployment.md REST: "請求 body 超過 16 KB 就回 413".
- **Evidence.** The body-limit middleware only reads `Content-Length`. A `Transfer-Encoding: chunked` request has
  no such header. I sent 2 MB chunked to `/auth/login`: the server read all of it and answered 422 (validation),
  not 413. A 20 KB body sent with `Content-Length` gets 413.
- **Impact.** Any client can make the server buffer arbitrarily large bodies on unauthenticated endpoints
  (`/auth/login`, `/auth/register`): memory pressure on a 512 MB instance. Render's edge proxy may or may not
  buffer or limit chunked uploads. I could not check that.
- **Test.** `backend/tests/test_flow_security.py::test_rest_body_limit_applies_to_chunked_bodies`
  (strict xfail).
- **Suggested fix.** Count bytes while reading the ASGI `receive` stream and stop with 413 at 16 KB.

### S-2 (Medium, owner lab-engine and backend-core, spec gap): per-session growth from `move` spam

- **Clause.** None. SYNC §2.1 only estimates 10–20 actions per person per group, and no cap exists for the
  `ActionLedger` or for `move` evidence. This is a spec ambiguity, so I wrote no xfail.
- **Evidence (measured).** The holder sent 300 `move` actions in one operate phase. Result:
  - 304 in-memory ledger entries and 304 `exp_lab_actions` rows (largest `result_json` 1,614 B; 484 KB in all).
  - 300 `manipulated` evidence rows and 330 `events` rows.
  - 378 frames pushed to the other member.

  At the 30 msg/s connection limit, one account can add about 100 KB/s of ledger and DB writes for as long as it
  holds control. `evidence_max_rows` eventually stops `manipulated` writes, but only for **all** users (the cap
  is global). The in-memory ledger is only freed when the room ends.
- **Impact.** Disk use (the 1 GB production disk) and memory per room; other members get noisy broadcasts.
  Only an authenticated group member can do this.
- **Ask.** A product decision on a per-attempt `move` cap, or coalescing identical `manipulated` rows.

### S-3 (Medium, owner backend-core, spec gap): report retry queue is unbounded

- **Clause.** The delivery plan asked to "confirm the report retry queue memory bound". No spec defines one.
- **Evidence.** While `db.transaction` fails persistently, `hub._reports` keeps every job: 40 short visits gave
  40 jobs (about 62 KB). The Hub retries every `storage_retry_s` and never drops a job, which is the intended
  "never lose a report" design. On shutdown the jobs are lost with a CRITICAL log.
- **Impact.** Memory grows linearly with finished visits during a long storage outage. Reports are lost if the
  process restarts during the outage.
- **Ask.** Set a cap or spill to disk, or document the accepted bound.

### S-4 (Low, DEFECT-2, owner backend-core): `GET /debug/stats` is not implemented

- **Clause.** SYNC §11.4: with `FEYNRUTA_STATS_TOKEN` set, the endpoint serves Bearer-protected stats (room-lock
  wait, transaction time, AI queue depth, `reject_reason` counts, `STORAGE_RETRY`). Without the token it must
  return 404.
- **Evidence.** The endpoint returns 404 even with the token set.
- **Impact.** Operators cannot see these metrics. Security impact is small (it is an observability gap), but
  SYNC §11.3 thresholds such as the room-lock wait p95 cannot be measured against a real server.
- **Test.** `test_flow_security.py::test_debug_stats_endpoint_requires_token_and_reports_metrics` (strict xfail).

### S-5 (Low, spec-acknowledged): the `events` table keeps raw answer text forever

SYNC §2.5 says so explicitly ("`events` 表的保留不在本文件範圍，現況是永久保存，列為待決事項"). The table holds
free-text talk answers. This conflicts in spirit with the PM Q10 premise (real student data only after policy
approval). Listed so it is not forgotten before real data is collected.

### S-6 (Low, owner backend-core): homoglyph and case-variant usernames

The username rule allows letters of any script, so `amy`, `Amy` and Cyrillic `аmy` are three different accounts.
In a classroom, one student could impersonate another in chat and on the scoreboard. No spec clause forbids this.

### S-7 (Low, owner client and backend-core): chat accepts bidi and control characters

Chat text is length-limited and rendered as text nodes, so it cannot become an XSS vector. Bidi overrides
(U+202E) and zero-width characters still pass through and can make a message look as if it came from someone
else or reorder its words.

### S-8 (Low, owner client): `esc()` does not escape `'`

`client/web/js` `esc()` escapes `& < > "` but not `'`. No current call site puts escaped text inside a
single-quoted attribute. Most rendering uses `el()` text nodes, and `lab.js` uses no `innerHTML`. This is defence
in depth for future templates.

### S-9 (High, DEFECT-3, owners lab-engine and backend-core): the room timer busy-loops on a real clock

- **Clause.** SYNC §8: a due deadline is handled once under the room lock. SYNC §1 (write timing): `visit_ended`
  is written after the player leaves the island. LAB L15/P09: when the last member leaves, the group closes and
  locked first answers settle.
- **Cause.** While `_lab_queue` or `_flush_due` is set, `lab_next_deadline()` (`lab.py:1513`) returns
  `self.clock()`, which is "now" at call time. `_fire_room` (`main.py:716`) first takes `now = mono_clock()`,
  then calls `next_deadline()`, and returns early when `nd > now`. With `time.monotonic()` the second reading is
  always larger, so `on_timer` never runs for these items. The task re-arms at once (`_real_sleep_until` does not
  wait for a past deadline). FakeClock hides this because its time does not move between calls.
- **Measured.**
  - With the real `time.monotonic`, one `LEAVE_ROOM` in a two-player extension room caused **106,164
    `_fire_room` calls in one second**. The departing player's `visit_ended` was not flushed.
  - In a lab, queued departures are only handled when an unrelated deadline comes due. In the load test,
    encounter removal happened exactly at operate + `lab_noon_any_s` (45 s), or never.
- **Impact.**
  - Every extension room where someone has left the island burns a CPU core until the room ends. On a 0.5 vCPU
    instance this starves every room, which matches the 1011 keepalive closes in the 50-room load test.
  - Visit and encounter events are delayed until the room ends.
  - L15 close and settlement is late.
- **Tests (strict xfail).** In `backend/tests/test_flow_lab_timers.py`:
  - `test_island_departure_flushes_events_without_spinning`
  - `test_last_member_leaving_island_closes_and_settles_promptly`

  Both use a deterministic clock that advances 1e-7 s per call, like `time.monotonic`.

### S-10 (High, DEFECT-4, owner lab-engine): batched departures lose each other's removals

- **Clause.** LAB P09/L15: a locked first answer is not revoked; the group settles it when it closes. SYNC §11.3:
  missing settlements must be 0.
- **Cause.** `lab_on_timer` (`lab.py:1527-1576`) builds one `LabPlan` per `_lab_queue` entry, all from the same
  pre-state, and the Hub then commits them one after another. When three departures are handled in one firing,
  each plan removes only "its" member. Applying them in sequence leaves `members = [amy, ben]` (both gone from
  the island), `departed = [cal]`, phase `operate` and holder `None`. The group never closes, and `cal`'s locked
  first answer gets no `predicted` and no `skipped`, even after the room ends.
- **When it happens.** Any time the timer runs late, from load, lock contention, or DEFECT-3, which makes it
  routine.
- **Evidence.** Load test 50 × 4: 2 `predict` ledger rows in **finished** sessions without a `predicted` row
  (rooms `4OJAQ` and `QXQ0W`, the same rooms that logged "next_deadline still due after on_timer; backing off").
- **Test (strict xfail).**
  `backend/tests/test_flow_lab_timers.py::test_departures_handled_in_one_timer_firing_still_settle`. It holds
  back the timer during three `LEAVE_ROOM` calls, then lets it fire once.

## Resource-exhaustion checklist

| Vector | Bound | Status |
| --- | --- | --- |
| WS frame size | 64 KB (`MAX_FRAME_BYTES`, uvicorn `--ws-max-size 65536`) | OK (tested) |
| WS message rate | 30/s average, 60 burst, disconnect after 200 drops | OK (rate tested; disconnect-at-200 not re-tested here) |
| REST body | 16 KB with `Content-Length` only | **S-1** |
| Login / register | per IP / per account / global | Existing tests, not re-tested in W3 |
| AI queue | 8 per room, 32 global, `queue_full` fallback | OK by review |
| Action ledger (memory and `exp_lab_actions`) | Freed at room end / purged 24 h after session | **S-2** (no per-session cap) |
| Evidence rows | 250,000 global cap; 30/365-day purge | OK, but the cap stops participation verbs for everyone |
| Report retry queue | none | **S-3** |
| Labs per room | one group per lab encounter, `lab_group_max` 4 | OK |
| Variant churn | `lab_variant_max_per_island` 2 | OK |
| Pack loading | operator directory, path-escape check | OK |
| Disk | `storage_min_free_mb` refuses new groups | By review only |

## Load test (SYNC §11)

`tools/loadtest.py --scenario lab --inproc` runs the server in the same process and event loop as the clients:
temp DB, FakeAI, `ws_msgs_per_sec=30`, no Docker CPU cap.

The lab villager sits behind two zone bosses, so the tool opens the z0/z1 gates directly on the game object. That
is a documented shortcut. It also means `--scenario lab` cannot run against a remote server. See "Spec
ambiguities" below.

These numbers are an **upper-bound stress picture, not an AC-SYNC-40 verdict**:

- The client load generator competes with the server for the same CPU and event loop.
- The machine was shared with other jobs.
- Runs were 60–120 s instead of 10 min.
- No Docker `--cpus 0.5`.

| Run | Groups (closed) | Stuck | EXP_LAB p50 / p95 / p99 ms | Other p95 ms | Tx p50 / p95 ms | RSS MB start → end | Errors | Dup / missing settlements |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2 rooms × 4, 8 s | — | 0 | 7 / 40 / 67 | — | — | — | 0 | 0 / 0 |
| 10 × 4, 60 s (a) | 97 (97) | 0 | 75 / 613 / 1858 | 277 | — | 72.3 → 87.2 | 0 | 0 / 0 |
| 10 × 4, 60 s (b) | 100 (100) | 0 | 73 / 574 / 1609 | 250 | — | 72.4 → 88.0 | 0 | 0 / 0 |
| 10 × 4, 60 s (c) | 119 (119) | 0 | 63 / 345 / 690 | 259 | 31 / 293 | 72.4 → 89.5 | 0 | 0 / 0 |
| 50 × 4, 120 s (a) | 253 (244) | 3 | 229 / 6552 / 19702 | 4424 | 27 / 804 | 94.5 → 133.1 | 38 round timeouts, 11 keepalive closes | 0 / 14 |
| 50 × 4, 120 s (b) | 118 (114) | 0 | 154 / 8659 / 15288 | 3734 | 26 / 504 | 94.3 → 126.7 | 55 round timeouts, 10 keepalive closes, 22 rooms stopped | 0 / 2 (13 sessions open at stop; **2 missing in finished sessions**, DEFECT-4) |

Reading:

- **10 × 4 (40 players).** Correctness holds: no duplicate or missing settlements, no stuck groups, no errors.
  Memory grows by about 15 MB per minute of churn; the runs were too short to say whether it plateaus.
- **SYNC §11.3 thresholds at 10 × 4.** The `EXP_LAB` p95 < 500 ms threshold failed in 2 of 3 runs. The
  transaction p95 (about 290 ms) is far above the 50 ms threshold.
- **Likely bottleneck.** A single SQLite connection serialises every transaction with a full fsync commit (no
  WAL). Each `move` is its own transaction. This matches the per-action p95 (`move`/`predict`/`observe` are the
  slowest).
- **50 × 4 (the §11.1 scale).** The in-process setup saturates: the event loop starves, the server drops
  WebSocket keepalives (1011), and latency explodes.
- **Cause of the starvation.** Most of it is DEFECT-3, not the scale itself: every room where someone has left
  the island busy-loops its timer. Because clients and server share the loop here, these numbers are not a
  statement about a dedicated server process. AC-SYNC-40 should be re-run after the DEFECT-3 fix.
- **Settlements at 50 × 4.** The duplicate-settlement invariant held (0).
- **Missing settlements split.** Run (a) did not yet split missing settlements by session state. Run (b) does
  (`inflight_sessions_at_stop`, `missing_in_finished_sessions`): locks in sessions still open at stop settle as
  `restart_closed` on the next landing (SYNC §3.2), but the 2 in finished sessions are real losses (DEFECT-4).

## Spec ambiguities (reported, not decided)

1. The lab villager is behind two bosses. That makes the SYNC §11.2 "repeat the lab" loop unreachable for a
   remote load test, and makes a same-island repeat impossible (the item is done per island).
2. No cap is defined for the action ledger or `move` spam (S-2).
3. No memory bound is defined for the report retry queue (S-3).
4. `events` retention is still open (S-5; SYNC §2.5).
5. SYNC §11.4 asks for `--faults none`, `--fake-ai saturate`, disconnect and REST-kick fault injection. The
   `lab` scenario implements duplicate resend (5%) and stale `rev` (3%) only.
