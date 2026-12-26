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
| Load defects DEFECT-5 to DEFECT-8 (see `docs/security/eai-p0-load.md`) | High / Medium | **Fixed**: every §11.3 row passes in the formal AC-SYNC-40, AC-SYNC-41 and 30-min soak at `292f22b` (merged at `fe0ab2a`). Re-checked on `4c90d2a`: see `eai-p0-load.md` W5.19. | See `eai-p0-load.md` §0.1 | `tools/loadtest.py --scenario lab` (§0 numbers); not unit-testable at 0.5 vCPU |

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
| Packs load only from the operator-configured `packs_dir`. `_read_json` refuses files that resolve outside the pack folder, and split packs refuse unknown files. Clients pick packs by `pack_id` dictionary lookup, never by path. | content-pack §2 | `backend/packs/loader.py:66-81` (`_read_json`, `_load_split`; line numbers at `4c90d2a`) |
| AI: the per-room (8) and global (32) pending caps reject extra jobs with `queue_full`. The FakeAI call log keeps each user's text separate. | SYNC §10 | `test_canary_sweep...` (FakeAI `calls` per user) |
| Evidence size: `evidence_max_rows` (250,000) plus an hourly purge. `exp_lab_actions` is purged 24 h after the session ends. | SYNC §2.5 | `backend/store/db.py:1190-1249` (`purge`; line numbers at `4c90d2a`) |
| Labs per room: each lab encounter has one group, up to `lab_group_max` (4) members; a fifth join gets `BUSY`. Variants are capped at `lab_variant_max_per_island` (2). | LAB L02, §12 | `lab.py:896` (`_join`, group full), `lab.py:408,2021` (`variant_left`); line numbers at `4c90d2a` |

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
- **Cause** (line numbers at `0be8406`; now `lab_next_deadline` is `lab.py:2103` and `_fire_room` `main.py:1317`).
  While `_lab_queue` or `_flush_due` is set, `lab_next_deadline()` (`lab.py:1513`) returns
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
- **Cause** (line numbers at `0be8406`; `lab_on_timer` is now `lab.py:2119`). `lab_on_timer` (`lab.py:1527-1576`) builds one `LabPlan` per `_lab_queue` entry, all from the same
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

## W4 acceptance review (integration `4e6c541`, branch `qa-w4-accept`)

Scope: every W4 surface behind the four flags `lab_roles`, `lab_continue_solo`, `strategy_registry_enabled` and
`cross_pack_recall`, plus the W4c Hub exception path and pack loading. Reviewer role: qa-security. I changed no
product code. Each defect has a strict-xfail repro that turns green when it is fixed. Specs used: `specs/protocol.md`
"EAI P1-A" (lines 414–466 at `4e6c541`), `docs/plans/w4-rulings.md` (PM-2, PM-3, PM-4, PM-6, I-12–I-19),
`specs/content-pack.md` §1.8 and SYNC §12. The integration branch has W5 commits after `4e6c541`; they are
flag-gated (`port_cards` off) or docs, and this review stays pinned to `4e6c541`.

Repro files:

- `backend/tests/test_flow_w4_security.py`: real Hub over WebSockets, FakeAI, fake clock.
- `backend/tests/test_flow_w4_e2e.py`: end-to-end runs for 1–4 players, with flags off and on.
- `backend/tests/flow_flags.py`: the flags-on sweep plugin.

### W4 summary

| Severity | Count | Items |
| --- | --- | --- |
| High | 1 | W4-E2E-1: nobody can finish the harbor evidence-cards lab. Every evidence step raises an exception, flags off and on. Dev and test islands only. |
| Medium | 1 | W4-SEC-1: a production server loads and lists a `status: pending` pack if the pack is in `packs_dir`. |
| Low | 7 | W4-SEC-2: nested or unclosed markup survives draft cleaning. W4-SEC-3: draft text is kept in `events`. W4-SEC-4: the author's draft is echoed on every one of their own `EXP_LAB` results. W4-SEC-5: invisible format characters pass the draft and chat cleaning. W4-SEC-6: the villager follow-up's answer is shown just before it is asked. W4-SEC-7: `EXP_GUIDE` mode toggles each commit a save. W4-SEC-9: the exception location in logs is ambiguous. |
| Info | 1 | W4-SEC-8: boss `pick_reason` never fires with the reviewed pack, so the end-to-end leak checks on it pass vacuously. |

### W4 verified controls (no finding)

- **Drafts reach only the right people** (PM-4; protocol 424, 439). This is checked in
  `test_draft_text_reaches_only_its_author_and_the_post_reveal_viewer`, the `test_w4_journey[flags-on-*]` cases, and
  AC-EXT-05c.
  - Before the joint reveal, a teammate's frames carry `has_draft` only.
  - The author's reconnect `EXP_LAB` snapshot has no draft text.
  - `draft_view` returns `WRONG_STEP` with no content until the original group has revealed together.
  - Someone on the island who is not in the group gets `NOT_YOUR_TURN` for both `draft` and `draft_view`. The roster
    check comes first, as in SYNC §4.1 step 4.
  - No log line carries the canary.
  - `draft` is refused before operate and for an operator seat.
  - The 200-character limit is counted after cleaning.
- **Follow-ups** (I-12).
  - Text follow-ups: `EXP_STATE.talk.followup` is `Followup.public()`. It has no `answer_card`, `wrongs`,
    `answer_choice` or misconception ids, and a teammate's frames never contain the prompt.
  - Answering a text follow-up with `choice_id`, or with `choice_id` plus `text`, gets `INVALID_MESSAGE`. Nothing is
    graded and no light is given.
  - Skipping or leaving still returns the correction and its source.
  - Choice follow-ups grade only against `choice_id`s in the card's own list (`grade_choice`), and protocol-level
    strictness is in `test_core_protocol_i12`. I did not reach a lab choice follow-up end to end: it sits behind the
    lab evidence step, which W4-E2E-1 breaks for the harbor pack.
- **Registry control ids** (protocol 426). In the sun lab, `move` with a registered id the activity does not own
  (`page`, `mark`) or an unknown id gets `ERROR`, and the controls are unchanged
  (`test_registered_control_id_of_another_activity_cannot_move_this_lab`).
- **`EXP_GUIDE` / `EXP_IDLE`**, checked by code review and `test_core_guide_idle_routing`.
  - Both are refused with `WRONG_STEP` outside extension rooms.
  - Both count against the per-connection message budget and the SYNC §4.3 session cap (20/s).
  - `EXP_IDLE` is limited to one every 10 s per connection.
  - Results are validated (`ExpIdleResult`, `ExpGuideResult`) before they are sent, and `EXP_GUIDE` pushes are
    `to_user` only.
- **Director and boss `pick_reason`** (X-8).
  - The reason is stored only in the player's own `current` and copied only into their own `EXP_BATTLE` or `RESULT`
    (`coop.py` 226, 250, 337).
  - The transport guard `is_private_only` drops any `EXP_DIRECTOR`, `EXP_GUIDE` or `EXP_BATTLE` carrying a
    `pick_reason` that is not addressed `to_user`, and logs an ERROR (`test_core_privacy_w4`).
  - With the flag off, no `pick_reason` appears in any frame across the 1–4 player journeys.
- **Cross-pack recall** (SYNC §12).
  - `Hub._travel_sources(user, pack_id)` reads only `db.npc_memory(user, source_pack)`, so only the player's own save
    for the source pack. It skips a source that is missing or is the same pack.
  - With `cross_pack_recall` off, `learning_ctx` has no `travel_sources` and nothing is read
    (`test_core_cross_pack_recall`).
  - The flags-on sweep confirms the key appears only when the flag is on.
- **Hub unexpected-exception path** (W4c). This was exercised by a real defect, W4-E2E-1, as well as
  `test_core_hub_robust`.
  - The worker survives, the requester gets `WRONG_STEP "server could not complete the request"` with no `detail`,
    and the next request is answered.
  - The ERROR line holds only the room, message type, user, exception class and a file:line. There is no payload and
    no exception text.
  - After a post-commit failure there is one RESULT, every member is resynced (`EXP_LAB` then `EXP_STATE`), and a
    duplicate `action_id` gets `duplicate: true`.

### W4 findings

#### W4-E2E-1 (High, functional; owner lab-engine / apprentice): the harbor evidence-cards lab cannot be finished

- **What happens.** `apprentice._choice_followup` reads `act.evidence.cards`. An `evidence_cards` activity has
  `evidence.card_ids`, so every harbor `evidence` step raises `AttributeError` while the plan is being built
  (`lab._w_after_step` → `_lab_followup` → `followup_candidate`).
- **What the Hub does.** The W4c path catches it correctly: no commit, and the answer `WRONG_STEP` "server could not
  complete the request".
- **Impact.** The player can never get past evidence, so the step is stuck, and AC-EXT-08a cannot be completed
  through the Hub. Only dev and test islands load this pack (PM-3), so production is not affected.
- **Repro.** `test_w4_harbor_evidence_cards_lab[*]`, all 8 cases.
- **Fix.** Build choice follow-ups from the model's own card list, or skip choice follow-ups for models without
  `evidence.cards`.

#### W4-SEC-1 (Medium; owner backend-core, `main.py` / `packs/loader.py`): pending packs are served in production

- **What happens.** `load_packs` loads every pack it finds, whatever its `status`, and `GET /packs` lists them all.
  The only thing that keeps `harbor-history` (`status: pending`) off production is that it sits in
  `content/packs/dev/`, which has no `manifest.json`.
- **Why it matters.** PM-3 says pending packs load only on test and dev islands, and content-pack §1.8 says only
  `approved` content may go on a production island. In practice:
  - The Docker image ships `content/` including `dev/`.
  - Pointing `FEYNRUTA_PACKS_DIR` at it, or copying the file up one level, serves pending fictional practice data on
    production islands with no error.
- **Repro.** `test_pending_pack_is_not_served_by_a_production_server`: `get_settings()` with a pack directory that
  contains the harbor pack. `/packs` then lists `harbor-history`.
- **Fix.** Under production settings, refuse or skip packs whose `status` is not `reviewed` unless an explicit
  dev-island switch is on. Also leave `content/packs/dev` out of the image.

#### W4-SEC-2 (Low; owner backend-core, `shared/protocol.py clean_draft`): markup survives draft cleaning

- **What happens.** `clean_draft` makes one pass of `<[^<>]*>`.
  - `<scr<script>ipt>alert(1)</script>` comes out as `<script>alert(1)`.
  - An unclosed `<img src=x onerror=alert(1)//` is kept as it is.
- **Spec.** Protocol 424 says the server removes markup.
- **Impact.** The client renders drafts with `textContent` (`lab.js` 233 and 439), so there is no XSS today. This is
  defence in depth for any future renderer and for exports.
- **Repro.** `test_draft_markup_never_survives_cleaning[*]`.
- **Fix.** Strip repeatedly until nothing changes and drop a stray `<`, or escape it instead of stripping.

#### W4-SEC-3 (Low; owner backend-core `main.py`; same class as S-5): draft text is kept in the `events` log

- **What happens.** The Hub's `EXP_LAB` event row stores the whole client payload, including the draft `text`. The
  `events` table keeps it for `session_event_keep_days` (30 days), against 24 h for `exp_lab_actions`.
- **Spec.** Protocol 424 names `exp_lab_actions` as the only place a submitted draft is written. No API exposes
  `events` to other players.
- **Repro.** `test_draft_text_is_stored_only_in_the_action_ledger`: the canary is found in `events` for `ben02`.
- **Fix.** Redact `text` from `draft` actions in the event row, as part of the S-5 decision.

#### W4-SEC-4 (Low; owner lab-engine `lab.py private_of(with_draft=True)`): the author's draft rides on their own results

- **What happens.** `_w_private` always calls `private_of(..., with_draft=True)`. So every `EXP_LAB` RESULT the author
  gets (`leave`, `move`, `evidence`, and others) carries `private.draft`, and every such ledger row stores the text.
- **Spec.** Protocol 439 and 450 say draft content travels only in the `draft` and `draft_view` RESULT, and that
  after a reconnect the author fetches it again with `draft_view {user: self}`.
- **Impact.** It goes only to the author, so it does not leak. It is a contract mismatch that widens where the text
  is stored.
- **Repro.** `test_draft_text_rides_only_on_draft_and_draft_view_results`: ledger rows `(ben02, leave)` contain the
  canary.

#### W4-SEC-5 (Low; owner backend-core `shared/protocol.py`; ambiguity): invisible format characters pass cleaning

- **What happens.** `strip_unsafe` removes C0, C1 and the bidi embeddings and isolates. It does not remove:
  - U+200B–U+200F (this includes LRM and RLM);
  - U+2060;
  - U+FEFF;
  - U+061C.
  
  A draft made only of U+200B passes the 1–200 check and shows as an empty draft with `has_draft: true`. RLM and LRM
  can also reorder chat text, which is the same class as S-7.
- **Decision needed.** Is "控制字元" meant to cover Unicode format characters (Cf)?

#### W4-SEC-6 (Low; owner content-model / learning; pre-existing P0 design): the follow-up answer is shown just before it is asked

- **What happens.** For a point without a misconception, `followup_question` asks "為什麼「X」會是這樣？", and its
  `answer_card.content` is the point content.
  - The `EXP_RESULT` sent just before that follow-up already shows the same text as `correction`.
  - Pasting it back gets `ok` and the +1 follow-up bonus. The bonus is capped at one per villager per visit and does
    not count toward zone lights.
- **Spec.** I-12's `Followup.public()` is correct. The leak comes from the P0 template design (AC-AI-08), so this
  needs a PM call, not a code fix.
- **Repro.** Steps from `_villager_followup` in `test_flow_w4_security.py`: talk to `z0-villager-0`, then answer the
  follow-up with the shown correction.

#### W4-SEC-7 (Low; owner lab-engine `game.py _on_exp_guide`): `EXP_GUIDE` mode toggles each commit a save

- **What happens.**
  - Each of `follow`, `hidden` and `muted` runs a `LabPlan` transaction that rewrites the player's save, even when the
    mode does not change.
  - The only limit is the 20/s session action cap, so one player can force about 20 save transactions per second.
  - `EXP_IDLE`'s 10 s interval is per connection, so a reconnect resets it. That gains nothing, because the landmark
    is given only once per zone per trip.
- **Fix.** Make setting the same mode a no-op, or debounce mode writes.

#### W4-SEC-8 (Info; owner learning / content-model): boss `pick_reason` never fires with `jh-science-seasons`

- **What I saw.** In all 8 flags-on journeys, including one where amy first misses a zone-0 flower at confidence 3, no
  `pick_reason` was produced.
- **Likely cause.** `pick_boss_items` needs a candidate with a `context_id`, and the reviewed pack has one
  `context_id` in total. The X-8 transport guard is covered by unit tests, but end-to-end the leak check passes
  vacuously.
- **Decision needed.** Is AC-EAI-07 meant to be reachable with the reviewed pack?

#### W4-SEC-9 (Low; owner backend-core `main.py _where`): the logged exception location is ambiguous

- **What happens.** `_where` logs only the basename of the innermost frame. For W4-E2E-1 the line reads
  `at main.py:1042`. That is pydantic's `main.py`, not `backend/main.py`, which sends triage to the wrong file.
- **Fix.** Log the path relative to the package root, or the innermost frame inside `backend/`.

### W4 flags-on sweep

The plugin is `backend/tests/flow_flags.py`. It is selected with `python -m pytest -p backend.tests.flow_flags
--w4-flags-on`, or with `FEYNRUTA_W4_FLAGS_ON=1`. It forces all four flags on:

- for every `Settings()` that does not pass the flag explicitly;
- for every game's `flags` (`LabMixin._lab_init`), so lab tests that bypass the Hub are swept too;
- through the `FEYNRUTA_*` environment, for `get_settings()`.

CI runs a matrix of `w4-flags-off` and `w4-flags-on` (`.github/workflows/ci.yml`).

Result at `4e6c541`: 19 tests differ, all by design. In the sweep they are strict xfail with a reason
(`EXPECTED_OFF_ONLY`), and the sweep is otherwise green.

| Class | Tests | Why it is by design |
| --- | --- | --- |
| L08 / L12 holder rule | `test_l12_disconnect_releases_holder_and_keeps_membership`, `test_l08_holder_is_the_earliest_online_locker_not_the_first_member`, `test_ac_lab_27_scenario_d_holder_disconnects_two_take_one_wins_one_transaction`, and 3 cases in `test_flow_resilience` | With roles on, the operator seat owns `sun`, and control goes to the new owner immediately (`_roles_refresh`). |
| AC-LAB-13 members whitelist | `test_ac_lab_13_isolation_canary_choice_never_reaches_teammate_and_chat_is_held`, `test_ac_flow_01_full_p0_journey_matrix[2-4]`, `test_ac_flow_01_offline_takeover_and_reconnect_within_grace` | The members gain `role` and `has_draft` (protocol 443). |
| Flag-off default asserts | 6 tests in strategies, villagers, config, cross-pack recall and lab villagers | They assert the default by building `Settings()` or a game with no flags. |
| `visit_started.features` | `test_visit_started_carries_features_and_unknown_entry_source` | PM-2: the list names the room's P1 flags. |
| `travel_sources` ctx key | `test_r4_learning_ctx_is_loaded_before_add_player_outside_the_room_lock` | `cross_pack_recall` adds the key, and the test pins the exact key set. This is a test assumption, not a defect. |

No other failure was found, so the sweep produced no findings. One caveat: the journey and resilience flows that hit
the members whitelist stop at that assertion, so their later steps are not swept. `test_flow_w4_e2e` covers those
steps with flags on instead.

### W4 spec ambiguities (reported, not decided)

1. W4-SEC-5: whether "控制字元" includes Unicode format characters (Cf).
2. With 3 or 4 players, harbor seats 3 and 4 get `role: null`. w4-lab §2.1 says "第三、四人共同查證". Is `null` the
   ruled shape for those seats, or should they get a shared verifier seat?
3. W4-SEC-6: should a follow-up repeat a point whose correction was just shown?
4. W4-SEC-8: whether AC-EAI-07 is meant to be reachable with the reviewed pack.

### W4-SEC-6 and W4-SEC-8 on `4c90d2a` (re-checked, both still open then; W4-SEC-8 is fixed on `f8917ae`, see the next section)

The rulings in `docs/plans/w4-rulings.md` (lines 151 and 153) sent both to PM or the tech lead. I found no later ruling
or code change for either.

- **W4-SEC-6: still open (decision for PM).**
  - Code: `followup_question` (`backend/game/expedition/questions.py:119`) still sets, for a point without a close
    misconception, `answer_card.content` and `correction` to the same `point.content`. The villager path calls it
    at `game.py:1222`, and the I-12 apprentice path at `apprentice.py:477`.
  - Probe on `4c90d2a` (the `_villager_followup` steps from `test_flow_w4_security.py`, flags on): the follow-up card
    was `why`. The `EXP_RESULT` just before it carried the answer text. Pasting that text back gave verdict `ok` and
    +1 light.
  - What remains: PM decides whether a follow-up may repeat a point whose correction was just shown. If not, the
    template or the shown correction changes (owners content-model / learning). There is no test, because this is
    not a defect until that is ruled.
- **W4-SEC-8: still open (content gap; decision for the tech lead).**
  - The reviewed pack `content/packs/jh-science-seasons.json` still has one `context_id` in total.
  - Boss and encounter questions are built with `context_id: None` (`questions.py:149` `_ids`, w4-rulings §1.3 and
    ruling 6). So `pick_boss_items` (`backend/learning/director.py:212`, compatibility check at 218–234) never finds a compatible candidate.
  - AC-EAI-07 is "passed by test" only through tests that add a `context_id` to the candidates
    (`test_lab_boss_picks.py`, `test_learning_boss_pick.py`). End to end, the `pick_reason` leak check still passes
    vacuously with the reviewed pack.
  - What remains: either content-model adds contexts to the boss items, or the tech lead rules that AC-EAI-07 does not
    have to be reachable with the reviewed pack. After that, an end-to-end run where `pick_reason` actually fires
    should be added to the leak checks.

### W4 findings: status on `f8917ae` (branch qa-w5v)

Each line names the fix and the regression tests; the tests passed on `f8917ae` (228 passed across the files named
here and the W5v files).

| Finding | Status | Fix | Regression tests |
| --- | --- | --- | --- |
| W4-SEC-1 pending packs served in production | **Fixed** | `6385b35`; tests opt in with `allow_pending_packs` (`3d3c186`, `269e3e8`, `84ede02`) | `test_core_w4_sec.py::test_w4_sec_1_pending_pack_is_refused_and_logged`, `::test_w4_sec_1_only_the_explicit_dev_setting_loads_pending_packs`, `::test_w4_sec_1_docker_image_leaves_out_dev_packs` |
| W4-SEC-2 markup survives draft cleaning | **Fixed** | `6385b35`; comparison signs kept `ffe0210` | `test_core_w4_sec.py::test_w4_sec_2_markup_is_cleaned_until_stable_and_comparisons_keep_their_meaning` |
| W4-SEC-3 draft text in `events` | **Fixed** | `e79bbe1`, `1992aab` | `test_core_w4_sec.py::test_w4_sec_3_every_client_payload_logged_by_the_hub_goes_through_event_log_payload`, `::test_w4_sec_3_helper_drops_the_text`; `test_lab_w4_sec.py::test_w4_sec_3_event_log_payload_redacts_draft_text_keeps_length` |
| W4-SEC-4 author's draft on every own `EXP_LAB` result | **Fixed** | `e79bbe1` | `test_lab_w4_sec.py::test_w4_sec_4_author_draft_rides_only_on_draft_and_draft_view_results` |
| W4-SEC-5 invisible format characters pass cleaning | **Fixed** | `6385b35` | `test_core_w4_sec.py::test_w4_sec_5_zero_width_and_direction_marks_are_control_characters`; `test_core_sanitize.py` |
| W4-SEC-6 follow-up answer shown just before it is asked | **Open (PM)** | none: ruled a P0 design question for PM (w4-rulings W4-SEC-6). Re-checked on `4c90d2a` (section above); `questions.py` `followup_question` is unchanged on `f8917ae` | none (not a defect until ruled) |
| W4-SEC-7 `EXP_GUIDE` toggles commit a save | **Fixed** | `bed2407` | `test_lab_w4_sec.py::test_w4_sec_7_guide_mode_unchanged_writes_no_save`, `::test_w4_sec_7_default_mode_follow_is_unchanged_on_first_follow` |
| W4-SEC-8 boss `pick_reason` never fires with the reviewed pack | **Fixed** (re-ruled W5v, `aaeac73`) | `acb7737` (extra same-type candidates on sure-wrong points, also solo), `1d53a19` (learning tier 2), `12f9fb1` (suggested records the tier), `f8917ae` (tier 2 needs an item never shown: `eai_v1.items_shown`) | `test_flow_w5v_boss_pick.py` (1 and 4 players, reviewed pack); `test_flow_w5v_pick_leak.py` (leak check with the reason firing, below); `test_lab_w5v_boss_extra.py`, `test_lab_w5v_shown.py`, `test_learning_boss_items.py`, `test_learning_boss_pick.py`; client `test_w5v_reason_text.py` |
| W4-SEC-9 ambiguous exception location in logs | **Fixed** | `6385b35` | `test_core_w4_sec.py::test_w4_sec_9_where_names_the_innermost_frame_inside_this_repository`, `::test_w4_sec_9_where_falls_back_outside_the_repository` |

**W4-SEC-8 leak check, no longer vacuous** (`backend/tests/test_flow_w5v_pick_leak.py`, 1 and 4 players, real Hub,
every flag on, unmodified reviewed pack). amy predicts the shadow lab wrong at confidence 3; at the zone-2 boss she
gets a tier-2 pick. In that round amy reconnects inside grace and resends JOIN_ROOM, and with a team ben reconnects.
- The test fails unless the pick really happens (a tier-2 reason in amy's frames, a `suggested {source: boss}` row).
- amy: the reason only in her own EXP_BATTLE / RESULT, never in a frame that carries a `mode_offer` (G08 G.2).
- Not in any reconnect copy, the JOIN_ROOM resend copy or the public battle snapshot.
- Not in any frame of any team-mate (reason key, `pick_reason`, the reason text).
- Not in any team-mate's `/me/history`, `/me/profile`, `/me/review`, or the session replay, read after the session
  ended (all 200). `/sessions/{id}/boss_report` is operator-only: a player's token gets 404.
- Not in the server log (every logger, DEBUG) or any `events` row. `suggested {source: boss}` exists only for amy,
  on p2, tier 2.
- `items_shown`: kept in amy's save on the server, and in no frame and no REST body of anyone, amy included.
- Sensitivity, checked by hand and reverted: logging the reason in `coop.py` and adding `items_shown` to the battle
  snapshot each make the test fail.
- Passed 3 + 5 times. Owners if it ever fails: lab-engine (coop.py), learning (director).

## W5-G08. Boss answer mode (`EXP_BOSS_MODE`) and `input_mode`: acceptance and probes (written before the code)

Branch qa-w5g from c5cfcc3. Contract: docs/plans/w5-g08-contract.md (§G overrides). Voice: docs/adr/0002-device-voice.md.

### Acceptance (§G.6): `backend/tests/test_flow_g08.py`

13 strict-xfail cases, plus 2 regression cases that pass today.

| Case | Clauses | Owner |
| --- | --- | --- |
| 1–4 players in one talk round, each chooses their own mode; round resolves; round 2 is not talk | §A.1, §A.2, §G.3, §G.6 | lab-engine |
| 4 players: compose, free, drops before choosing and reconnects (offer back, clock not reset), chooses then reconnects (`my_mode` + question, no offer) | §A.5, §G.1, §G.6 | lab-engine |
| Offline at expiry → `unanswered_reason: disconnected`, no lesson row | §G.1 | backend-core |
| Choice 10 ms before the deadline wins, 10 ms after → WRONG_STEP, then EXP_ANSWER refused, exactly one timeout record | §G.1 | backend-core |
| `skip` then free / compose / skip / EXP_ANSWER refused; `skipped` recorded | §G.1 | backend-core |
| Nobody chooses (no `ready` either) → round resolves after 5 s + timeout, next round starts, `timeout` and never `wrong` | §G.1 | backend-core |
| Resends: duplicate `ready` does not restart the clock; second mode → ALREADY_SUBMITTED; duplicate answer → ALREADY_SUBMITTED, one `answered` row, no second payout | §A.1.2, §G.1, §G.6 | backend-core |
| Leaks: nothing about the item before choosing; content-only keys (`answers`, `distractor_reason`, `examples`, `goal`, `status`) never in any frame; another player's mode not in anyone's frames | §A.2, §G.2 | lab-engine |
| `answered.answer_kind = compose`, `modality = operate`; free is not compose | §A.3 | learning |
| Unapproved compose → no offer, whole team re-drawn to a non-text type | §A.1.1, §G.2 | lab-engine |
| **Regression:** flags off (ext room) and general room: no `mode_offer` / `my_mode` / `unanswered_reason`, EXP_BOSS_MODE refused, boss beaten as before | §0 | passes today |

- The test pack is a temp copy of the seasons pack with an approved `compose` block on every point. §G.2 forbids
  `approved` in the shipped pack before PM sign-off.
- Round 1 is pinned to talk by wrapping `coop.boss_round_type`, which is test-only.
- Today the xfails fail at the right place: with G08 settings and the pack check stubbed out in a scratch plugin,
  every case fails at "no `mode_offer`", "question visible before choosing" or "round stuck", and not in the
  harness.
- Names assumed from the contract: flags `boss_explain_modes`, `boss_phases`, `fog_followups`; setting
  `boss_mode_timeout_s`; message `EXP_BOSS_MODE`. If G01 names them differently, only `flow_g08.py` changes.
- Ambiguities, not decided:
  - The contract does not name the event or verb that carries `unanswered_reason`. The tests look for the field on
    any evidence row of the boss encounter.
  - The contract does not say which error code a late `EXP_ANSWER` after skip or timeout gets. The tests accept
    any ERROR.
  - The contract does not say whether `mode_offer` comes back to the rally requester inside `RESULT.encounter`.
  - Restoring the chosen mode after a server restart (§A.5) is not covered, because boss battles are in-memory.
    That needs a G04 decision.

### Result on 8a2f600 (server side merged)

- All 16 strict xfails pass, so the markers are removed (e941004). Each case keeps its §G.7 owner in a comment.
- The helpers changed only to match the real implementation: compose schema `examples` as id sequences plus
  `reviewer`; the talk-first pin also wraps `boss_phase_round` / `boss_plain_round`; event `detail` decoded.
- Coordinator rulings, now pinned in the tests:
  - (a) A late free, compose, skip or answer after the round's choice is settled → ALREADY_SUBMITTED. Another round
    or encounter → WRONG_STEP.
  - (b) Round 0 → INVALID_MESSAGE (model `round ge=1`).
  - (c) The field is `answers` (§G.2); §A.4's `answer` is superseded.
- The server matches (a) everywhere it is tested.
- `backend/tests/test_flow_g08_journey.py`: four players from landing through every zone, fog monsters, the shadow
  lab and all four bosses to the summit and the harbour.
  - Variants: all W4/W5 + G08 flags on; and each G08 flag alone, with the W4/W5 flags on.
  - At each boss: amy composes, ben goes free, cal skips; dee times out, reconnects before choosing, reconnects
    after choosing, then composes.
  - Checked: one outcome per player per round; reasons as chosen; compose rows as operate; duplicate answers
    refused; nothing private across players; each flag gates only its feature; one report and XP once.
  - With the dev-compose-test island (1 and 2 players), the elite asks twice with different prompts and never a
    third time, pays no lights, the closing line is shown, and the approved compose boss can be beaten.
  - Not decided: the seasons pack has no elite with an approved diagnosis, so no second follow-up occurs there.
    content-model already lists what it needs (seasons-misconceptions 2.6.1).
- **Real failures: none.** Gates on qa-w5g-acc: flags off and on, all parts exit 0.

### Probes: `EXP_BOSS_MODE` (`backend/tests/test_flow_g08_security.py` + manual list)

| # | Probe | Expected | State |
| --- | --- | --- | --- |
| B1 | Extra fields `user`, `verdict`, `answer`; `mode` outside the enum or with different case; `round` as str, bool or float, or missing; `encounter_id` 500 characters; `mode` as a list | INVALID_MESSAGE, connection usable | test, passes (guard) |
| B2 | Wrong round (±1), another boss, not in a battle | WRONG_STEP, no state change | xfail |
| B3 | Compose answer: wrong length, duplicates, unknown ids, another point's ids, objects, free text, 60 ids | INVALID_MESSAGE, no credit, still unanswered | xfail |
| B4 | Client withholds `ready` | Server starts the clock 5 s after delivery and the round times out | xfail |
| B5 | Non-member in the room (not in the rally) sends EXP_BOSS_MODE | WRONG_STEP; no offer was ever sent to them | manual, after G01 |
| B6 | `ready` / mode spam (100/s) | No clock restart, no extra frames to others, per-connection limit like EXP_IDLE | manual |
| B7 | Mode for a future round sent early (before its offer) | WRONG_STEP, not queued | manual |
| B8 | Flags off or general room | Refused (INVALID_MESSAGE or WRONG_STEP), nothing written | test, passes |
| B9 | `left_s` from the client is ignored (no client field); the server clock is authoritative | — | by model (B1) |
| B10 | Server log / DB: no item text or evidence order in the mode-choice log line or event; only reason and elapsed ms (§G.1) | DB canary scan like W4-SEC-3 | manual, after G03 |
| B11 | Reconnect copy (`EXP_BATTLE` own copy, EXP_STATE) carries only own `my_mode`, never others' | — | in acceptance (leaks) |

### Probes: `input_mode` (ADR-0002 §4.5, §7; protocol field G01, event field G03)

| # | Probe | Expected |
| --- | --- | --- |
| I1 | Value outside `{text, voice}`, wrong type, case variants | INVALID_MESSAGE |
| I2 | `input_mode` on a non-explain answer: compose, quiz, chain, EXP_LAB, EXP_CHAT, EXP_BOSS_MODE | INVALID_MESSAGE. **Ambiguity:** the ADR says only "講解作答". |
| I3 | **Spoofing:** a client sends `input_mode: voice` with pasted text. Game rules §13.4 say voice does not trigger paste detection, so a client can claim voice to avoid it. The server cannot verify the claim. | Risk to rate; ask whether paste detection is client-only. Recommendation: the server treats `input_mode` as an unverified label (report-only) and never relaxes a server-side check on it. |
| I4 | Voice text uses the same length cap, `strip_unsafe`, `verify_repair` and AI quota as typed text (ADR §4.5) | Same verdict, lights and quota for identical text; only the event field differs (T4) |
| I5 | `input_mode` never echoed to other players (EXP_BATTLE, EXP_SHARED, chat) | Absent from others' frames |
| I6 | Event: explain rows carry `input_mode`; operate-evidence rows never do; report splits voice from typed, both separate from operate (T16) | G03 tests |
| I7 | Transcript text never in an `exp_*` AI request (SPEC-AI §10.1) | client T-tests + server AI-call capture |
