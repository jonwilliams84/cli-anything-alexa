# TEST.md — what is tested and how to run it

The CI gate (must exit 0):

```bash
python -m pytest tests --cov=cli_anything --cov-fail-under=87 -q --durations=10 \
  && ruff check cli_anything/ --output-format=github \
  && ruff format --check --diff cli_anything/ \
  && bandit -r cli_anything/ -ll -x '*/tests/*,*/test_*.py,*/conftest.py'
```

## Current state (after 0.20.0 refine, 2026-12-27)

- **2210 tests pass**, 0 failures, in ~10 s (no live account, no network —
  alexapy is mocked; the push-event websocket is driven by a fake
  `WebsocketEchoClient`, pure logic without it).
- Coverage **97.5%** (gate: ≥87%). The 0.13.0 **push-event stream** wiring —
  `core/events.py` plus its `events status` / `events listen` CLI surface —
  is covered by `test_events.py` + `test_cli_events_paths.py` (module **96%**
  +); the CLI layer (`alexa_cli.py`) ~95%, the REPL skin ~97%,
  `core/enroll.py` (0.15.0) **95%**, `core/equalizer.py` (0.16.0) **~100%**,
  `core/sounds.py` (0.17.0) **100%**, `core/lists.py` (0.18.0) **97%**,
  `core/multiroom.py` (0.19.0) **99%**, the wake-word write (0.20.0) **100%** of
  `core/devices_meta.py`.
- Lint (`ruff check`), format (`ruff format --check`) and bandit (-ll): clean.

## Added in 0.20.0 — the wake-word write: `echos wake-word-catalog` / `echos set-wake-word`

Two alexapy calls the harness read *around* but never wrapped:
`get_available_wake_words` (the per-Echo, per-locale catalog behind
`/api/wake-words-locale`) and `set_wake_word` (the write). Wired into the
existing `core/devices_meta.py` (0.16.0's equalizer lives there too), behind
`echos wake-word-catalog` and `echos set-wake-word`:

* `echos wake-word-catalog [<device>]` — the words an Echo accepts in its
  **current locale** (a roster summary by default; the full word list with
  the configured word marked when a device is named). A device record
  without `softwareVersion` cannot be asked (the call is static, riding on
  serial + deviceType + softwareVersion) and shows `words: None` rather than
  disappearing.
* `echos set-wake-word <device> <word> --yes` — dry-run preview by default;
  the executed write resolves WORD against a **fresh** catalog read (the
  words depend on the device model *and* locale — never a cached roster, the
  same freshness rule the sound-catalog write applies), refuses an
  unsupported word before anything is sent, is folded case-insensitively to
  Amazon's upper-case form, and reports `ok` three-valued: alexapy's own
  write re-reads internally, and the CLI adds a one-shot **uncached** re-read
  so `ok` is `true` / `false` / `null` (could not check) exactly like the
  sounds / notification-volume verifies.

Local gate identical in dry-run and executed mode: a blank word is refused
BEFORE login (`normalize_wake_word`).

Tests: `tests/test_wake_word.py` (+32: normalization, catalog resolution
incl. unknown/unreadable refusals, the three-valued verify, roster/detail
rows with unaskable devices kept visible, and every wrapper against a fake
`AlexaAPI`), `tests/test_cli_wake_word_paths.py` (+10: preview/act
contracts, refusal-before-login with and without `--yes`, the core-refusal
path, and the catalog → set → confirm workflow).
Suite: 2167 → **2210** pass; coverage 97.4% → **97.5%** (gate unchanged
≥87%). `core/devices_meta.py` wake-word surface 100%.

## Added in 0.19.0 — whole-home audio: `multiroom groups` / `devices` / `spaces` / `create` / `delete`

Five alexapy calls that were wrapped but never harness-exposed:
`get_multiroom_music_groups`, `get_multiroom_grouping_devices`,
`get_multiroom_spaces`, `create_multiroom_music_group` and
`delete_multiroom_music_group`. Wired into the new `core/multiroom.py` and
the `multiroom` command group (the app's "Speaker Groups" screen):

* `multiroom groups` — the music-group roster (id, name, member serials,
  space; stereo pairs / home-theater clusters are excluded by alexapy);
* `multiroom devices [--premise <id>]` — the WHA-capable speakers a group
  can take;
* `multiroom spaces` — the device-group spaces a create rides under;
* `multiroom create <name> --member ×2…10 --space <space> --yes` — dry-run
  preview by default; the executed run resolves members and space against
  **fresh** reads, reports `created` from alexapy's own post-create re-read
  and `ok` three-valued (`True` identified / `null` not confirmed);
* `multiroom delete <group> --yes` — resolves against a **fresh** groups
  read, `ok` from alexapy's verify-by-absence re-read.

Local gate (no network) identical in dry-run and executed mode: blank
name / member / space and the 2..10 member bound are refused by
`create_plan` BEFORE login.

Tests: `tests/test_multiroom.py` (+38: flattening, resolution, the local plan
plan gate, and every wrapper against a fake `AlexaAPI`),
`tests/test_cli_multiroom_paths.py` (+14: preview/act contracts per command,
refusal-before-login, unknown member/space/group),
`tests/test_multiroom_workflow.py` (+4: full spaces → devices → create →
groups → delete → groups lifecycle against a state-machine fake,
duplicate-name create reported `null`, double-delete refused, name/id
resolution round-trips).
Suite: 2111 → **2167** pass; coverage 97.4% → **97.4%** (gate unchanged
≥87%). `core/multiroom.py` at **99%**.

## Added in 0.18.0 — whole-list management: `lists show` / `create` / `set` / `delete`

alexapy wraps the **list-level** surface — `create_list` (a new CUSTOM list),
`get_list` (the per-list envelope), `update_list` (rename + archive/restore)
and `delete_list` — but the harness only drove it one level down, on ITEMS
(add/check/rename/remove). 0.18.0 wires all four into `core/lists.py`'s
existing www-host client as:

* `lists show <list>` — the detail read: type, archived flag, current
  version, active-item count;
* `lists create <name>` — POST, verified by a fresh roster read (`verified:
  true` when Amazon lists it, `null` when the roster has not caught up —
  never a premature `false`);
* `lists set <list> --name <new> --archive/--unarchive` — the version-gated
  PUT, verified by re-read with the three-valued `ok`;
* `lists delete <list>` — the version-gated DELETE, verified by absence from
  a fresh roster.

The list edits are version-gated exactly like the items: the version comes
from a fresh `/<id>/fetch` read (never a cached row), the dry-run preview pins
it, and a versionless envelope refuses BEFORE the write.

New pure helpers in `core/lists.py`: `build_list_create_payload`,
`build_list_attributes_update`, `observed_version`, `list_detail`
(and the never-raising `_verify_name_in_roster` for create-verify).
Tests: `tests/test_lists.py` (+23 unit tests), `tests/test_cli_lists_paths.py`
(+12 CLI contracts — preview/act for each command, blank-name refused before
login, exclusive `--archive/--unarchive`, unknown list, versionless-refused)
and `tests/test_lists_workflow.py` (+5 workflow tests against the extended
state-machine fake — full create → show → rename → archive → delete
lifecycle, stale versions refused by the gate, items surviving a list rename,
and a CLI E2E driving the real Click command tree against the fake).
Suite: 2061 → **2111** pass; coverage 97.3% → **97.4%** (gate unchanged ≥87%).
`core/lists.py` stays at **97%**.

## Added in 0.17.0 — `echos sounds` / `echos set-default-sound` (per-Echo alarm/timer sounds)

alexapy wraps the Echo **notification-sound** surface — the alarm/timer sound
a speaker plays: `get_notification_sounds` (the per-Echo catalog over
`/api/notification/sounds`, which also rides on `softwareVersion`),
`get_default_notification_sound` (the current default, per alert type) and
`set_default_notification_sound` (the write) — but the harness exposed none of
them. 0.17.0 wires all three as `echos sounds` (read; whole roster by default
— one summary row per Echo, a device Amazon cannot answer for shows `None`
rather than disappearing; one device by name/serial for the full catalog with
the current default marked `default: true`) and `echos set-default-sound`
(write; `--type alarm`/`--type timer` picks the catalog, sound matched by id
first then display name; dry-run by default, `--yes` to execute, verified by
re-read with the three-valued `ok`).

New module `core/sounds.py` (pure helpers: `normalize_alert_type` /
`flatten_sound` / `sound_rows` / `find_sound` / `observed_default` /
`verify_default_sound` / `summary_row` / `detail`; wrappers `fetch_sounds` /
`set_default_sound`, faked at `AlexaAPI`). Tests: `tests/test_sounds.py`
(37 unit tests — alert-type validation, the nested/flat `soundId` shapes,
id-then-name resolution with ambiguous/unknown/blank refusals, verify
semantics, roster-vs-detail reads, the write path) and
`tests/test_cli_sounds_paths.py` (11 CLI contracts — roster read,
single-device read, `--type` pass-through, dry-run preview, `--yes`
execution, blank sound refused before login with and without `--yes`, and
the read → set → read workflow). Suite: 2013 → **2061** pass; coverage 97.3%
(gate unchanged ≥87%).


## Added in 0.16.0 — `echos equalizer` / `echos set-equalizer` (per-Echo bass/mid/treble)

alexapy wraps the Echo **equalizer**` — `/api/equalizer/<serial>/<type>`, the
Sound-settings sliders of the Alexa app: three signed bands, each an integer
−6..+6 — but the harness exposed neither call. 0.16.0 wires both as
`echos equalizer` (read; whole roster by default, one device by name/serial;
a device with no equalizer shows `None` bands rather than disappearing) and
`echos set-equalizer` (write; **all three bands required** because Amazon
zeroes any band left out; dry-run by default, `--yes` to execute, verified by
re-read with the three-valued `ok`).

New module `core/equalizer.py` (pure helpers: `normalize_band` /
`equalizer_row` / `resolve_equalizer_target` / `observed_bands` /
`verify_equalizer`; wrappers `fetch_equalizer` / `set_equalizer_bands`, faked
at `AlexaAPI`). Tests: `tests/test_equalizer.py` (26 unit tests — band
validation, row/observed/verify semantics, target resolution, the wrappers)
and `tests/test_cli_equalizer_paths.py` (14 CLI contracts — roster read,
single-device read, dry-run preview, `--yes` execution, out-of-range / partial
/ fractional bands refused before login, dry-run parity, and the read → set →
read workflow). Suite: 1963 → **2003** pass; coverage 97.2% (gate unchanged
≥87%).

## Added in 0.15.0 — `auth enroll` (device-credential enrollment)

alexapy 1.34 ships `secureauth` (the "alexa-auth-redesign"): a paste-URL PKCE
flow that signs you in on Amazon's own pages (no CLI-side password, no
proxy) and exchanges the redirect's authorization code for **durable device
credentials** — refresh token + `mac_dms`. The harness wires it as the
fourth auth path, `auth enroll`:

- `tests/test_enroll.py` — the core unit half: the two domain gates
  (session-region allow-list, then alexapy's narrower enrollment list —
  a session-valid but non-enrollable region is refused before a browser
  round-trip), the version guard (an alexapy without `secureauth`
  produces the actionable upgrade error, and the domain fallback list),
  flow state round-trips (verifier preserved, chmod 0600, garbage/missing
  refused), `code_from_redirect` (the maplanding contract — https, the
  right `/ap/maplanding` path and domain, a code present), `flow_row` /
  `credentials_row` (**secrets never echoed** — the refresh token is
  reduced to `has_refresh_token`), the credentials file (round-trip,
  owner-only chmod, `saved_at` metadata stripped back to the dataclass's
  own fields), `register_code` against a faked aiohttp session (success
  body → the right credentials; the caller's session never closed; the
  wrapper's OWN session always closed, on failure too), garbage HTTP
  answers wrapped in one error type, `activate_credentials` against a
  faked `AlexaLogin` (mint → verify → save, close always; exchange refusal
  aborts before any cookie is saved; empty email refused), and the pure
  `enrollment_summary` composition.
- `tests/test_cli_enroll_paths.py` — the CLI contracts: the one-shot
  happy path (`--json --email --redirect-url`), `--json`-never-prompts
  (needs email + redirect up front), the interactive paste prompt, the
  unsupported-region refusal (no core coroutine launched, nothing
  written), phase 1 (`--start`: URL + state file, owner-only, verifier
  never in stdout, zero network), phase 2 (`--finish`: resumes the saved
  state, its domain wins, state file deleted on success; refuses when no
  enrollment is in progress or the state is garbled), secrets never
  reaching stdout, the credentials file written 0600, and an unverified
  session reported honestly (`logged_in: false`) with a non-zero exit.
  A profile-isolation autouse fixture keeps the suite off the invoking
  user's real config dir.

## Added in 0.14.0 — the notification-volume surface

`echos notification-volume` (read) and `echos set-notification-volume`
(write) expose alexapy's `get_notification_states` / `set_notification_volume`
— the "Alarms, Timers, and Notifications" volume each Echo plays alerts at,
previously reachable only in the Alexa app:

- `tests/test_echo_state_reads.py` (notification-volume section) —
  `notification_volume_rows` (envelope *and* bare-list shapes, junk entries
  skipped, serial→name join, empty payloads empty), `normalize_notification_volume`
  (whole numbers 0–100 only: fractions like `30.5` refused rather than
  rounded, NaN/inf/bools/non-numeric refused, in-range ints and strings
  accepted), `resolve_notification_target` (name/serial match, unknown target
  refused **listing the account's device names**), `notification_request`
  (the exact PUT body; a record missing serial/deviceType/softwareVersion
  refused — the URL path embeds all three), `observed_notification_volume`
  (three-valued verify read: junk volume → `None`), and the async
  `fetch_notification_states` / `set_notification_volume` against a faked
  `AlexaAPI`: login passed through, the record's exact fields in the write,
  verify-by-reread (`ok` True when Amazon agrees, False when it differs,
  `None` when the verify read answers nothing), refusal of unknown devices /
  bad levels / half-addressable records **before any write**.
- `tests/test_cli_notification_volume_paths.py` — `echos notification-volume`
  (account rows, per-device filter, unknown-device abort) and `echos
  set-notification-volume` (dry-run preview with the normalized integer,
  `--yes` executes and reports the verified row, bad levels refused **before
  `_login`** identically with and without `--yes`, non-numeric levels refused
  by Click's own type, and the read → set → read workflow on one stubbed
  session consuming every staged answer).

## What the tests cover

Unit tests (per-module files under `tests/`):

- `test_notifications_edit.py` — the whole-record edit contract
  (pause/resume/reschedule/snooze/`repeat`), resolution by id-or-label with
  ambiguity refusal, timezone recomputation, verify semantics (`ok` True/False/
  None), and the **recurrence** helpers: `normalize_recurrence` /
  `normalize_recurrence_days` vocabularies, `build_recurrence_update`
  (set/weekly-with-days/clear, refusals), plan/apply round-trips.
- `test_pure_builders.py` — alarm/timer/reminder creation payload builders,
  row flatteners, group/routine/session pure helpers.
- `test_smarthome.py`, `test_media.py`, `test_endpoints.py`,
  `test_sequences.py`, `test_kids.py`, `test_bluetooth.py`, `test_activity.py`,
  `test_appliances.py`, `test_formatting.py`, `test_device_ref.py`,
  `test_session.py`, `test_rename_bulk.py`, … — one file per core module's
  pure logic.
- `test_refine_surfaces.py` — the refine-round surfaces: `endpoints.
  gql_appliance_rows` (alexapy `get_devices_gql` flattening, incl. capability
  counting + non-dict skipping), `devices_meta.fetch_wake_word` (per-Echo
  `find_wake_word`: serial passed verbatim, `None` kept as `None`, first-online
  default), `background_url_problem` (https-only validation) and
  `set_background` (url verbatim, `ok` straight from alexapy's bool,
  `DeviceRef` binding), plus the CLI paths (`echos wake-word`, `echos
  background` dry-run/`--yes`/pre-login https refusal, `devices capabilities`).
- `test_security_fixes.py` — asserts the import block and redaction behaviour
  the security gate cares about.
- `test_auth_lifecycle.py` — the 0.7.0 session-lifecycle surface in
  `core/session.py`: `ping_row` (ok from a live body; empty/error/None
  refused), `session_ping` against a faked `AlexaAPI.ping`;
  `refresh_access_token` (refused without a refresh token — no network call
  attempted, expiry iso-timestamp reported on success, `None` on failure or a
  garbled `expires_in`); `cookie_paths_in_dir` (mirrors alexapy's
  `_cookiefile` list, email sanitized), `logout_plan` (present vs absent) and
  `logout_session` (removes every cookie file, `verified` from a fresh disk
  re-read, a directory squatting on the path reported as `failed` — never a
  silent success); `totp_row` (code pinned to an instant, `valid_for`
  windowing, empty/non-base32 secrets raise `AlexaSessionError`).

- `test_events.py` (0.13.0) — the **push-event stream** core:
  `websocket_url` (region allow-list reused, `dp-gw-na-js` for `amazon.com`,
  unknown region refused), `mac_dms_ready` (both halves required — one half
  or blank is "half-baked", never ready; a hostile login object returns False,
  never a traceback), `channel_name` (0x361/0x362/0x65 → handshake/events/
  heartbeat, hex-string + whole-float forms accepted, unknown stays reportable
  as raw hex, junk → `None`), `event_row` (type-safe flattening: content
  attribute or dict forms, `json_payload` preferred, submessage type carried,
  junk skipped as `None`), `filter_events`/`json_blob_row` (case-insensitive
  combinable selection reaching into payload JSON, pass-through returns a
  copy), `listen_summary`, `validate_listen_options` (defaults, refusals), and
  `listen_events` against a fake `WebsocketEchoClient` fed from a background
  task: rows collected + socket closed, junk skipped, `--max-events` cap,
  timeout, close-when-peer-didn't, a resistant close surviving cleanly,
  protocol failures landing in the summary `error`, and the up-front refusals
  (no `mac_dms`, no alexapy module — before any socket).

CLI/E2E tests (`test_cli_*.py`): every command's observable contract —
preview-by-default / act-on-`--yes`, argument validation **before** any login
or network call, `--json` output shape, and which core coroutine each command
invokes (via stubbed `_run`). The notification-edit file
(`test_cli_notifications_edit_paths.py`) also covers `notifications repeat`
and the `--repeat` flags of `add-alarm`/`add-reminder`.
`test_cli_auth_lifecycle_paths.py` (0.7.0) covers `auth ping` (row +
non-zero exit when dead), `auth refresh` (row + non-zero exit when the
exchange fails), `auth logout` (preview with `would_remove` + hint, the
`--yes` path runs the REAL filesystem delete and reports `verified`, a
blocked delete exits non-zero, the read-in-place `--cookie-dir` refusal, the
missing-email abort) and `auth totp` (six-digit code + validity, clean abort
on a bad secret), plus an end-to-end ping → refresh → logout workflow over
one cookie story.
- `test_smarthome.py` / `test_cli_smarthome_paths.py` (0.8.0 additions) — the
  **lock** surface: `lock_action` (verb mapping), `lock_state` (`lockState`
  out of a capability read, entity-scoped, `None` when Amazon reports nothing,
  non-string values ignored), `lock_verify` (three-valued: True/False —
  `JAMMED` is a False — and **`None` when the read answered nothing**), and the
  async pair against a fake `_static_request`: `set_lock_state` posts the
  exact `controlRequests` body (`lock`/`unlock`, `entityType: ENTITY`) via
  `PUT /api/phoenix/state`, survives a non-JSON body, raises on a missing
  response; `verify_lock_write` re-reads and reports `ok` from the fresh
  payload. CLI: both verbs preview by default, `--yes` executes write → verify
  (row carries `lockState` + three-valued `ok`), `ok: null` is never a silent
  pass, targeting/ambiguity/no-entityId refusals, `--all`, and a
  lock → unlock round-trip workflow.
- `test_smarthome.py` / `test_cli_smarthome_paths.py` (0.9.0 additions) — the
  **thermostat** surface: `normalize_scale` / `normalize_temperature` /
  `normalize_thermostat_mode` vocabularies (empty refused with "required",
  unknown refused with the alternatives), `plan_thermostat_change`
  (setpoint/adjust mutual exclusion, nothing-to-change refusal, `--mode` riding
  along, exact `targetSetpoint`/`targetSetpointDelta` parameter shapes),
  `thermostat_state` / `thermostat_mode_state` (entity-scoped reads out of the
  capability payload, `None` when Amazon reports nothing or the value is
  unparseable), `thermostat_verify` (three-valued; cross-scale comparison
  converts with ±0.5° slack; `--adjust` needs the pre-write setpoint or the
  verify is honestly `None`), and the async pair against a fake
  `_static_request`: `set_thermostat_state` posts the exact `controlRequests`
  body (`setTargetSetpoint` / `adjustTargetTemperature` with the value nested
  in the request entry, `setMode`, `entityType: ENTITY`) via
  `PUT /api/phoenix/state`, survives a non-JSON body, raises on a missing
  response; `verify_thermostat_write` re-reads and reports `ok` from the fresh
  payload. CLI: previews by default (actions listed), `--yes` executes write →
  verify (row carries the held `targetSetpoint`, `mode` and three-valued
  `ok`), all five parser-level validations fire BEFORE `_login`, targeting /
  unknown-device / no-entityId refusals, `--all`, the `ok: null` path, and a
  preview → `--yes` round-trip pinning that the executed actions are exactly
  the previewed ones.
- `test_scenes.py` / `test_cli_scenes_paths.py` (0.10.0 additions) — the
  **scenes** surface: `is_scene` (`SCENE`/`SMARTPLAY` markers, case-tolerant,
  string/list/tuple forms, junk refused without tracebacks), `scene_rows`
  (filter + case-insensitive name sort, the row shape, `HA` vs `native`
  source, entityless scenes kept visible with `entityId: null`), the exact
  `Activate` wire format (`scene_control_request`), `activate_verify`
  (three-valued from `controlResponses[].code`, case-insensitive, `None` when
  the response answers nothing — never a silent pass), `fetch_scenes` (the
  endpoints read filtered to scenes) and the async `activate_scene` against a
  fake `_static_request` (exact `PUT /api/phoenix/state` body, non-JSON body
  → `ok: None`, missing response raises). CLI: `scenes list` (sorted rows,
  read-only, empty account), `scenes activate` preview by default with the
  `--yes` hint and no write coroutine in dry-run, `--yes` executes and reports
  the response-derived `ok`, appliance-id targeting, `--all`, the
  abort paths (ambiguity, unknown target, non-scene device, no scenes on the
  account, `--all`+targets, no targets).
- `test_cli_events_paths.py` (0.13.0) — the `events` CLI contract:
  `events status` (`--json` readiness row + text render + the
  `--url`-selected gateway, a key-less session hinted at `re-authenticate`),
  `events listen` (read-only — never needs `--yes`, defaults `timeout`
  30 s honoured, `--timeout`/`--max-events` passed through, `--json` summary
  with events embedded, text summary + row table), the client-side filters
  (`--service`/`--channel`/`--contains` on what was collected, `filters`
  reported), a socket failure reported verbatim in `error`, every
  `--timeout`/`--max-events` refusal firing BEFORE `_login`, and the
  status → listen workflow on one session.

`test_cli_refine_paths.py` closes the remaining CLI-layer gaps: both
`auth login` flows (scripted + guided proxy) and `auth import-pickle` success,
bulk `rename --pattern` / `--map` and single renames (dry-run + `--yes`),
`devices prune` / `delete --entity|--name --verify` (incl. native warnings),
`duplicates`, `discover --yes`, `echos list/bluetooth`, group create/add/
remove/set/delete execute paths (incl. `--device` display-name resolution),
routines and notifications execute paths, `announce`/`speak`/`dnd` under
`--yes`, the REPL loop (help / blank / unknown command / `exit` / `quit` /
Ctrl-C), `main()` + `python -m cli_anything.alexa`, and the ReplSkin banner /
history bootstrap / colour detection / prompt-toolkit fallbacks.

Workflow coverage: the apply path is asserted to feed the **planned** payload
verbatim into `apply_update`/`create_notification` (the dry-run and the
`--yes` run are the same plan), and the verify re-read pins the final `ok`.

- `tests/test_activity.py` — plus the 0.11.0 **selective clear** layer:
  `parse_ids` (comma/whitespace splitting, order-preserving dedupe, refusal of
  an empty selection), `id_preview_rows` (ids-only previews never guess),
  `plan_clear` (filter selection reusing the `activity history` predicates,
  id-less rows never selected, explicit ids overriding, empty selection as a
  valid answer), `delete_envelope` (three-valued per-id verdict: 200 → True,
  404 → False, anything else/no answer → `None`), `selective_clear_summary`
  (clean / refused-with-the-app-remedy / unconfirmed-with-the-
  re-check-with-`records` remedy / mixed), and the async pair against a fake:
  `delete_activities` sends one URL-quoted `DELETE /api/activities/<id>` per
  id, `apply_clear` executes a plan and reports nothing extra.
- `tests/test_cli_activity_clear_paths.py` — the selective `activity clear`
  CLI contract: the bulk path unchanged (preview needs no fetch; `--yes`
  still routes to `clear_history`), every mode conflict refused **before**
  `--login` (`--items` vs selective, `--ids` vs `--device/--contains`,
  `--limit` without a filter, an empty `--ids`), the ids preview that never
  fetches, the filter preview that fetches but never deletes (pass-through
  `--limit`, default 100), preview → `--yes` executing **exactly the ids the
  preview advertised**, device+contains combined, "nothing matched" reported
  rather than deleted-into, partial refusal / unconfirmation reporting, and
  the companion filter options on `activity records`.
- `tests/test_lists.py` — the `lists` surface's pure half (list/item row
  flattening, `find_list`/`resolve_item` with ambiguity refusal, the
  add/update payload builders, `add_verify_summary`'s three-valued report)
  and the network wrappers against a fake `_static_request`: the **www
  subdomain** every lists call must ride, path/limit/`nextToken` shapes,
  pagination clamping, non-JSON/missing-response errors, and every write's
  payload + version gating + verify semantics (`ok` True/False/None,
  `verified` from absence). The 0.18.0 whole-list half is here too:
  `build_list_create_payload` / `build_list_attributes_update` /
  `observed_version` / `list_detail`, plus `show_list` / `create_list` /
  `edit_list` / `delete_list` wrappers (route fakes for the create and
  `/<id>/fetch` envelopes).
- `tests/test_cli_lists_paths.py` — every `lists` command's observable
  contract: reads, dry-run previews (list id + item id + **the version the
  `--yes` run will send** + payload), `--yes` execute paths (which core
  coroutine, with which args), `--status` validation **before** login, and
  unknown list/item refusals. 0.18.0: `lists show` / `create` / `set` /
  `delete` paths — blank name refused before login, exclusive
  `--archive/--unarchive`, nothing-to-change refusal, versionless-envelope
  refusal, and the create preview sending **zero** reads.
- `tests/test_lists_workflow.py` — multi-command workflows against a
  state-machine fake of the v2 lists API: the add → items → check → rename →
  remove round-trip, **stale-version refusal** (a concurrent edit bumps the
  version; the API answers non-JSON and the module raises), ambiguous list
  names never writing, pagination across pages, and the
  "added but off page 1" verify `null`. 0.18.0 extends the fake with the
  whole-list routes (create / `/<id>/fetch` / version-gated PUT/DELETE,
  including a `stale_fetches` hook that simulates a concurrent app edit
  landing between the version read and the write) and adds the
  create → show → rename → archive → unarchive → delete lifecycle, stale
  gate refusals for list edits, items surviving a list rename, and a **CLI
  E2E** driving the real Click command tree (preview pinned versions, then
  the `--yes` act) against the same fake.

## Not covered (known gaps)

- No live-account validation of `notifications repeat` yet — see
  `reports/outcome.md` and the SOP (`CLAUDE.md`) "assumptions worth checking
  live" section for the field shapes to confirm against a real account.
