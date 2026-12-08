# Changelog

## [0.18.0] — 2026-12-08

### Added — `lists show` / `lists create` / `lists set` / `lists delete`: whole-list management

alexapy wraps the whole-list buttons of the Alexa app — create a list, rename
it, archive/restore it, delete it — over
`/alexashoppinglists/api/v2/lists...`, one level up from the item surface the
harness has driven since 0.9.0, but the harness exposed none of the four
calls. This release wires all of them into `core/lists.py` riding the same
www host and `_static_request`-through-the-helper shape the item writes
already use (the endpoints are alexapy's own
`create_list`/`get_list`/`update_list`/`delete_list` forms), so the list
surface is symmetrical end to end.

* `lists show <list>` — the detail read: the per-list `/<id>/fetch` envelope
  flattened to `{id, name, type, archived, version, count}` — the archived
  flag from `listStatus`, `count` the `totalActiveItemsCount` aggregate when
  Amazon answered it (`None` otherwise).
* `lists create <name>` — a new `CUSTOM` list (POST), verified by a fresh
  roster read: `verified: true` when the roster lists the new name, `null`
  when it has not caught up yet — never a premature `false`.
* `lists set <list> [--name <new>] [--archive|--unarchive]` — rename and/or
  archive-restore a whole list (PUT). Requires exactly one change worth
  sending (`--archive` and `--unarchive` together are refused, as is neither);
  the write is **version-gated on a fresh read** — the version comes from the
  `/<id>/fetch` envelope read at run time (`observed_version`: top-level
  first, then `listInfo.version`), pinned in the dry-run preview, and a
  versionless envelope refuses BEFORE the write. Verified by re-read with the
  harness-wide three-valued `ok` (`True` Amazon kept it / `False` it holds
  something else / `None` the re-read produced no detail row).
* `lists delete <list>` — delete a WHOLE list, items and all (version-gated
  DELETE), verified by absence from a fresh roster re-read; refused, never
  guessed, when the list ref matches nothing.

Two caveats the API imposes, both surfaced rather than hidden: an archived
list may drop out of the roster, so pass the list **id** to
`lists set --unarchive`; and `lists set`/`lists delete` refuse when Amazon
exposes no version to gate the write on. All four commands follow the
harness-wide defaults — dry-run unless `--yes`, blank/unknown refs refused
before login, ambiguity named with the ids to pick from.

No new module; the pure half (`build_list_create_payload`,
`build_list_attributes_update`, `observed_version`, `list_detail`) lives in
`core/lists.py`, with 27 new unit tests in `tests/test_lists.py`, 15 CLI
contracts in `tests/test_cli_lists_paths.py` (including the read → set → read
workflow) and the whole-list routes added to the state-machine fake in
`tests/test_lists_workflow.py`. Suite: 2061 → **2111** pass; coverage 97.4%
against the 87% gate. No existing command changed behavior.

## [0.17.0] — 2026-11-28

### Added — `echos sounds` / `echos set-default-sound`: per-Echo alarm / timer sounds

alexapy wraps the Echo **notification-sound** surface — the catalog of sounds
a speaker can play for an **Alarm** or a **Timer** (the "Alarms → sound"
picker of the Alexa app), the current default per alert type, and the
per-device write — but the harness exposed none of the three calls. This
release wires all of them through `core/sounds.py` (pure helpers + thin
static-call wrappers, the same shape as the 0.16.0 equalizer surface). It
matters because the default sound is a *per-speaker setting* users tune once
in the app and then never see again — and one line can now read or change it
from a script.

* `echos sounds [<device>] [--type alarm|timer]` — the read. The whole roster
  by default (one catalog GET + one default GET per Echo), or one device's
  full catalog with the current default marked `default: true`. A device
  Amazon cannot answer for shows `None` rather than silently dropping out of
  the roster — the catalog call rides on `softwareVersion` too, so a record
  missing it cannot even be asked.
* `echos set-default-sound <device> <sound> [--type alarm|timer]` — the
  write (alarm by default). SOUND is matched by sound **id first**
  (case-sensitive), then display name: ids only exist inside that Echo's
  catalog, so the target is resolved against a **fresh** catalog read — never
  a cached row (the same freshness rule the version-gated list edits follow).
  A blank sound is refused before login, identically in dry-run and executed
  mode; a name matching two ids is refused as ambiguous with both listed.
* Dry-run by default (`--yes` to execute); the write is **verified by
  re-read** with the harness-wide three-valued `ok` (`True` Amazon kept it /
  `False` Amazon holds a different default / `None` could not check) —
  alexapy's success bool only means a response existed.

New module `core/sounds.py`; tests in `tests/test_sounds.py` (37 unit tests)
and `tests/test_cli_sounds_paths.py` (11 CLI contracts, including the
read → set → read workflow). Suite: 2013 → **2061** pass; coverage 97.3%
against the 87% gate. No existing command changed behavior.


## [0.16.1] — 2026-11-17

### Fixed — TOTP login/topt broken by pyotp 2.10's 112-bit minimum secret

pyotp 2.10 (2025) started enforcing a NIST SP 800-63B minimum TOTP key
length of 112 bits, raising `ValueError: Secrets must be at least 112 bits
after decoding` the moment `pyotp.TOTP()` is *constructed* with an 80-bit
(16 base32-character) secret — the format Amazon's own authenticator setup
hands out and every example in this README and test suite uses. Because
`alexapy` declares `pyotp (>=2.4)`, a fresh `pip install` silently pulled
2.12 and turned three previously green tests
(`test_totp_row_pins_a_code_to_an_instant`,
`test_totp_row_is_stable_for_the_same_instant`,
`test_totp_prints_a_six_digit_code_and_validity`) red, and in real use made
`auth login --password --otp-secret '...'` and `auth totp --otp-secret '...'`
abort with `AlexaSessionError: invalid TOTP secret (ValueError); expected
base32` for secrets that are perfectly valid TOTP keys (HMAC accepts any key
length; the 112-bit floor is a NIST *policy* choice, not an RFC 6238
constraint).

Fix: cap the direct dependency in `setup.py` to `pyotp>=2.4,<2.10` (with the
reason documented inline) so installs stay on a pyotp that accepts the
secrets `alexapy.set_totp()` and `core.session.totp_row()` are given.
No commands changed; there are no new commands in this patch release.


## [0.16.0] — 2026-11-13

### Added — `echos equalizer` / `echos set-equalizer`: per-Echo bass / mid / treble, the Sound-settings surface

alexapy wraps the Echo **equalizer** — `/api/equalizer/<serial>/<type>`, one
document per Echo holding the three signed bands (bass, mid, treble, each an
integer **−6..+6**) that map to the Sound-settings sliders of the Alexa app —
but the harness exposed neither call: the surface had zero coverage. This
release wires both halves through `core/equalizer.py` (pure helpers + thin
static-call wrappers, the same shape as the 0.14.0 notification-volume
surface). It matters because it is a *per-speaker physical setting* a user is
constantly tuning by voice and app but could not set in one line from a
script.

* `echos equalizer [<device>]` — the read. The whole roster by default (one
  short GET per device); a device with no equalizer (plug, display) is shown
  with `None` bands rather than silently dropped; name a device or serial for
  just its row, refused locally if unknown.
* `echos set-equalizer <device> --bass -6..6 --mid -6..6 --treble -6..6` —
  the write, **all three bands required**: Amazon zeroes any band left out,
  so a partial write would silently flatten the untouched bands to 0 while
  reporting success. Dry-run by default (`--yes` to execute); bands are
  validated **before login** (Click `IntRange` in the UX path,
  `normalize_band` in the core, which also refuses fractional and `bool`
  values — a fractional band is refused, never rounded away, because the
  verify re-read could then never equal what was asked).
* The write is **verified by re-read** with the harness-wide three-valued
  `ok` (`True` Amazon agrees / `False` differs / `None` could not check),
  because alexapy's success bool only means the HTTP response existed. The
  read is `--json`-ready and the write row carries `sent`, the full
  `observed` document and `ok`.

Tests: `tests/test_equalizer.py` (26 unit tests) and
`tests/test_cli_equalizer_paths.py` (14 CLI contracts, including the
read → set → read workflow). Suite: 1963 → **2003** pass; coverage 97.2%
(gate unchanged ≥87%); `core/equalizer.py` ~100%. Docs: README equalizer
section, TEST.md, and the SOP module note.

## [0.15.0] — 2026-11-06

### Added — `auth enroll`: device-credential enrollment (alexapy ≥1.34 `secureauth`), the fourth auth path

alexapy 1.34 shipped its biggest authentication change in years — the
`secureauth` module (the "alexa-auth-redesign"): a **paste-URL PKCE
enrollment** where you sign in on Amazon's own pages in your own browser,
paste back the `/ap/maplanding` redirect URL, and the authorization code is
exchanged for **durable device credentials** — a refresh token plus the
`mac_dms` device-signing key. The harness still drove none of it; this
release wires it end-to-end as `auth enroll`, with `core/enroll.py` (a thin
wrapper over alexapy's flow plus pure helpers) behind it. It matters because
it is the first login path that is at once **passwordless, proxy-less, and
durable** — and it carries `mac_dms`, so `events listen` (the signed
push-event stream) works straight after enrollment.

* `auth enroll` — one shot, interactive: prints Amazon's own enrollment URL,
  prompts for the pasted redirect URL, exchanges the code (`register_code`
  → `EnrollmentFlow.async_register`, PKCE S256), mint + verify + save the
  session cookie (`activate_credentials` → `exchange_token_for_cookies` →
  `test_loggedin` → `save_cookiefile`) — into the exact JSON jar every other
  command loads, so the resulting cookie is byte-compatible with the rest
  of the harness.
* `auth enroll --start` / `auth enroll --finish --redirect-url <URL>` —
  the two phases split, so the flow can start on one machine and finish on
  another (or later): the flow state — the PKCE verifier, secret and
  single-use — is saved **before** anything is asked (chmod 0600,
  `enrollment.json`), resumed by `--finish` (whose enrolment domain wins
  over the CLI's configured region), and deleted once consumed.
* Durable side-channel: the exchanged credentials are persisted as
  `credentials.json` (chmod 0600) under the config dir; display rows
  (`credentials_row`, `enrollment_summary`) reduce the refresh token to
  `has_refresh_token` — **no secret is ever echoed to stdout or JSON**.
* Guards held to the harness-wide rules: **two domain gates** (the session
  region allow-list, then alexapy's own narrower `secureauth.ALLOWED_DOMAINS`
  — a session-valid but non-enrollable region is refused before a browser
  round-trip burns the PKCE verifier), a version guard (an alexapy without
  `secureauth` gets the actionable `alexapy>=1.34` upgrade message), and
  `--json` never prompts (email + `--redirect-url` up front).

Tests: `tests/test_enroll.py` (40 unit tests — domain gates, version guard,
flow-state round-trips, the maplanding paste contract, secret-free rows,
the credentials/state files, the exchange against a faked aiohttp session,
activation against a faked `AlexaLogin`, the pure summary) and
`tests/test_cli_enroll_paths.py` (16 CLI contracts — happy path,
`--json`-never-prompts, the interactive paste, unsupported-region refusal,
both phases, state-file consumption, an unverified session reported with a
non-zero exit, and a profile-isolation autouse fixture keeping the suite
off the invoking user's real config dir). Suite: 1907 → **1963** pass;
coverage 97.2% (gate unchanged ≥87%); `core/enroll.py` at 95%.

## [0.14.0] — 2026-10-28

### Added — `echos notification-volume` / `echos set-notification-volume`: the "Alarms, Timers, and Notifications" volume, first-class

The harness had wrapped every alexapy surface except one device setting that
matters daily: the volume alarms, timers and reminders play at — the app's
"Alarms, Timers, and Notifications" slider. alexapy wraps both halves
(`get_notification_states` for the account-wide read, `set_notification_volume`
for the per-Echo write); neither was exposed, and it was the last unwrapped
*observable* surface (alexapy's `force_logout` is a stub that raises,
`update_login` is internal bookkeeping — neither gets a command). This release
closes the gap with two commands and the pure + async layer behind them:

* `echos notification-volume [<device>]` — the read. One row per Echo
  (name, serial, `volume`, `softwareVersion`) via
  `fetch_notification_states` → `notification_volume_rows` (accepts both the
  unwrapped list alexapy hands back and a wrapped envelope; junk entries
  skipped; serial→accountName joined). Name a device (or serial) to see just
  its row, mirroring `echos preferences`.
* `echos set-notification-volume <target> <0-100>` — the write, **dry-run by
  default, `--yes` to execute**. Volumes must be whole numbers 0–100 —
  `normalize_notification_volume` refuses fractions like `30.5` (the device
  stores an integer percentage; rounding would make the verify re-read unable
  to ever agree) and non-numbers/NaN/inf/bools — and the validation fires
  **before `_login`**, so bad input fails identically with and without
  `--yes`. The write is *static* (login arg, not device-bound) and embeds the
  record's `deviceType` + `softwareVersion` in the URL path and body —
  `notification_request` refuses a record missing either, and
  `resolve_notification_target` refuses an unknown name/serial while listing
  the account's device names, so nothing is posted into the void.
* **Verified by re-read.** alexapy's success bool only means the HTTP
  response *existed*, so the executed write re-reads
  `get_notification_states` and reports `ok` from what Amazon holds:
  `True` when the observed volume equals the request, `False` when it
  differs, `None` — could not check, never a quiet pass — when the verify
  read answers nothing (`observed_notification_volume`). Same three-valued
  verify semantics as the locks, thermostat and Amazon Kids writes.

Tests: the notification-volume section of `tests/test_echo_state_reads.py`
(row builders, the 0–100 whole-number contract, target resolution, request
building/refusals, the three-valued verify, and the async pair against a
faked `AlexaAPI` incl. refusal-before-any-write) and
`tests/test_cli_notification_volume_paths.py` (CLI contracts: account rows and
per-device filter, unknown-device abort, dry-run preview, `--yes` execution,
pre-`_login` level refusals, non-numeric levels refused by Click's type, and a
read → set → read workflow). Suite: 1907 pass; coverage 97.2% → 97.3%.

## [0.13.0] — 2026-10-21

### Added — `events status` / `events listen`: the push-event stream, wired and first-class

0.12.0 shipped the push-event stream at **library level only** —
`core/events.py` was complete, but nothing exposed it: `events` was not a CLI
group and the module had zero tests. This release closes that feature:
**`events` is now a top-level command group** with `--json` support, and both
the pure helpers and the socket wrapper are exercised by 70 new tests
(54 unit + 16 CLI-path).

Commands:

* `events status` — the stream's readiness **without opening a socket**: the
  account's websocket URL (mirroring alexapy's subdomain choice —
  `dp-gw-na-js` on `amazon.com`), whether alexapy's `WebsocketEchoClient` is
  importable, and whether the saved session carries the **device-signing key**
  (`mac_dms`) the stream requires — with a hint naming the fix for each
  kind of missing piece (upgrade alexapy / re-authenticate).
* `events listen [--timeout S] [--max-events N] [--service ...] [--channel
  ...] [--contains ...]` — watch the live stream (read-only, so it needs no
  `--yes`): connects through alexapy's own client, collects decoded events
  until the timeout (default 30 s) / the cap / the peer closing, **always
  disconnects**, and every failure lands in the summary's `error` — a listen
  that saw nothing never lies about why. Filters are client-side and
  combinable; `--contains` reaches into payload JSON.

Library-level additions in `core/events.py`: `validate_listen_options`
(the CLI's `--timeout`/`--max-events` validation — fires **before** `_login`,
per the harness-wide rule) and `client_available` (the importability probe
`events status` reports); `channel_name` no longer lets a malformed hex
string raise — junk is `None`, never a traceback. Version-fallback literal
updated to `0.13.0`.

Tests: `tests/test_events.py` (pure helpers + `listen_events` against a fake
`WebsocketEchoClient` fed from a background task, so cap/timeout/always-closes
behave as they do against the real peer) and `tests/test_cli_events_paths.py`
(observable CLI contracts, including the pre-`_login` validation refusals and
a status → listen workflow). Suite: 1850 pass; coverage 94.6% → 97.2%.

## [0.12.0] — 2026-10-14

### Added — push-event stream module (library-level; not yet wired into the CLI)

`cli_anything/alexa/core/events.py`: the one alexapy surface the harness had
never touched — after login, Amazon keeps a WebSocket open on
`wss://dp-gw-na.<domain>/tcomm/` and *pushes* device events out live; every
other surface here is pull. The module is a thin, honest wrapper around
alexapy's own `WebsocketEchoClient` (the binary protocol is not
re-implemented):

* pure helpers — `websocket_url` (mirrors alexapy's subdomain choice:
  `dp-gw-na-js` on `amazon.com`), `mac_dms_ready` (pre-checks the
  device-signing key alexapy raises on when absent), `event_row` /
  `filter_events` / `listen_summary` (type-safe row flattening, client-side
  `--service`/`--channel`/`--contains` selection, honest summary).
* `listen_events` — connects, collects rows until timeout / a `max_events`
  cap / the peer closing / a truthy callback return, and ALWAYS closes the
  socket; every failure lands in the summary `error`, never a silent
  "no events", and a login without `mac_dms` is refused up front (before
  any socket opens) with the fix: re-authenticate.

**Status:** pure-helper coverage is not yet written and the module is not
yet exposed as `events status`/`events listen` CLI commands — the helpers
are complete, the wiring is the remaining piece of the feature. The only
other change is a ruff `ASYNC109` carve-out for `events.py` (same
documented-`timeout` rationale as `session.py`).

## [0.11.0] — 2026-10-07

### Added — selective voice-history deletion (`activity clear --device/--contains/--ids`, filters on `activity records`)

`activity clear` could previously delete only the N *most recent* recordings
as a block. But the endpoint underneath is a **per-id**
`DELETE /api/activities/<id>` — the same activity id the legacy feed already
carries — so the deletion can be named exactly, and the actual privacy use
case ("wipe this Echo's recordings", "wipe every turn about X") was unexpressed.
The bulk block stays; the selective modes are added alongside it:

New `activity` coverage (`--json` throughout):

| Command | Wraps | Notes |
| --- | --- | --- |
| `activity clear --items N` | `AlexaAPI.clear_history` | unchanged bulk behaviour |
| `activity clear --device <name> [--contains <text>]` | `get_activities` + one `DELETE /api/activities/<id>` per id | fetches the legacy feed (`--limit`, default 100), selects with the **same client-side predicates** `activity history` uses, previews the exact rows |
| `activity clear --contains <text>` | same | text-only selective |
| `activity clear --ids <id[,id...]>` | one `DELETE /api/activities/<id>` per id | explicit ids (from `activity records`), fetched records are not re-read |
| `activity records [--device ...] [--contains ...]` | `get_activities` | the same filters, so the ids a selective clear will delete can be listed first |

Three conventions carried over from the lock/thermostat/scene surfaces:

* **One plan: the preview is the execution.** A selective run builds its
  selection once (`plan_clear`) — the rows the dry-run shows are the rows
  `--yes` deletes. All mode validation (`--items` is bulk-only; `--ids` is
  exclusive with the filters; `--limit` needs filters; an empty `--ids`)
  happens **before** `_login`, so bad input fails identically with and
  without `--yes`.
* **Deletions are three-valued per id.** 200 → deleted; **404 → refused**
  ("no recording behind that id — remove it manually in the Alexa app");
  anything else / no answer → **unconfirmed** (`deleted: null` — the id may
  still exist; re-check with `activity records`). `cleared` is true only when
  every id is confirmed gone — never a quiet pass.
* **Nothing matched is an answer, not an error.** An empty selection reports
  `matching: 0 / deleted: 0` and deletes nothing, instead of failing.

Tests: 1731 → **1776** (+45: pure + wrapper tests appended to
`test_activity.py`, CLI paths + preview→`--yes`→per-id-DELETE workflows in the
new `tests/test_cli_activity_clear_paths.py`). One pre-existing expectation
was updated for the `activity records` filter parameters — no test weakened.
Coverage holds at **97.3%** (gate ≥87% unchanged). Version bumped 0.10.0 →
**0.11.0** (by the release runner).

## [0.10.0] — 2026-09-30

### Added — smart-home scenes (`scenes list` / `scenes activate`)

The last one-tap surface the harness could inventory but never actuate:
**scenes** — the Alexa app's scene buttons. Scenes surface to the smart-home
graph as appliances whose `applianceTypes` carry the `SCENE` marker (plus the
sibling `SMARTPLAY` "smart play" markers the app treats the same way), so they
have been visible in `devices list` from day one — but there was no way to
*tap* one. alexapy owns none of the `Alexa.SceneController` surface, so —
exactly like the 0.8.0 lock and 0.9.0 thermostat surfaces — the request is
built locally and sent through `AlexaAPI._static_request`: one `Activate`
controlRequest per scene, on the same `PUT /api/phoenix/state` the lights,
Guard, locks and thermostats already ride:

```json
{"controlRequests": [{"entityId": "…", "entityType": "ENTITY",
                      "parameters": {"action": "Activate"}}]}
```

New commands (`--json`):

| Command | Wraps | Notes |
| --- | --- | --- |
| `scenes list` | the canonical `endpoints` query, filtered to `SCENE`/`SMARTPLAY` appliances | Name, phoenix entityId, applianceId/endpointId, `HA` vs `native` source; sorted by name. A scene with `entityId: null` is listed but **not activatable** |
| `scenes activate <target...> [--all]` | `PUT /api/phoenix/state`, `Alexa.SceneController` `Activate` | `--yes` to execute; `--all` for every scene (careful). Targets resolve like every control command — **scoped to scenes only**, a light is not a scene and refuses locally |

Two honest-reporting notes, mirroring the lock/thermostat conventions:

* **No verify re-read, on purpose.** A scene is *instantaneous* — there is no
  held state to read back after the write, so inventing one would be a lie.
  Instead `ok` is read off the write's own response
  (`activate_verify`): `true` when every `controlResponses[].code` is
  `SUCCESS`, `false` on any failure code, and `null` when the response carries
  no `controlResponses` at all — "nothing to check", never a silent pass.
* **Preview by default.** `scenes activate` is dry-run unless `--yes`, prints
  the scene names it would tap plus the `--yes` hint, and sends nothing in
  preview. Ambiguous names abort with the matches listed (same rule as
  `devices rename`), and an account with no scenes aborts with a plain
  "no scenes" rather than a silent empty run.

The detection/filter/row/wire-format/verify layer is pure
(`is_scene` — string-tolerant, `scene_rows` — sorted and entityless-safe,
`scene_control_request`, `activate_verify`) and the network is the usual thin
`_static_request` pair: in the new `core/scenes.py`, unit-tested in
`tests/test_scenes.py` (+35) with the CLI paths in
`tests/test_cli_scenes_paths.py` (+13, including a dry-run → `--yes`
round-trip shape, `--all`, and every abort path).

Tests: 1679 → **1727** (+48). Coverage holds at **97.2%** (gate ≥87%
unchanged). Version bumped 0.9.0 → **0.10.0** (by the release runner).

## [0.9.0] — 2026-09-22

### Added — thermostat control (`devices temperature`)

The last smart-home capability the harness could read but never actuate:
**thermostats**. `devices state` already surfaces the live
`Alexa.ThermostatController.targetSetpoint`, and the phoenix `controlRequests`
PUT that drives lights (`turnOn`/`setBrightness`), Guard
(`controlSecurityPanel`) and locks (`lock`/`unlock`) carries the thermostat
verbs too — `setTargetSetpoint`, `adjustTargetTemperature`, `setMode` — but
alexapy's request builder has no thermostat actions, so (exactly like the 0.8.0
lock surface) `core/smarthome.py` builds the app's own request shape and sends
it through `AlexaAPI._static_request`:

```json
{"controlRequests": [{"entityId": "…", "entityType": "ENTITY",
                      "parameters": {"action": "setTargetSetpoint",
                                     "targetSetpoint": {"value": "21.0", "scale": "CELSIUS"}}}]}
```

New command (`--json`, dry-run by default + `--yes`):

| Command | Wraps | Notes |
| --- | --- | --- |
| `devices temperature [<target>...] [--all] --setpoint N` | `PUT /api/phoenix/state`, `setTargetSetpoint` | Absolute target; `--scale celsius\|fahrenheit` (default celsius) |
| `devices temperature … --adjust N` | `adjustTargetTemperature` | Relative nudge; **mutually exclusive** with `--setpoint` |
| `devices temperature … --mode heat\|cool\|auto\|off\|eco\|custom` | `setMode` | May ride along with either temperature verb ("set to 21 and switch to heat") |

Targets resolve exactly like `devices on/off/lock` (applianceId / endpoint id /
display name; ambiguity aborts). Every bad value — setpoint + adjust together,
no verb at all, a non-numeric temperature, an unknown mode or scale — is
refused at the parser **before `_login`**, so it fails identically with and
without `--yes`, and the dry-run and the `--yes` run share one
`plan_thermostat_change`.

A thermostat write's response answers nothing useful, so every executed write
is **verified by a fresh re-read** of `targetSetpoint` (and `thermostatMode`
when a mode was asked), three-valued like the lock/kids/notifications verifies:
`ok` is `true`/`false` from what Amazon holds, `null` when the verify read
answered nothing — "could not check", never a silent pass. Two honest-verify
details worth knowing:

* **`--adjust` is checked against the pre-write setpoint.** A relative write
  can only be verified against what the thermostat held *before* the PUT, so
  the CLI reads it first; if that pre-read answers nothing, the write still
  happens and `ok` is `null` — never a guessed pass.
* **Scale differences don't fake a failure.** A thermostat reporting 69.8 °F
  is exactly what a 21 °C ask looks like — the verify converts (±0.5°
  cross-scale slack vs ±0.05° same-scale) instead of reporting a mismatch.

Pure helpers (`normalize_scale`, `normalize_temperature`,
`normalize_thermostat_mode`, `plan_thermostat_change`, `thermostat_state`,
`thermostat_mode_state`, `thermostat_verify`) and the network pair
(`set_thermostat_state`, `verify_thermostat_write`) live in
`core/smarthome.py`; unit tests in `tests/test_smarthome.py`, CLI paths plus a
preview → `--yes` round-trip (executed actions == previewed actions) and an
adjust-reads-the-pre-write-setpoint workflow in
`tests/test_cli_smarthome_paths.py`.

Tests: 1613 → **1679** (+66). Coverage holds at **97.2%** (gate ≥87%
unchanged). Version bumped 0.8.0 → **0.9.0** (by the release runner).

## [0.8.0] — 2026-09-15

### Added — lock control (`devices lock` / `devices unlock`)

The one smart-home capability the harness could inventory and read but never
actuate: **locks**. All 58 public `AlexaAPI` methods in alexapy are already
wrapped, and none of them is a lock write — so the lock surface rides
`AlexaAPI._static_request("put", login, "/api/phoenix/state", …)` directly
(the same reuse-the-helper pattern as groups and lists) with the same
`controlRequests` shape the light verbs (`turnOn`/`setBrightness`) and the
Guard arm (`controlSecurityPanel`) already use:

```json
{"controlRequests": [{"entityId": "…", "entityType": "ENTITY",
                      "parameters": {"action": "lock"}}]}
```

New commands (both `--json`, both dry-run by default + `--yes`):

| Command | Wraps | Notes |
| --- | --- | --- |
| `devices lock [<target>...] [--all]` | `PUT /api/phoenix/state`, `action: "lock"` | Targets resolve exactly like `devices on/off` (applianceId / endpoint id / display name; ambiguity aborts) |
| `devices unlock [<target>...] [--all]` | `PUT /api/phoenix/state`, `action: "unlock"` | Same contract, opposite verb |

A lock write's response answers nothing useful — a bare control response, no
state — so every executed write is **verified by a fresh re-read** of
`Alexa.LockController.lockState` (the established kids/notifications
write-verify pattern): `ok` is `true`/`false` from what Amazon actually holds,
and `null` when the verify read answered nothing (device unreachable or
throttled) — "could not check", never a silent pass. `JAMMED` is a real state:
reported verbatim as `lockState` and counted as `ok: false`, never collapsed
into UNLOCKED. The write is refused up front for a device with no phoenix
`entityId` (the state API would accept it and quietly do nothing).

Pure helpers (`lock_action`, `lock_state`, `lock_verify`) and the network pair
(`set_lock_state`, `verify_lock_write`) live in `core/smarthome.py`; unit
tests in `tests/test_smarthome.py` (exact controlRequests body, verb mapping,
three-valued verify, non-JSON/missing-response survival), CLI paths + a
lock → unlock round-trip workflow in `tests/test_cli_smarthome_paths.py`.

Tests: 1586 → **1613** (+27). Coverage: 97.19% → **97.20%** (gate ≥87%
unchanged); `core/smarthome.py` at 99%. Version bumped 0.7.0 → **0.8.0**
(by the release runner).

## [0.7.0] — 2026-09-09

### Added — session lifecycle (`auth ping` / `auth refresh` / `auth logout` / `auth totp`)

The auth surface ended at `status`/`whoami`: alexapy's own session-lifecycle
calls were unwrapped, and there was no way to log out at all. New commands
(all `--json`):

| Command | Wraps | Notes |
| --- | --- | --- |
| `auth ping` | `AlexaAPI.ping` (`/api/ping`) | The app's own authenticated health check — answers "does this session still buy live API traffic" (`auth status` only tests the cookie). `ok` + raw `detail`; exits non-zero when dead. Read-only, no `--yes`. |
| `auth refresh` | `AlexaLogin.refresh_access_token` | OAuth `/auth/token` exchange from the cookie's refresh token — renews the access token without re-login or touching the cookie. Exits non-zero when the cookie has no refresh token (refused up front, no doomed network call) or the exchange fails. |
| `auth logout` | `AlexaLogin._cookiefile` deletion | **Destructive**, preview by default + `--yes`: deletes every cookie file alexapy maintains (versioned `.storage/...cookies` jar, both pickles, legacy txt) and reports `verified` from a fresh disk re-read — an unlink that fails, or a directory squatting on the path, is a failure, never a silent success. **Refused under `--cookie-dir`** (read-in-place): that cookie belongs to another tool (e.g. HA) — deleting it would break their session. |
| `auth totp` | `pyotp` (the `set_totp`/`get_totp_token` half of alexapy) | Current 2FA code + seconds left for an `--otp-secret` — the code the scripted `auth login` flow will send, computable standalone for scripted/CI. No session, no network. |

Pure helpers (`ping_row`, `refresh_row`, `cookie_paths_in_dir`, `logout_plan`,
`logout_session`, `totp_row`) live in `core/session.py`; unit tests in
`tests/test_auth_lifecycle.py`, CLI paths in
`tests/test_cli_auth_lifecycle_paths.py` (the `--yes` logout path runs the
real filesystem delete, plus an end-to-end ping → refresh → logout workflow).

Tests: 1548 → 1586 (+38). Version bumped 0.6.0 → **0.7.0**.

## [0.6.0] — 2026-09-06

### Added — Alexa shopping & to-do lists (`lists`)

The one big Alexa surface no earlier round had touched: the app's **shopping
list, to-do list and custom lists**. Amazon serves them at
`/alexashoppinglists/api/v2/...` on the **www** host (not `alexa.amazon.<tld>`)
and alexapy does not wrap them, so `core/lists.py` talks to that surface via
`AlexaAPI._static_request(..., sub_domain="www")` — session, headers and the
401-retry stay correct. New commands (all `--json`, all writes dry-run by
default + `--yes`):

| Command | Endpoint(s) | Notes |
| --- | --- | --- |
| `lists list` | `POST lists/fetch` | shopping / to-do / custom rows |
| `lists items <list> [--limit N] [--pages N] [--status active\|complete] [--contains text]` | `POST lists/<id>/items/fetch` | paged (`nextToken`, max 100/page), filtered |
| `lists add <list> <text>...` | `POST lists/<id>/items` | `KEYWORD` items; verified by re-read (`found`) |
| `lists check\|uncheck <list> <item>` | `PUT lists/<id>/items/<id>?version=V` | version-gated; `ok` from re-read |
| `lists rename <list> <item> <new-name>` | `PUT lists/<id>/items/<id>?version=V` | version-gated; `ok` from re-read |
| `lists remove <list> <item>` | `DELETE lists/<id>/items/<id>?version=V` | version-gated; `verified` from absence |

Lists and items resolve by **name or id** (ambiguity refused with the ids).
Every write re-reads: `found`/`ok`/`verified` are three-valued — `null` means
"the item is not on page 1 (yet)", never silently success or failure. Pure
helpers (`list_rows`, `item_rows`, `find_list`, `resolve_item`,
`build_add_payload`, `build_attributes_update`, `add_verify_summary`,
`filter_items`, `normalize_status_word`) are unit-tested in
`tests/test_lists.py`; CLI paths in `tests/test_cli_lists_paths.py`; the
cross-command contracts (fresh-version threading, stale-version refusal,
pagination, ambiguity) run against a state-machine fake of the API in
`tests/test_lists_workflow.py`.

Tests: 1487 → 1548 (+61). Coverage: 97.29% → **97.13%** total (new module at
95%, gate ≥87% unchanged). Version bumped 0.5.0 → **0.6.0**.

## [0.5.0] — 2026-09-06

- Updated `claude.md`, `readme.md`, `test.md`, `cli_anything/alexa/alexa_cli.py`, `cli_anything/alexa/core/devices_meta.py`, `cli_anything/alexa/core/endpoints.py`. (7 files changed, 228 insertions(+), 5 deletions(-))

## Unreleased — refine round (2026-09-06)

### Added — the last unwrapped alexapy surfaces

Three `AlexaAPI` calls the first build did not wrap, found by diffing alexapy's
public surface against the CLI:

- `echos wake-word [<device>]` — one Echo's wake word via `AlexaAPI.
  find_wake_word` (device-bound; answers from the same feed as
  `echos wake-words`, targeted at a single speaker; an unreadable word stays
  `None` rather than implying "alexa").
- `devices capabilities` — per-appliance **detail** read via alexapy's own
  GraphQL smart-home query (`get_devices_gql`): the only read returning
  `applianceTypes`, the capability list (counted), `modelName`, `connectedVia`
  and the HA `entityId` per appliance. Read-only enrichment — targeting still
  resolves through the canonical `endpoints` query.
- `echos background <url> [--device ...]` — set an Echo Show's background to
  an https image URL (`--yes` to execute). The URL is validated **before**
  login, because alexapy merely warns about plain `http://` and posts it
  anyway; `ok` comes straight from alexapy's success bool (no verify re-read
  needed, unlike the Kids writes).

New pure helpers: `devices_meta.wake_word_row`, `devices_meta.
background_url_problem`, `endpoints.gql_appliance_rows`; new wrappers
`devices_meta.fetch_wake_word` / `set_background`,
`endpoints.fetch_appliance_details`.

Two alexapy methods are deliberately NOT wrapped, now documented in CLAUDE.md:
`force_logout()` (a stub that unconditionally raises a swallowed
`AlexapyLoginError` — no server-side effect) and `update_login()` (internal
plumbing).

Tests: 1456 → 1487 (+31, `tests/test_refine_surfaces.py`). Coverage:
97.25% → 97.29%. No existing test weakened.

## [0.4.0] — 2026-09-06

- Updated `test.md`. (1 file changed, 14 insertions(+), 3 deletions(-))

## 0.3.0 — 2026-09-04

### Added — recurring alarms & reminders (the recurrence surface)

Alarms and reminders can now repeat, the way the Alexa app's "Repeats" picker
does. Previously the harness *preserved* a record's recurrence (every edit is
a whole-record PUT) but could neither create nor change it.

- `notifications add-alarm --repeat daily|weekdays|weekends|weekly
  [--days Mon,Thu]` — create a recurring alarm (`--yes` to execute).
- `notifications add-reminder <label> ... --repeat ...` — same for reminders.
- `notifications repeat <id|label> daily|weekdays|weekends|weekly|none
  [--days Mon,Thu]` — set or **clear** the recurrence on an existing
  alarm/reminder; dry-run diff by default, `--yes` applies and re-reads to
  verify (same plan → apply → verify cycle as every other edit).
- `notifications list` gains a `recurring` column (the record's
  `recurringPattern`).

Under the hood: Amazon's `recurringPattern` vocabulary (`DAILY`/`WEEKDAYS`/
`WEEKENDS`/`WEEKLY`) plus `rRuleData.byWeekDays` for a named-day `weekly`
rule; `none` clears both fields (the explicit absence the app writes). A
weekday list with a fixed-day pattern (`daily`/`weekdays`/`weekends`) is
refused, as is repeating a timer. Repeat words are normalised
case-insensitively and validated **before** any login/network call.

New pure helpers in `core/notifications.py`: `normalize_recurrence`,
`normalize_recurrence_days`, `is_recurring`, `build_recurrence_update`,
`set_recurrence`; `build_alarm`/`build_reminder` gained optional
`recurring_pattern`/`recurrence_days`.

Tests: 1329 → 1398 (+69, all unit + CLI-path; no existing test weakened — the
one updated expectation is `notifications list`'s new `recurring` row field).
Coverage: 89.9% → 90.6%. `core/notifications.py` stays at 100%.
alexapy surface unchanged (recurrence rides the existing
`get_notifications`/`set_notifications` calls).

## 0.2.0 — earlier releases

See `git log` for the history up to 0.2.0 (browser-proxy login, notifications
edit surface, account/device introspection, Amazon Kids, device reads).
