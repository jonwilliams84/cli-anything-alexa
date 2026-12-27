# cli-anything-alexa

A `click`-based CLI + interactive REPL for managing **Amazon Alexa** over the
unofficial Alexa web API (the app's private endpoints), built on
[`alexapy`](https://pypi.org/project/alexapy/). Sibling of
`cli-anything-homeassistant` / `cli-anything-zigbee2mqtt` — same profile/JSON/
REPL pattern. **Python 3.10+** (a fresh proxy/scripted login round-trips its own
cookie on 3.10+; **3.14 is needed only to `import-pickle` a 3.14-written cookie**
— see Python-version note below). Every command supports `--json`. Primary auth
is a **browser-proxy login** that needs no Home Assistant.

## Layout
- `cli_anything/alexa/alexa_cli.py` — the Click CLI + REPL; all command wiring. Entry point `main`.
- `cli_anything/alexa/core/` — one module per surface:
  - `appliances.py` — **pure** logic: applianceId→entity parsing, whitelist load, prune planning. No deps. Unit-tested.
  - `enroll.py` — **device-credential enrollment** (0.15.0, alexapy ≥1.34 `secureauth`: `EnrollmentFlow`/`DeviceCredentials`): the paste-URL PKCE flow behind `auth enroll` — `new_flow`/`restore_flow`/`code_from_redirect`/`flow_row` (pure; the URL is alexapy's own), `save_flow_state`/`load_flow_state` (the chmod-0600 `enrollment.json` two-phase bridge), `save_credentials`/`load_credentials` (`credentials.json`, owner-only, `saved_at` metadata stripped on load), `register_code` (the code-for-credentials exchange on an aiohttp session) and `activate_credentials` (oauth material → `AlexaLogin` → `exchange_token_for_cookies` → `test_loggedin` → `save_cookiefile`), plus `enrollment_summary`/`credentials_row` (secret-free rows).
  - `formatting.py` — **pure** table/cell rendering. Unit-tested.
  - `session.py` — `alexapy.AlexaLogin` wrapper: **proxy browser login** (`proxy_login`, the primary `auth login` path — starts `AlexaProxy`, prints the access URL, polls `test_loggedin`, `finalize_login` → cookie + chmod 0600, always `stop_proxy`), scripted login (`fresh_login`, headless/CI fallback, TOTP via `set_totp`), cookie import, load/validate, csrf header, `proxy_access_url` (pure), **`account_info`/`account_row`** (`/api/users/me` — who the cookie is logged in as, behind `auth whoami`), and the **session-lifecycle surface** (0.7.0): `session_ping`/`ping_row` (`AlexaAPI.ping` `/api/ping` — the app's own health check, behind `auth ping`), `refresh_access_token`/`refresh_row` (`AlexaLogin.refresh_access_token` OAuth token exchange, behind `auth refresh`), `cookie_paths_in_dir`/`logout_plan`/`logout_session` (deletes every cookie file alexapy keeps — `.storage` JSON jar + pickles + legacy txt — verified from a fresh disk re-read; refused read-in-place, behind `auth logout`) and `totp_row` (standalone TOTP code via pyotp, behind `auth totp`; `totp_secret_for_pyotp` zero-extends short (80-bit Amazon) secrets to the 112-bit minimum pyotp 2.10+ enforces — identical codes, since HMAC zero-pads sub-block keys). `alexapy` imported lazily so the CLI loads without it.
  - `devices.py` — appliance list + raw `DELETE /api/phoenix/appliance/<id>` + raw `POST /api/phoenix/discovery` (discover).
  - `endpoints.py` — **canonical `endpoints` GraphQL query** (id + applianceId + manufacturer + display name + enablement) and all the pure resolution it powers: target resolution (applianceId→endpoint-id→exact-name→normalized-name, ambiguity-aware), entity/name resolvers, duplicate detection, `device_rows` filtering, `setEndpointFriendlyName` (rename) variables builder, **bulk/pattern rename planning** (`parse_sed`/`apply_sed`/`plan_pattern_renames`, `parse_rename_map`/`plan_map_renames`, `apply_renames`), **DACS speakable-name validation** (`speakable_name`/`is_speakable`/`speakable_warning`/`is_dacs_error`), the **native-delete warning + re-sync verify** predicates (`native_delete_warning`, `reappeared_after_delete`) and the **per-appliance detail read** (`gql_appliance_rows`/`fetch_appliance_details` — alexapy's own `get_devices_gql` query, the only one returning applianceTypes/capabilities/model/connectedVia/entityId; read-only enrichment, NOT a resolution source). Network via `_static_request`; pure logic unit-tested.
  - `device_ref.py` — **pure** adapter: raw `get_devices()` dict → the *attribute* surface alexapy's device-bound methods read off `self._device`. Unit-tested against the alexapy contract.
  - `devices_meta.py` — physical Echo devices (announce/dnd/media/routine targets) + the static state reads: bluetooth pairings, wake words (account-wide **and** per-Echo via `fetch_wake_word`/`AlexaAPI.find_wake_word`), DND status, **device preferences** (`timeZoneId`/locale/units — the timezone a notification edit needs) and **per-Echo wifi details** (pure row builders + thin fetchers) + the **Echo Show background write** (`set_background`, device-bound; `background_url_problem` refuses non-https BEFORE login because alexapy only warns about `http://` and posts anyway) + the **notification volume** surface (0.14.0: `fetch_notification_states` — the account-wide `get_notification_states` read behind `echos notification-volume` — and `set_notification_volume`, the per-Echo `set_notification_volume` PUT behind `echos set-notification-volume`, verified by re-read; see the notification-volume note below) + the **wake-word write** (0.20.0):
`fetch_wake_word_catalog` (the per-Echo per-locale catalog read behind `echos wake-word-catalog`, alexapy's `get_available_wake_words` — `/api/wake-words-locale`, a static call riding on serial+deviceType+softwareVersion like the sounds catalog, so a record missing any shows `words: None` rather than disappearing) and `set_wake_word` (the write behind `echos set-wake-word`). Rules worth keeping: **the words depend on the device model AND its locale, so they are only knowable from a fresh catalog read** (never a cached roster — the same freshness rule as the sound catalog), the word is folded case-insensitively to Amazon's upper-case form (`normalize_wake_word` — the PUT carries upper case while the reads answer lower), an unsupported word is refused BEFORE any write, alexapy's own set re-reads internally and answers a plain bool, so the CLI adds a one-shot **uncached** re-read and reports `ok` three-valued via `verify_wake_word` (`True`/`False`/`None` could-not-check), and the pure helpers (`normalize_wake_word`/`resolve_wake_word`/`observed_wake_word`/`verify_wake_word`) are unit-tested with the wrappers faked at `AlexaAPI`.
  - `media.py` — Echo transport (`play`/`pause`/`next`/`previous`/`forward`/`rewind`/`stop`), volume, shuffle/repeat, `play_music`, and the `get_state` player read. Pure volume/provider/player-row helpers unit-tested.
  - `equalizer.py` — the **Echo equalizer** (0.16.0): per-Echo bass/mid/treble over `/api/equalizer/<serial>/<type>`, the Sound-settings sliders of the app — the one speaker-sound surface alexapy wraps that the harness exposed nothing for until now. alexapy's calls are **static** (login + serial + deviceType, like the notification-volume surface, NOT a `DeviceRef` path): `fetch_equalizer` (roster-wide read, one short GET per device; a device with no equalizer shows `None` bands rather than disappearing) and `set_equalizer_bands` (the write). Rules worth keeping: **all three bands always sent** (Amazon zeroes any band left out — a partial write would silently flatten the others to 0, so the CLI requires all three), **integer −6..+6 per band** (`normalize_band` refuses fractions and bools before `_login`, mirroring alexapy's own range guard), the write is verified by **re-read** of the same document with the three-valued `verify_equalizer` (`True` agreement / `False` differs / `None` could not check), and the pure helpers (`normalize_band`/`equalizer_row`/`resolve_equalizer_target`/`observed_bands`/`verify_equalizer`) are unit-tested with the wrappers faked at `AlexaAPI`.
  - `sounds.py` — the **Echo notification sounds** (0.17.0): the alarm/timer
    sound catalog + per-Echo default — alexapy's three static calls
    (`get_notification_sounds` / `get_default_notification_sound` /
    `set_default_notification_sound`) behind `echos sounds` and
    `echos set-default-sound`. Rules worth keeping: the catalog read rides on
    **softwareVersion** too (a record missing it cannot be asked and shows
    `None` in the roster rather than disappearing), sound ids are only
    knowable from the catalog so the write resolves its target against a
    **fresh** `get_notification_sounds` read (never a cached row, same
    freshness rule as the version-gated lists), a name shared by two ids is
    **ambiguous and refused**, the write answers `True` whenever a response
    exists so it is verified by **re-read** with the three-valued
    `verify_default_sound`, and the pure helpers
    (`normalize_alert_type`/`flatten_sound`/`find_sound`/`observed_default`/
    `verify_default_sound`/`summary_row`/`detail`) are unit-tested with the
    wrappers faked at `AlexaAPI`.
  - `notifications.py` — alarms/timers/reminders: list + pure payload builders + POST/PUT/DELETE, **plus the edit surface** (`pause`/`resume`/`reschedule`/`snooze`/`repeat`): pure resolution by id-or-label, whole-record PUT builders, local wall-clock (`originalDate`/`originalTime`) recomputation in the Echo's own timezone, **recurrence** (`normalize_recurrence`/`normalize_recurrence_days`/`build_recurrence_update` — the `recurringPattern` + `rRuleData.byWeekDays` fields, created via `add-alarm/add-reminder --repeat` and edited/cleared via `notifications repeat`), the `plan_update` → `apply_update` split (dry-run prints the `change` diff, `--yes` applies that same plan) and the re-read verify. Pure half unit-tested.
  - `routines.py` — behaviors list (with trigger utterance + best-effort `action_targets` summary) + trigger (device-bound `run_routine`). **Routine EDITS are not API-supported — Alexa-app-only** (see note below).
  - `control.py` — announce (`send_announcement`, chime + fan-out) + **speak** (`send_tts`, no chime, one speaker) + **push** (`send_mobilepush` / `send_dropin_notification` — lands in the Alexa APP, silent on the speakers) + dnd. Pure `normalize_push` unit-tested.
  - `smarthome.py` — smart-home **state reads + actuation** over `/api/phoenix/state`: `get_entity_state` (read) and `set_light_state` (the *generic* control call — a plug is a light with no brightness) + Guard (`static_set_guard_state`) + **locks** (`set_lock_state`/`verify_lock_write` — `Alexa.LockController` `lock`/`unlock` controlRequests via `AlexaAPI._static_request`, behind `devices lock`/`devices unlock`, verified by re-read) + **thermostats** (0.9.0: `set_thermostat_state`/`verify_thermostat_write` — `setTargetSetpoint`/`adjustTargetTemperature`/`setMode` controlRequests built locally (alexapy's builder has no thermostat actions) and sent via `_static_request`, behind `devices temperature`, verified by re-read; `--adjust` is verified against the *pre-write* setpoint read just before the PUT; cross-scale verify converts with ±0.5° slack). Pure capability-state decoding / colour+brightness/lock/thermostat validation unit-tested.
  - `scenes.py` — **smart-home scenes** (0.10.0): the app's scene buttons, over the same phoenix `controlRequests` PUT the locks/thermostat surface uses — `Activate` is the one `Alexa.SceneController` verb and alexapy ships no builder for it, so the request is built locally and sent via `AlexaAPI._static_request`, addressed by **entityId** (`PUT /api/phoenix/state`, behind `scenes list` / `scenes activate`). Detection is pure (`is_scene` — `applianceTypes` carries `SCENE` or `SMARTPLAY`; string-tolerant), rows are sorted + keep entityless scenes visible (`scene_rows`), the wire format is its own pure builder (`scene_control_request`) and `ok` is three-valued **read off the response itself** (`activate_verify` — `controlResponses[].code`, `None` when it answers nothing) because a scene is instantaneous: no held state, no verify re-read. Pure half unit-tested; network via `_static_request`, faked in tests.
  - `sequences.py` — the **behaviour** surface (`POST /api/behaviors/preview`): `run_command` (`run_custom` — literal text through Alexa's own parser), `run_sequence` (`Alexa.*.Play`), `run_skill`, `play_sound`, plus the sequence/sound catalogs. Pure normalisers unit-tested.
  - `activity.py` — voice **history**: privacy records (`get_customer_history_records`, the only feed with BOTH halves of a turn), legacy `/api/activities` (ids + status), `get_last_device_serial`, `clear_history` (irreversible), and the **selective clear** (0.11.0): `parse_ids`/`plan_clear` (id selection reusing `filter_rows`), `delete_activities` (one `DELETE /api/activities/<id>` per id, mirroring alexapy's own loop) and `selective_clear_summary` (three-valued per-id results) behind `activity clear --device/--contains/--ids`; `activity records` gained the same filters. Pure logic unit-tested.
  - `bluetooth.py` — Echo **bluetooth writes**: `set_bluetooth` (connect an already-paired sink) + `disconnect_bluetooth` (all sinks). Pure MAC canonicalisation / per-Echo pairing extraction / target resolution unit-tested.
  - `kids.py` — **Amazon Kids / child mode**: household child profiles (`get_child_profiles`), per-Echo state (`get_child_mode` + `get_device_child`) and the assign/unassign writes (`enable_child_mode`/`disable_child_mode`). Pure profile flattening / child resolution / status rows unit-tested. **Every write re-reads and reports `ok` from the verify**, because the writes return `None` either way (see the note below).
  - `lists.py` — **shopping & to-do lists** over `/alexashoppinglists/api/v2/...` on Amazon's **www** host (alexapy doesn't wrap it — the calls ride `AlexaAPI._static_request(..., sub_domain="www")`, the same reuse-the-helper lesson as the groups GraphQL host): list + item reads (items fetch is paginated via `nextToken`, page max 100) and the four item writes — add (`KEYWORD` items), check/uncheck, rename, delete. **Writes are version-gated**: PUT/DELETE URLs must carry the item `version` as read, so edits read the item fresh (never from a cached row) and dry-run previews pin the version the `--yes` run will send. **Writes report nothing useful, so every write re-reads**: add reports each name's status from a fresh page (`null` = "not on page 1 of a long list yet", deliberately NOT failure), check/uncheck/rename report `ok` from what Amazon holds (`None` when the item left page 1), delete reports `verified` from absence. **Whole-list management (0.18.0)** — the app's create/rename/archive/delete list buttons, riding the same host one level up (the `create_list`/`get_list`/`update_list`/`delete_list` endpoints): `show_list` (the `/<id>/fetch` envelope: type, archived flag, version, `totalActiveItemsCount`), `create_list` (POST, verified via a fresh roster read — `verified: true` when listed, `null` when the roster lags, never false), `edit_list` (rename + archive-restore via a version-gated PUT, verify three-valued from a fresh envelope) and `delete_list` (version-gated DELETE, verified by absence from a fresh roster). The list version's **gating source is the `/<id>/fetch` envelope** (`observed_version` reads top-level then `listInfo.version`; a versionless envelope refuses BEFORE the write). The roster may not list archived lists — resolve by id then. Pure half unit-tested (`build_list_create_payload`/`build_list_attributes_update`/`observed_version`/`list_detail` + the item helpers); network faked at `_static_request` and driven end-to-end by a state-machine fake (`tests/test_lists_workflow.py`, incl. the CLI E2E).
  - `events.py` — Amazon's **push-event stream** (0.12.0 module, 0.13.0 CLI wiring): the one surface that is PUSH rather than pull. After login Amazon keeps a WebSocket open on `wss://dp-gw-na.<domain>/tcomm/` (`dp-gw-na-js` on `amazon.com`) and pushes device events out live. Thin wrapper over alexapy's own `WebsocketEchoClient` (the TWIG binary protocol is NOT re-implemented); pure helpers `websocket_url`/`mac_dms_ready`/`channel_name`/`event_row`/`filter_events`/`json_blob_row`/`listen_summary`/`validate_listen_options`/`client_available` are unit-tested, and `listen_events` is exercised end-to-end against a fake `WebsocketEchoClient` fed from a background task (so cap/timeout/always-closes behave as they do against the real peer). `events status` (readiness, no socket) and `events listen` (collected + client-side `--service/--channel/--contains` filters; **read-only — no `--yes`**) are the CLI surface; a login without `mac_dms` is refused BEFORE any socket opens.
  - `groups.py` — device-groups (rooms) over **GraphQL** `/nexus/v1/graphql`: list/create/add/remove/set/delete, **including nested child groups** (`--child-group`, the rollup pattern). Pure variables-builders (member + `childDeviceGroupIds`) + name-normalize/lookup + entity→endpoint + child-group name→id resolution are unit-tested; network goes via `AlexaAPI._static_request`.
  - `multiroom.py` — **whole-home audio** (0.19.0): the app's "Speaker Groups" screen — multiroom music groups over the WHAFES host (thin wrapper over alexapy's five static calls, `get_multiroom_music_groups` / `get_multiroom_grouping_devices` / `get_multiroom_spaces` / `create_multiroom_music_group` / `delete_multiroom_music_group`), behind `multiroom groups` / `devices` / `spaces` / `create` / `delete`. Rules worth keeping: create inputs are only knowable from **fresh reads** (member serials from the grouping-devices read, the `spaceId` from the spaces read — the same freshness rule as the sound catalog / version-gated lists, never a cached roster), `create_plan` refuses everything that needs no network (blank name/member/space, the 2..10 member bound alexapy enforces) BEFORE login identically with and without `--yes`, the dry-run preview pins the member targets + space verbatim, create `ok` is three-valued (True when alexapy's own post-create re-read IDENTIFIED the new group; None otherwise — a refusal is never reported as success), the delete resolves against a fresh groups read and surfaces alexapy's verified-by-absence bool verbatim, and every read answering `None` is an explicit ValueError (an empty table would read as "no groups"). Pure half unit-tested (group_row/device_rows/space_rows/resolve_group/resolve_space/resolve_members/build_member_payloads/create_plan); wrapped and driven end-to-end against a state-machine fake (`tests/test_multiroom_workflow.py`, incl. the CLI E2E).
  - `project.py` — local profile (`~/.config/cli-anything-alexa/config.json`).
- `cli_anything/alexa/utils/repl_skin.py` — shared cli-anything REPL skin.
- `cli_anything/alexa/skills/SKILL.md` — packaged agent skill manifest.
- `tests/` — pytest: pure logic, the async wrappers against a fake `AlexaAPI`, and every CLI command path (no alexapy traffic / no live account).

## Build / test / run
```bash
pip install -e .                                    # console script
pip install -e '.[test]' && python3 -m pytest tests/ -v
cli-anything-alexa auth login                       # guided browser-proxy login (no HA)
cli-anything-alexa auth status
cli-anything-alexa devices list --json
```

## Conventions / gotchas
- **alexapy is async**; the CLI wraps each call in `session.run_async` (`asyncio.run`).
  Device-level ops (announce/dnd/run_routine) are alexapy *instance* methods
  (`AlexaAPI(device, login)`); graph/notification reads are *static* (`login` arg).
- **Auth = browser-proxy login (primary).** `auth login` with no `--password`
  runs `session.proxy_login`: it starts `alexapy.AlexaProxy`, prints a local
  URL, the user completes Amazon's own pages (captcha/2FA native), then we poll
  `login.test_loggedin()` and `finalize_login()` to persist the cookie. No HA.
  `--password [--otp-secret <base32>]` selects the scripted/headless fallback
  (`fresh_login`, TOTP via `login.set_totp`). `auth import-pickle` (reuse HA's
  `alexa_media` pickle) is a documented convenience, not the default.
- **Auth = device enrollment too (0.15.0).** `auth enroll` wires alexapy
  ≥1.34's `secureauth` module (`core/securauth` → `core/enroll.py`, a thin
  wrapper, everything else pure here): the **paste-URL PKCE device
  enrollment** — the harness prints `flow.oauth_url` (Amazon's own login
  pages, captcha/2FA native), you paste back the `/ap/maplanding` redirect,
  and `EnrollmentFlow.async_register` exchanges the PKCE code for durable
  `DeviceCredentials` (refresh token + `mac_dms`), saved chmod 0600 as
  `credentials.json` under the config dir. The session half then reuses the
  stock `AlexaLogin` machinery (`oauth={refresh_token, mac_dms}` →
  `exchange_token_for_cookies` → `test_loggedin` → `save_cookiefile`) so the
  resulting cookie is byte-compatible with every other command. Rules worth
  keeping: **two domain gates** (`session.validate_region` first, then
  alexapy's own narrower `secureauth.ALLOWED_DOMAINS` — a session-valid but
  non-enrollable region must fail BEFORE a browser round-trip); the **flow
  state (PKCE verifier) is saved before anything is asked** and deleted on
  success (single-use secret material) so `--start`/`--finish` two-phase
  works and an interrupted run can resume; **no secret is ever echoed**
  (`credentials_row` reduces the refresh token to `has_refresh_token`);
  `--json` never prompts (email + `--redirect-url` up front); the cookie for
  an enrollment is minted on the **flow's own domain**, not the CLI's
  default region. `mac_dms` lands with the credentials, so enrollment
  directly enables `events listen`.
- **HA-cookie reuse: read IN PLACE, don't copy.** HA's `alexa_media` rotates
  the cookie constantly, so an `import-pickle` *copy* goes stale within seconds
  (`auth status` flips `logged_in` true→false mid-session). Global `--cookie-dir
  <path>` (env `CLI_ALEXA_COOKIE_DIR`) points alexapy's `outputpath` at that dir
  so it reads/writes the cookie **in place** at
  `<dir>/.storage/alexa_media.<email>.cookies` (alexapy ≥1.30 JSON jar; legacy
  `.pickle` still read) — HA's exact layout (alexapy's
  `_cookiefile[0]`). `--cookie-dir /config` ⇒ HA's live pickle. `make_outputpath`
  takes `create=False` for read-in-place so we never mkdir/write a foreign dir;
  `cookie_path_in_dir(dir, email)` is the pure path helper.
- **Cookie/config-dir resolved ONCE** via `session.resolve_config_dir(cookie_dir)`:
  `--cookie-dir` flag → `CLI_ALEXA_COOKIE_DIR` env → `$HOME/.config/...` (only if
  `$HOME` is a real dir) → stable `/tmp/cli-anything-alexa` fallback. The
  fallback fixes the in-container bug where an unset/`"/"` `$HOME` made
  `Path.home()` write and read disagree. `import-pickle`, `auth status`, and
  every live command use the SAME resolved dir.
- **Stale-auth auto-recovery (bounded).** `load_session`/`test_loggedin`: one
  `login()`, then if `test_loggedin` is False, **re-`load_cookie()` from disk and
  re-test** up to `STALE_RELOAD_ATTEMPTS` (=3) with a short sleep — recovers the
  HA rotation race. NEVER re-`login()` in a loop (repeated logins throttle
  Amazon's auth — observed live).
- **Python version, precisely:** a fresh proxy/scripted login pickles its
  cookie on the user's own Python and unpickles fine on that same Python — so
  **3.10+ is enough for normal use**. The `partitioned` Morsel attr (added to
  `http.cookies.Morsel` in 3.14) only breaks unpickle when reading a pickle
  written on a *newer* Python — i.e. **importing HA's 3.14-written pickle on
  ≤3.13** raises `CookieError: Invalid attribute 'partitioned'`. So 3.14 is
  required ONLY for `import-pickle` from a 3.14 source. CLI imports/tests run on
  any 3.10+.
- **Device-bound calls MUST go through `DeviceRef` — never hand alexapy the raw
  dict.** `AlexaAPI.get_devices()` returns plain JSON dicts, but every *instance*
  method dereferences its target as **attributes**: `self._device.device_serial_number`,
  `._device_type` (set_media/set_dnd_state/stop/bluetooth), `._device_family` +
  `._cluster_members` (`process_targets`, WHA fan-out), `._locale`
  (send_announcement/send_tts/run_routine). alexapy is written against Home
  Assistant's `AlexaClient` entity object, which has them. Passing the dict raises
  `AttributeError` **from inside alexapy** — and its `_catch_all_exceptions`
  decorator only converts connection/login errors and `raise`s everything else, so
  it surfaces as a raw traceback, not a friendly message. `core/device_ref.py`
  does the translation (and refuses a record with no `serialNumber`, which cannot
  be addressed at all). `tests/test_device_ref.py` pins the attribute list, so a
  future alexapy change fails a unit test instead of a live call.
- **Volume is a fraction, not a percentage.** alexapy's `set_volume` multiplies by
  100, so it wants **0.0–1.0**. The CLI takes the human 0–100 and converts once in
  `media.normalize_volume` (which also rejects NaN/inf — they slip past a naive
  range check). Validate in the command *before* `_login` so a bad number fails
  identically with and without `--yes`.
- **`announce` vs `speak`.** `send_announcement` plays Alexa's announcement tone
  and honours `targets` (fan-out to all devices). `send_tts` does not chime, and
  alexapy documents its `targets` as **non-functional** — Amazon ignores it — so
  `speak` binds `AlexaAPI` to the requested device rather than passing targets.
- **Routine EDITS are not the only Alexa-app-only surface** — see the routines
  note below; media/transport, by contrast, is fully API-driven.
- **Mutations are dry-run-by-default + require `--yes`** (prune, delete, run,
  notifications add/delete/repeat, announce, speak, push, dnd,
  devices on/off/light, guard set, media *, run *, echos connect/disconnect,
  echos set-notification-volume, echos set-equalizer,  activity clear). Mirror
  this when adding commands, and **normalise/validate BEFORE `_login`** so bad
  input fails identically with and without `--yes`.
- **`run command` is the escape hatch.** `AlexaAPI.run_custom` sends literal text
  through Alexa's own parser, so anything Alexa understands by voice is reachable
  without a typed command. It answers OUT LOUD and returns **no payload** — the
  intended pairing is `run command … --yes` then `activity history`. In
  `sequences.py`: unknown *ids* (`Alexa.*`, raw soundbank ids) pass through
  because Amazon keeps adding them; unknown friendly **names** are refused
  locally with the alternatives, because the API answers an unknown sequence with
  a generic failure. `normalize_queue_delay` returns **`None`** for "unspecified"
  and the wrappers then OMIT the argument — alexapy's default differs per call
  (0 for text/skill, 1.5 for sound/sequence) and flattening it would change
  behaviour.
- **Activity: two feeds, on purpose.** `activity history` uses the privacy view
  (`/alexa-privacy/apd/rvh/customer-history-records`) because it is the only one
  returning the **transcript of both halves** of a turn; `activity records` keeps
  the legacy `/api/activities` feed for its per-activity **ids** (the delete
  source) and status. Timestamps are epoch **ms** rendered as tz-aware UTC (a
  naive `fromtimestamp` would re-read them in the host's zone). `--hours` is a
  server-side query **window**, `--device`/`--contains` are client-side filters.
  `clear_history` returning `False` means Amazon **refused at least one entry**
  (404, nothing to delete) — report the clear as partial, never as clean.
- **Notification volume is a device setting, not a sound, and it is an integer.**
  The "Alarms, Timers, and Notifications" slider (`echos notification-volume` /
  `echos set-notification-volume`) is per-Echo and separate from the media
  volume `media volume` writes — an alarm at 0 explains "my alarm never made a
  peep" exactly like a muted speaker does. The 0.14.0 rules worth keeping:
  **whole numbers 0–100 only** (the device stores an integer percentage;
  `normalize_notification_volume` refuses fractions like `30.5` instead of
  silently rounding — the verify re-read could never equal what was asked, so
  rounding would be a lie), validated BEFORE `_login` per the harness-wide
  rule. The write is a **static** call (login arg, not device-bound) that
  embeds the record's `deviceType` + `softwareVersion` in the URL path AND the
  body — a record missing either is refused locally (`notification_request`).
  alexapy's success bool only means the HTTP response *existed*, so the
  executed write re-reads `get_notification_states` and reports three-valued
  `ok` from what Amazon holds (`True` agreement / `False` differs / `None`
  could not check), identically to the locks and Amazon Kids verifies.
- **Equalizer: all three bands or none of the story.** The bass/mid/treble
  sliders (`echos equalizer` / `echos set-equalizer`, 0.16.0) are three signed
  integers, −6..+6 per band. Amazon **zeroes any band left out** of the PUT, so
  the CLI requires all three — a partial write would silently flatten the
  others to 0 while reporting success. The 0.16.0 rules worth keeping: bands
  are integers (fractions are refused, not rounded — same reason as the
  notification volume; bools too, because `True` is an `int` in Python),
  validated BEFORE `_login` (the Click `IntRange` gives the UX message, the
  core `normalize_band` keeps the contract when called directly); the calls are
  **static** (login + serial + deviceType in the URL path, not device-bound);
  adevice with no equalizer (plug, display) ANSWERS with `None`/no dict and is
  shown with `None` bands rather than dropped from `echos equalizer`; and the
  write is verified by re-read with three-valued `ok`, exactly like the
  notification-volume write before it.
- **Alarm/timer sounds: ids are only knowable from the catalog.** The
  `echos sounds` / `echos set-default-sound` surface (0.17.0) targets one
  Echo's alarm or timer sound catalog. The id a write needs (`soundId` —
  sometimes nested `{"id", "providerId"}`, sometimes a bare string; both
  `displayName` and `name` appear) exists only in that Echo's
  `/api/notification/sounds` answer, which also rides on **softwareVersion**,
  so a write resolves SOUND against a *fresh* catalog read (never a cached
  row) and refuses a record missing any of serial/deviceType/softwareVersion
  before anything is sent. An id match wins (case-sensitive), then the
  display name case-folded; a name matching two ids is refused with both ids
  listed — guessing a default alarm sound is not a thing the CLI does. The
  write answers `True` whenever the HTTP response merely exists, so it is
  verified by re-reading the default-sound record with three-valued `ok`,
  exactly like the equalizer write before it.
- **Bluetooth: connect ≠ pair, and disconnect is all-or-nothing.**
  `set_bluetooth(mac)` (`pair-sink`) only *connects* a sink that is **already
  paired**; the pairing handshake is Alexa-app/voice-only. Amazon answers
  `pair-sink` for an unknown address with a bare `200` and does nothing, so
  `bluetooth.connect` resolves the target against the Echo's own
  `pairedDeviceList` and refuses locally (listing what *is* paired) rather than
  posting into the void. **The `address` string Amazon reported is what gets
  posted** — `normalize_mac` exists only so `aa-bb-…`/`AABB…`/`AA:BB:…` compare
  equal when *finding* the pairing. `disconnect_bluetooth()` drops **every**
  connected sink (no per-sink endpoint), so the row says `all`.
- **`push` is the silent channel.** `send_mobilepush` /
  `send_dropin_notification` land in the Alexa **app**, not on a speaker — the
  right default for scripted/overnight notifications, where `announce`/`speak`
  would wake the house. Both are still *device-bound* (they ride `send_sequence`),
  so they resolve an Echo through `DeviceRef` like everything else.
- **applianceId → entity:** HA appliances encode the entity as `..._<domain>#<object_id>`.
  `appliances.parse_entity_id` splits domain at the last `_` before `#`; object_id
  (after `#`) may contain underscores. Only `manufacturerName=="Home Assistant"` is HA-sourced.
- **Locks: the one alexapy method that doesn't exist, built from the ones that do.**
  All 58 public `AlexaAPI` methods are wrapped, and none of them is a lock write —
  so `devices lock`/`unlock` rides `AlexaAPI._static_request("put", login,
  "/api/phoenix/state", …)` (the groups/lists reuse-the-helper pattern) with the
  same `controlRequests` shape the light verbs and Guard arm already use:
  `{"entityId", "entityType": "ENTITY", "parameters": {"action": "lock"|"unlock"}}`.
  The write's response answers nothing useful, so every executed write re-reads
  `lockState` and reports `ok` from what Amazon holds — three-valued
  (`null` = the verify read answered nothing: unreachable or throttled, NEVER a
  quiet pass), exactly the kids/notifications verify semantics. `JAMMED` is a
  real state: reported verbatim, `ok: false` — never collapsed into UNLOCKED.
- **Thermostats: same builder gap as locks, same answer.** alexapy has no
  thermostat write either, so `devices temperature` builds the app's own
  `setTargetSetpoint` / `adjustTargetTemperature` / `setMode` controlRequests
  (value parameters ride INSIDE the request entry:
  `{"action": "setTargetSetpoint", "targetSetpoint": {"value": "21.0", "scale": "CELSIUS"}}`)
  and posts them via `AlexaAPI._static_request`. `--setpoint` and `--adjust`
  are mutually exclusive (the dry-run and the `--yes` run share
  `plan_thermostat_change`, validated BEFORE `_login`); `--mode` rides along.
  Verify semantics worth keeping: a relative `--adjust` is checked against the
  **pre-write** setpoint read just before the PUT (a failed pre-read →
  `ok: null`, the write still happens); a thermostat reporting in the other
  scale is still a valid answer — the verify converts (69.8 °F ≈ 21 °C, ±0.5°
  cross-scale slack vs ±0.05° same-scale). `ok: null` stays "could not check",
  exactly like the lock verify.
- **Voice deletion is per-id at the endpoint; the CLI exposes three shapes of ONE
  plan.** `clear_history` (alexapy) deletes the N-most-recent as a block, but the
  wire call is `DELETE /api/activities/<id>` — so `activity clear` also accepts
  `--device`/`--contains` (combinable: fetch the legacy feed, default `--limit`
  100, select with the SAME `filter_rows` predicates `activity history` uses) and
  `--ids` (explicit ids copied from `activity records`, which gained the same
  filter options). Modes are mutually exclusive and refused BEFORE `_login`; a
  `--limit` with no filter is refused. The preview is the executed selection: one
  `plan_clear` result, previewed dry-run and deleted by `apply_clear` under
  `--yes`; an empty match is reported (`matching: 0`) rather than treated as an
  error, and nothing is sent. Per-id delete responses are three-valued
  (`delete_envelope`: 200 → deleted, 404 → refused with the app-side remedy,
  anything else → **unconfirmed**: the id may still exist, re-check with
  `activity records`) — `cleared: true` only when EVERY id confirmed.
- **csrf header** required on every mutating raw call — `session.csrf_header(login)`
  pulls the `csrf` cookie off the authed aiohttp jar.
- **Never commit** the profile or cookie (gitignored — live Amazon session).
- **Device-groups = GraphQL**, not phoenix REST (`/api/phoenix/group` is dead — 401
  `'at' and 'ubid' values required`). Go through `AlexaAPI._static_request("post",
  login, "/nexus/v1/graphql", data={"query":..., "variables":...})` — it sets the
  correct nexus host/auth; do NOT hand-roll the host (the web host 401s for groups).
  Group id = `amzn1.alexa.endpointGroup.*`; member/endpoint id = `amzn1.alexa.endpoint.*`.
  Map HA entity→endpoint via the `endpoints` query (reuses `parse_entity_id`).
  **Two gotchas** (baked into `groups.py` + commented): (1) `memberDeviceIds` /
  `associatedUnitIds` are GraphQL `[String!]` — pass real Python lists so they
  serialize as JSON arrays; a lone `json.dumps`'d string is coerced to a 1-element
  list and the server **silently no-ops**. (2) Never send `associatedUnitIds` on
  **create** (BAD_REQUEST) — Alexa auto-associates the unit; create = friendlyName +
  memberDeviceIds only. Update uses `memberDeviceIdsUpdateOperation` ADD/REMOVE/REPLACE.
- **Canonical `endpoints` query = one source of truth** (in `endpoints.py`). It
  ties a device's three ids together: GraphQL **endpoint id** (`amzn1.alexa.endpoint.*`,
  used by groups + rename), **applianceId** (`legacyAppliance.applianceId`, used by
  phoenix DELETE; HA tail `_<domain>#<object_id>` decodes via `parse_entity_id`),
  and **display name** (`friendlyNameObject.value.text`). `manufacturerName=="Home
  Assistant"` ⇒ HA-sourced; anything else (Belkin/Tuya/…) is native (no HA entity →
  target it by display name).
- **Target resolution + ambiguity (rename / delete / groups --device).**
  `resolve_target` precedence: exact applianceId → exact endpoint id → exact
  display name → normalized display name. **A native + HA twin can share a name →
  >1 match → ABORT and list candidates** so the user disambiguates by id. The CLI
  helper `_resolve_one_or_abort` enforces this everywhere a name can resolve.
- **Rename = GraphQL `setEndpointFriendlyName`** (`input:{endpointId, friendlyName}`),
  by endpoint id (NOT applianceId). **Discover = raw `POST /api/phoenix/discovery`**
  (not GraphQL) on the web host with the csrf header → `200 {}`. Both dry-run+`--yes`.
- **Bulk rename = `--pattern 's/REGEX/REPL/[ig]'` or `--map <file>`.** `--pattern`
  applies a sed-style Python-`re` substitution (capture groups `\1`, flags `i`/`g`)
  to EVERY device's current name; the changed ones are the rename set. `--map` reads
  `current name => new name` (or `endpointId => new name`) lines (`#` comments).
  Both dry-run-by-default with a full `old -> new` preview table (the safety review
  for ~50 renames); no-ops (new==old) skipped; `--yes` executes (`apply_renames`
  captures per-entry errors so one bad name doesn't abort the batch). Single
  `devices rename <target> <new>` still works.
- **DACS rejects non-speakable rename names.** `setEndpointFriendlyName` validates
  through DACS and refuses hyphens / control chars → `"Invalid input. Invalid input
  from DACS"` (`errorCode BAD_REQUEST`). Proven: `"elt-k8s-1 Temperature"` refused,
  `"elt k8s 1 Temperature"` accepted. `speakable_name()` fixes it (hyphens→spaces,
  strip control chars e.g. a stray `\x05`, collapse whitespace); `--speakable`
  auto-applies it to all rename modes. Without `--speakable` the CLI pre-warns
  (`speakable_warning`) and `rename_endpoint` catches an actual DACS `BAD_REQUEST`
  (`is_dacs_error`) and re-raises a friendly `ValueError` suggestion, never the raw
  GraphQL blob.
- **Nested / child groups.** A group can contain other groups (the rollup pattern,
  e.g. "Downstairs" of room groups). `CreateDeviceGroupInput.childDeviceGroupIds:
  [String!]` and `UpdateDeviceGroupInput.childDeviceGroupIds: [String!]` +
  `childDeviceGroupIdsUpdateOperation: CollectionOperationOptions` (ADD/REMOVE/
  REPLACE) mirror the member fields. **SAME array gotcha — `childDeviceGroupIds`
  is a real `[String!]`; pass a Python list, never a `json.dumps`'d string (a lone
  string silently no-ops).** `--child-group "<name|id>"` on `groups create`/`add`/
  `remove`/`set` resolves by normalized group name → group id (`resolve_child_groups`,
  reusing `find_group`); the child-group field/op are OMITTED unless child ids are
  given, so member-only paths are unchanged. `groups list` shows each group's child
  groups (`childDeviceGroups{ id friendlyName{value{text}} }`).
- **Native devices re-sync — Alexa-only deletes don't stick.** A non-HA device
  (`manufacturerName != "Home Assistant"`) re-syncs from its cloud skill/bridge
  after deletion (proven: Tuya re-synced from Smart Life, Philips Hue from the
  bridge). `devices delete` **warns** (`native_delete_warning`) when a target is
  native, telling the user to remove it at source. `--verify` triggers a discovery,
  waits ~12s, re-queries `endpoints`, and reports which just-deleted devices
  **re-appeared** (`reappeared_after_delete`, by applianceId or normalized name) so
  the user knows which need source-side removal.
- **Reachability column SKIPPED (deliberate).** The `Endpoint` GraphQL type has
  `connections` / `endpointReports` / `enablement`. Only `enablement` introspected
  as a clean, consistently-present scalar enum (ENABLED/…), so `devices list`
  surfaces it as `enabled`; `connections`/`endpointReports` nested shapes were NOT
  consistently available on the live account, so a true online/reachability column
  was omitted rather than ship a flaky one.
- **Amazon Kids writes report NOTHING — so `kids.py` verifies.** `enable_child_mode`
  / `disable_child_mode` are declared `-> None` and wrapped in alexapy's
  `_catch_all_exceptions`, so a rejected request and a successful one are
  indistinguishable at the call site. The assign is also the ONE mutating call in
  this harness that does **not** use `session.csrf_header`: it rides the localized
  **parent-dashboard** host (`parents.amazon.co.uk`, `eltern.amazon.de` — alexapy's
  `_parent_dashboard_subdomain`) and authenticates with `ft-panda-csrf-token`
  echoed into `x-amzn-csrf`, seeded by GETting the onboarding page first. If that
  cookie is absent alexapy logs at **debug** and posts anyway, so a rejected assign
  is silent. Both writes therefore call `read_state` afterwards and set `ok` from
  what Amazon actually holds — mirror this for any future write whose API returns
  no result. Related: `get_child_mode` returns **`None` for "could not read"**,
  which `status_row` keeps as `None`; collapsing it into `False` would report an
  unreadable speaker as "kids mode off". `kids enable`/`disable` also deliberately
  REQUIRE an explicit device (no first-online default like `media`/`echos`) because
  kids mode changes what the speaker will do.
- **A notification EDIT is a whole-record PUT, and reminders fire off LOCAL
  fields.** `/api/notifications` (alexapy `set_notifications`) *replaces* the
  notification with the body it is given — a hand-rolled minimal body is
  accepted silently and drops what it omitted (recurrence, owning device), so
  every builder in `notifications.py` starts from a **copy of the record Amazon
  returned** (`fetch_notifications`, raw — `list_notifications` returns display
  rows and is NOT an edit source). A record also carries
  `originalDate`/`originalTime`: the date + time-of-day **in the owning Echo's
  timezone** that the app renders and the schedule is rebuilt from, so
  `build_reschedule` rewrites them (only when the record already had them —
  never invent them) using `timeZoneId` from `/api/device-preferences`, falling
  back to a visibly-reported `tz: UTC` if that read fails. **Timers are
  excluded** from reschedule/snooze (no `alarmTime`; they count down via
  `remainingTime`) and refused locally, before any write. `plan_update` does all
  resolution/validation and returns the payload + a readable `change` diff so
  the dry-run and the `--yes` execution are the SAME plan; `apply_update`
  re-reads afterwards and sets `ok` from what Amazon holds, with **`ok: None`
  when the verify read was throttled** (`/api/notifications` rate-limits and
  alexapy answers `None`) — "could not check" is never reported as failure.
  Snooze measures from the alarm's own time when it is still ahead and from now
  once it has fired, defaulting to Amazon's own 9 minutes.
- **`auth status` checks the cookie; `auth whoami` checks the account.**
  `test_loggedin` can still pass while `/api/users/me` no longer returns an
  identity (the sharper signal that a rotated HA cookie went stale), so
  `whoami` exits non-zero on `authenticated: false`.
- **Routine EDITS are not API-supported — Alexa-app-only.** Amazon hard-refuses:
  `updateAutomation` → "not supported for automation type: ROUTINE";
  `batchUpdateAutomations` needs an opaque scripted-source blob the read API won't
  return; REST `PUT` 404s. `routines list`/`run` work (list now includes a
  best-effort action-target summary); there is intentionally NO edit mutation.
- **Two alexapy methods are deliberately NOT wrapped.** `force_logout()` is a
  stub that unconditionally raises `AlexapyLoginError` (swallowed by its own
  `_catch_all_exceptions` → returns None) — it logs nothing out and has no
  server-side effect to wrap. `update_login(login)` is internal alexapy plumbing
  (syncs a changed login object), not a user surface. Everything else callable
  on `AlexaAPI`/`AlexaLogin` is wrapped.

## Verified
Live read-only validation (2026-06-15, amazon.co.uk account, HA cookie reused):
`auth status` → logged_in=true; the canonical `endpoints` query → 161 endpoints /
91 HA-sourced / 70 native. Resolvers proven against real data: `resolve_by_entity`
(`light.kitchen_big`→endpoint), `resolve_target` by endpoint id + applianceId,
`resolve_by_name` of a **native** plug (`JNG-PLUG-1`), `find_duplicates` → 9 clusters
incl. native+HA twins (`Patio Light 1/5`), `device_rows` filters (70 native-only,
13 Tuya), `enablement` consistently ENABLED. **No mutations executed** —
rename/delete/discover/group-writes are built but user-gated (`--yes`).

**Not live-validated (2026-08-11):** the device-bound surface (announce / speak /
push / dnd / routines run / all of `media` / all of `run` / `echos
connect`-`disconnect`) has never had a mutation executed against a real account,
and neither have the smart-home writes (`devices on/off/light`, `guard set`) or
`activity clear`. That is precisely how the raw-dict-vs-`DeviceRef` bug survived:
it is invisible to a read-only check and only fires on the first real
device-bound call. The adapter is covered by unit tests asserting alexapy's
attribute contract, but the next person with an account should run one `media
pause --yes` to close the loop, and ideally `run command "what's the time" --yes`
followed by `activity history` (which validates the behaviour surface *and* the
history read in one pass).

**Assumptions worth checking live, per surface** (each is inferred from alexapy's
implementation + Amazon's documented shapes, not observed):
- `echos connect` — that `pair-sink` needs the `pairedDeviceList[].address`
  string verbatim, and that a not-yet-paired address really is a silent no-op.
- `push` — that `send_mobilepush` reaches the app with no speaker output at all,
  and how Amazon renders a custom `title`.
- `activity clear` — that a partial refusal surfaces as alexapy returning
  `False` (rather than raising) on the 404 path.
- `notifications pause/resume/reschedule/snooze` — that Amazon accepts the
  round-tripped record verbatim (it should: it is Amazon's own body with one
  field changed), that a rescheduled **reminder** really honours the rewritten
  `originalDate`/`originalTime`, and that the verify re-read is not so
  aggressively cached (`?cached=true`) that a correct edit reports `ok: false`.
  `notifications show` is the safe read to try first.
- `notifications repeat` — that `recurringPattern` `DAILY`/`WEEKDAYS`/
  `WEEKENDS`/`WEEKLY` (and a `weekly` rule's `rRuleData.byWeekDays`) round-trips
  exactly as created, and that a `none` edit's explicit absence of both fields
  is accepted rather than rejected (it is how the app expresses "no repeat").
  Also worth confirming live: that an existing **weekly** rule's `rRuleData`
  survives a `pause`/`reschedule` of the whole-record PUT (it should — the rule
  is copied verbatim). `notifications list`'s `recurring` column on any
  recurring alarm is the safe read to check the field names against first.
- `kids enable` — that the `ft-panda-csrf-token` bootstrap actually succeeds on a
  real account, and that `get_child_mode` flips to `True` promptly after the
  assign (the verify read is immediate; if Amazon is eventually-consistent here,
  a first-read `ok: false` may be a false negative needing a retry/backoff).
  `kids profiles` is the safe read to try first — it needs no child at all.
- `lists add/check/rename/remove` — that the `/alexashoppinglists/api/v2`
  surface really accepts alexapy's session cookies on the **www** host without
  an extra CSRF handshake (the reference clients send none), and that the item
  `version` gate behaves as the consumers assume (stale version → non-JSON
  error page, which `_list_request` turns into a `RuntimeError`, not a silent
  no-op). `lists list` then `lists items` are the safe reads to try first —
  if Amazon's field shapes differ, `list_rows`/`item_rows` are the only code
  that needs touching.
- `lists show/create/set/delete` (0.18.0) — the same www-host cookie assumption
  rides one level up, plus three whole-list shapes to confirm: that the
  `/<id>/fetch` envelope's write-gating `version` is where this module reads it
  (top-level, else `listInfo.version`), that the roster fetch includes (or
  excludes) **archived** lists — it decides whether `lists set --unarchive` can
  resolve by name or needs an id remembered from `lists show` — and that
  alexapy's `update_list` attribute shape (`listName`/`listStatus` values,
  `ARCHIVED`/`ACTIVE`) is accepted verbatim. `lists list` and `lists show` on
  any list are the safe reads to try first; `lists create` is the cheapest
  write to confirm (it is reversible with `lists delete`).
- `events listen` (0.13.0) — that the saved cookie really carries `mac_dms`
  (`events status` is the safe read to try first), that alexapy's
  `WebsocketEchoClient` connects through the proxy-free session unchanged, and
  how long Amazon tolerates an idle gateway stay-open (the CLI's `--timeout`,
  default 30 s, is a courtesy bound, not Amazon's). Not live-validated.
