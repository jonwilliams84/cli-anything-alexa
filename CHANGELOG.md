# Changelog

## [0.20.0] — 2026-12-27

### Added — `echos wake-word-catalog` / `echos set-wake-word`: the wake-word write

The one Echo setting everybody argues about — the word the speaker answers
to — was the only device setting the harness could read but not change.
Alexapy wraps both halves (`get_available_wake_words`, the per-Echo and
per-locale catalog behind `/api/wake-words-locale`; `set_wake_word`, the
write) and neither was exposed. Both now are, wired into the existing
`core/devices_meta.py`, matching the equalizer / sounds /

notification-volume write surfaces:

* **`echos wake-word-catalog [<device>]`** — the read: the wake words an
  Echo supports in its CURRENT locale (a device model *and* locale answer —
  the roster summary by default, the full word list with the configured word
  marked `current: true` when a device is named). A device record missing
  `softwareVersion` cannot be asked and shows `words: None` rather than
  disappearing — visible, never silently dropped.
* **`echos set-wake-word <device> <word>`** — the write, dry-run by default
  (`--yes` to execute). WORD is matched case-insensitively against a **fresh**
  catalog read — the words are only knowable from the device's own locale,
  never a cached roster, the same freshness rule the sound-catalog write
  applies — and an unsupported word is refused BEFORE anything is sent.
  alexapy's own write re-reads internally and answers a plain bool; the CLI
  adds a one-shot **uncached** re-read so `ok` is three-valued: `true` when
  Amazon holds the new word, `false` when it still holds the old one, `null`
  when the verify read answered nothing — never a quiet pass.
* Blank words are refused locally, before login, identically with and
  without `--yes`.

Why it matters: `echos wake-words` / `wake-word` could show the wake word
since 0.5, but changing it still meant opening the Alexa app. Now the whole
read → catalog → set → confirm loop is one command family, verified the same
way every other write in this harness is.

Tests: `tests/test_wake_word.py` (+32) and
`tests/test_cli_wake_word_paths.py` (+10, incl. the workflow). Suite 2167 →
2210 pass; coverage 97.4% → 97.5%.

Docs: README command table + a **Wake word** section, TEST.md, CLAUDE.md.

## [0.19.1] — 2026-12-24

### Fixed

- Findings from the harness audit (exception chaining).

## [0.19.0] — 2026-12-17

### Added — `multiroom groups` / `multiroom devices` / `multiroom spaces` / `multiroom create` / `multiroom delete`: whole-home audio (multiroom music groups)

The "Speaker Groups" screen of the Alexa app — the 2-10 speaker clusters that
play music *together* — is a capability alexapy wraps with five static calls
(`get_multiroom_music_groups`, `get_multiroom_grouping_devices`,
`get_multiroom_spaces`, `create_multiroom_music_group`,
`delete_multiroom_music_group` on the WHAFES host), but the harness exposed
none of them. 0.19.0 wires all five into a new `core/multiroom.py` and one
top-level command group, `multiroom` — deliberately separate from `groups`,
which manages smart-home **device groups** (rooms). A music group *rides
under* a room: its `spaceId` is derived from the device-group's own
endpoint-group id, which is what `multiroom spaces` lists.

* `multiroom groups` — the whole-home-audio roster read: id, name, member
  speaker serials and the space the group rides under. Stereo pairs and
  home-theater clusters are excluded, exactly as alexapy filters them (a
  `clusterType` read of anything but a music group cannot be deleted through
  this surface and never appears pretending otherwise).
* `multiroom devices [--premise <id>]` — the WHA-capable speakers the app's
  grouping screen offers (multi-premises accounts may scope by `--premise`,
  mirroring the app's device picker). Pure row flattening tolerates the
  WHAFES document's shapes: bare lists, `devices`/`deviceList` wrappers and
  GraphQL `friendlyName` blobs.
* `multiroom spaces` — the device-group spaces a create can ride on, with
  their `spaceId` + name, so `--space` can name either.
* `multiroom create <name> --member <echo> ... --space <space>` — the write.
  The dry-run **pins the exact member targets and space verbatim** and is
  refused LOCALLY (before login, identically with and without `--yes`) when
  the name/member/space is blank or the speaker list violates alexapy's
  2..10 bound (`create_plan` — the local gate, the same pre-write gate the
  `echos set-equalizer` band validation follows). The executed run resolves
  members against a **fresh** `get_multiroom_grouping_devices` read and the
  space against a **fresh** `get_multiroom_spaces` read — ids that only a
  live read knows are never taken from a cached roster (the same freshness
  rule `echos set-default-sound` applies to sound catalog ids) — then sends
  alexapy's V2 create payload (every member riding `speakerChannel: "ALL"`).
  alexapy performs and verifies the create itself by re-reading the roster;
  the CLI reports `created` from that re-read and `ok` **three-valued**:
  `true` when the new group was identified, `null` when it was not (a
  duplicate-name refusal never masquerades as success).
* `multiroom delete <group>` — the delete, by name or id, resolved against a
  **fresh** groups read (a group that is already gone refuses rather than
  faking a second success; a never-saved `draft` id is refused before the
  write). `ok` comes verbatim from alexapy's verify-by-absence re-read.

Why it matters: playing to a group of speakers is the most common way people
listen with Echo hardware, and until now nothing in the CLI could even LIST
an existing group — the roster, the candidates and the spaces a create needs
are all new reads, and the two mutations are now preview-first, locally
gated, verified-by-reread writes consistent with every other harness surface.

Tests: `tests/test_multiroom.py` (flattening, resolution, the local plan
gate, every wrapper against a fake `AlexaAPI` — 38 calls),
`tests/test_cli_multiroom_paths.py` (preview/act contracts, refusal-before-
login, unknown member/space/group), `tests/test_multiroom_workflow.py`
(a whole-home-audio state machine driving the full spaces → devices →
create → groups → delete → groups lifecycle, including the CLI E2E).
Suite: 2111 → 2167; `core/multiroom.py` at 99% coverage; gate unchanged.
