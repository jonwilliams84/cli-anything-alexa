# cli-anything-alexa

Manage **Amazon Alexa** from the command line — smart-home appliances, groups
(rooms), multiroom music groups, routines, alarms/timers/reminders,
announcements and do-not-disturb —
built on the unofficial Alexa web API (the same private endpoints the Alexa app
uses) via the [`alexapy`](https://pypi.org/project/alexapy/) library.

A `click`-based CLI plus an interactive REPL. Every command supports `--json`
for machine-readable output. Sibling of
[`cli-anything-homeassistant`](https://github.com/jonwilliams84/cli-anything-homeassistant)
and `cli-anything-zigbee2mqtt` — same Click + REPL + `--json` conventions, and
it pairs naturally with `cli-anything-homeassistant` if you expose HA entities
to Alexa.

> **Unofficial API caveat.** Amazon publishes no official Alexa
> device-management API. This drives the private web endpoints the app uses.
> They can change or break without notice, and aggressive use may trip Amazon's
> bot defences. No credentials are stored — only a session cookie, locally, in
> `~/.config/cli-anything-alexa/` (never committed). All mutating commands are
> **dry-run-by-default** and require `--yes`.

## Quick start (no Home Assistant needed)

```bash
pip install -e .                       # installs the `cli-anything-alexa` command
cli-anything-alexa auth login          # guided browser login (see below)
cli-anything-alexa devices list        # you're in
```

That's it. `auth login` walks you through a browser sign-in — captcha and 2FA
included — and saves the session locally. Requires **Python 3.10+** (see
[Python version](#python-version) for the one edge case that needs 3.14).

## Docker

Build the image locally:

```bash
docker build -t cli-anything-alexa .
```

Persist the session in a named volume. For a browser on another machine, bind
the proxy port and pass the Docker host's LAN address as `--public-host`:

```bash
docker run --rm -it -p 3001:3001 -v alexa-config:/data cli-anything-alexa \
  --email you@example.com --url amazon.com auth login \
  --host 0.0.0.0 --public-host 192.168.1.10
```

Open `http://192.168.1.10:3001` in the browser, replacing the example address
with the Docker host's reachable LAN IP. Reuse the volume for later commands:

```bash
docker run --rm -it -v alexa-config:/data cli-anything-alexa auth status
docker run --rm -it -v alexa-config:/data cli-anything-alexa devices list
```

## Auth

### 1. Guided browser login — `auth login` (recommended)

The default flow needs no Home Assistant and handles captcha / 2FA natively,
because **you complete Amazon's own login pages in a browser**. It works exactly
like the Home Assistant `alexa_media` integration's setup: a tiny local web
proxy stands between your browser and Amazon, captures the session on success,
and saves the cookie.

```bash
cli-anything-alexa auth login
```

What it does:

```
Amazon account email: you@example.com
Account region host [amazon.co.uk]:

Browser login — three steps:
  1. Open this URL in a browser:  http://127.0.0.1:3001
  2. Sign in to Amazon as you normally would (captcha / 2FA
     are handled by Amazon's own pages).
  3. When it says you can close the window, you are done.

Waiting for login to complete... (Ctrl-C to cancel)
Logged in as you@example.com (amazon.co.uk). You're all set — try `cli-anything-alexa devices list`.
```

- Open the printed URL **in a browser on the same machine** (the proxy binds
  `127.0.0.1` by default). On a headless box you SSH into, either tunnel the
  port (`ssh -L 3001:127.0.0.1:3001 host`) or run with `--host 0.0.0.0` and
  open `http://<that-host>:3001` from your laptop.
- Pick your **region** when prompted (`amazon.co.uk`, `amazon.com`,
  `amazon.de`, …). It's persisted, so you only do this once.
- Flags: `--email`, `--url <region>`, `--host`, `--port` (default `3001`),
  `--timeout` (seconds to wait, default 600).

### 2. Scripted login (headless / CI) — `auth login --password ...`

For automation where no browser is available. Amazon frequently captcha-blocks
this; when it does, fall back to the proxy flow.

```bash
# Interactive 2FA prompt:
cli-anything-alexa auth login --email you@example.com --password 'secret'

# Fully non-interactive (TOTP base32 secret for 2FA):
cli-anything-alexa auth login --email you@example.com \
  --password 'secret' --otp-secret 'JBSWY3DPEHPK3PXP'
```

Passing `--password` switches to the scripted path. If Amazon returns a
captcha, the command tells you to use the proxy flow instead.

### 3. Reuse an existing Home Assistant cookie

If you already run the HA `alexa_media` integration you can reuse its cookie
instead of logging in again. **There are two ways, and which you pick matters
when HA is actively using the same account:**

#### 3a. Read HA's live cookie in place — `--cookie-dir` (recommended for HA reuse)

HA's `alexa_media` integration **rotates the cookie constantly**. So point the
CLI at HA's config base and it reads the cookie **in place** — always the
current, just-rotated copy:

```bash
cli-anything-alexa --email you@example.com --cookie-dir /config auth status
cli-anything-alexa --email you@example.com --cookie-dir /config devices list
```

`--cookie-dir <dir>` reads/writes the cookie at `<dir>/.storage/alexa_media.<email>.cookies`
(alexapy ≥1.30's JSON jar, which is what current HA writes; the legacy `.pickle` is still read)
(HA's own layout), so `--cookie-dir /config` resolves straight to HA's live
pickle. Nothing is copied, so it never goes stale. Env equivalent:
`CLI_ALEXA_COOKIE_DIR=/config`. The CLI also auto-recovers the rotation race
(if the cookie is rewritten between read and use it re-reads and retries, a
couple of times, without hammering Amazon's login).

#### 3b. Copy a snapshot — `auth import-pickle`

Copies HA's cookie into the CLI's own config dir once:

```bash
cli-anything-alexa auth import-pickle \
  /config/.storage/alexa_media.you@example.com.pickle --email you@example.com
cli-anything-alexa auth status            # -> {"email": ..., "logged_in": true}
```

> **Heads-up:** this is a one-time *snapshot*. If HA is actively using the same
> account, the copy goes **stale within seconds** as HA rotates the cookie, and
> `auth status` can flip `logged_in: true → false` mid-session. For active HA
> reuse use `--cookie-dir` (3a); use `import-pickle` only for a standalone copy
> you then keep fresh with your own `auth login`.

> **Python heads-up:** a pickle written by a *newer* Python can't be read by an
> older one — see [Python version](#python-version). If HA runs Python 3.14,
> run the CLI on Python 3.14 (or just use the proxy login instead).

### 4. Device enrollment — `auth enroll` (no proxy, no password)

The newest auth path, from alexapy 1.34's "secureauth" redesign. You sign in
to Amazon's **own** login page in your browser and paste back the redirect
URL; the authorization code in it is exchanged (PKCE S256) for **durable
device credentials** — a refresh token plus the `mac_dms` device-signing key —
and the session cookie is minted from those, like every other login's.

```bash
# interactive: prints the URL, then prompts for the pasted redirect URL
cli-anything-alexa auth enroll --email you@example.com

# scripted (no prompts): one call, URL in your notes + paste later
cli-anything-alexa --json --email you@example.com auth enroll \
  --redirect-url '<full …/ap/maplanding?... URL>'

# or split the phases (e.g. start here, finish on a headless box):
cli-anything-alexa --json --email you@example.com auth enroll --start
cli-anything-alexa --json --email you@example.com auth enroll \
  --finish --redirect-url '<pasted URL>'
```

Why it matters:

* **No password or TOTP seed is ever typed to the CLI**, and no local proxy
  runs — the browser completes Amazon's own pages, exactly like the proxy
  flow, but everything between the two halves is a single URL paste.
* The **refresh token is saved** (chmod 0600, `credentials.json` in the
  config dir) — only display rows are secret-free (`has_refresh_token`,
  never the token itself).
* **`mac_dms` lands with the credentials**, so `events listen` — the
  signed push-event stream — works straight after enrollment, even from a
  fresh login where no Echo session minted one.
* Requires **alexapy≥1.34**; enrollment exists only for a subset of Amazon
  regions (alexapy's list: amazon.com/co.uk/de/fr/it/es/ca/co.jp/…). An
  unsupported `--url` is refused up front with the live allow-list, before
  anything (or anyone) is sent browsing.

The flow state (PKCE verifier) is saved **before** anything is asked, so an
interrupted run can resume with `--finish` instead of re-authenticating, and
it is deleted on success — the verifier is single-use secret material.

### Checking / re-authenticating

```bash
cli-anything-alexa auth status            # validates the saved cookie
cli-anything-alexa auth ping              # the app's own /api/ping health check
cli-anything-alexa auth refresh           # renew the access token, no re-login
cli-anything-alexa auth logout            # delete the cookie (preview; --yes to execute)
```

`auth status` tests the **cookie** against Amazon's login pages; `auth ping`
sends the authenticated API call the app itself uses (`/api/ping`), so it
answers "does this session still buy live API traffic". `auth refresh`
re-exchanges the OAuth access token from the cookie's refresh token without
touching the cookie (or re-logging-in) — handy when a long-lived session's
access token ages out. `auth logout` removes every cookie file alexapy
maintains for the account and verifies they are gone — it previews first and
refuses to run under `--cookie-dir`, because that cookie belongs to another
tool (e.g. Home Assistant).

If a cookie expires, any command fails with a friendly message pointing you
back at `auth login`.

## Python version

- **Fresh logins (proxy or scripted) work on Python 3.10+.** alexapy saves the
  cookie on *your* Python and reads it back on the same Python — no version
  mismatch.
- **Python 3.14 is needed only to `import-pickle` a cookie written on Python
  3.14.** The cookie's `partitioned` attribute is added to `http.cookies.Morsel`
  in 3.14; unpickling such a cookie on an older interpreter raises
  `CookieError: Invalid attribute 'partitioned'` (a.k.a. the `partitioned`
  `KeyError`). This *only* affects importing a newer pickle — it never affects a
  login you performed yourself. Home Assistant's pickle is the usual culprit, as
  recent HA images ship Python 3.14.

If you don't use `import-pickle`, ignore all of this and run on any 3.10+.

## Commands

Every command supports a global `--json` flag for clean machine-readable output.

| Command | Description |
| --- | --- |
| `auth login` | **Guided browser login** (default). `--password`/`--otp-secret` for scripted/CI. |
| `auth import-pickle <path>` | Copy an existing alexapy cookie (e.g. HA's) into the local config dir (snapshot — goes stale if HA keeps rotating it; prefer `--cookie-dir`). Only files under a `.storage` dir are accepted: unpickling runs code, so `--allow-any-path` is needed for a trusted file elsewhere |
| `auth status` | Validate the saved cookie (`test_loggedin`) |
| `auth whoami` | Show WHO the cookie is logged in as (`/api/users/me`: customer id, name, email, Prime Music) — exits non-zero if it no longer buys an account |
| `auth ping` | Deep session health check — the app's own authenticated `/api/ping` call (`ok` + the raw `detail`); exits non-zero when the session no longer buys live API traffic |
| `auth refresh` | Renew the access token from the cookie's refresh token (OAuth `/auth/token`) — no re-login; exits non-zero when the cookie has no refresh token or the exchange fails (fix: `auth login`) |
| `auth logout` | **Destructive**: delete every cookie file alexapy keeps for the account (versioned JSON jar + pickles + legacy txt), verified from a fresh disk re-read. Preview by default; `--yes` to execute. Refused under `--cookie-dir` (that cookie belongs to another app) |
| `auth totp --otp-secret <b32>` | Show the current 2FA code (and seconds left) for an authenticator secret — the code `auth login --password --otp-secret` will send, computable standalone for scripted/CI flows. No session or network involved |
| `auth enroll [--start \| --finish --redirect-url <url>]` | **Device enrollment** (alexapy≥1.34 secureauth): sign in on Amazon's own page, paste the redirect URL back, get a durable refresh token + `mac_dms` (saved chmod 0600) and the session cookie — no proxy, no password. `--start`/`--finish` split the two browser phases |
| `config show` / `config save` | Show / persist the connection profile (email + region) |
| `devices list [--ha-only \| --native-only] [--manufacturer <substr>]` | List smart-home devices with manufacturer + native-vs-HA `source` marker (each HA device shows its mapped entity id) |
| `devices prune --whitelist <file>` | Delete HA-sourced appliances whose entity isn't whitelisted (dry-run default; `--no-dry-run --yes` to execute) |
| `devices delete [<applianceId...>] [--entity <ha.id>] [--name "<display>"] [--verify]` | Delete appliances by id, HA entity, or Alexa display name (`--yes`). Warns on native devices; `--verify` re-discovers and reports which re-synced |
| `devices rename <target> <new-name>` | Rename a device — target = applianceId / endpoint id / display name (`--yes` to execute) |
| `devices rename --pattern 's/RE/REPL/[ig]'` | **Bulk** rename: sed-style regex over every device name (capture groups `\1`); dry-run preview, `--yes` to execute |
| `devices rename --map <file>` | **Bulk** rename from `current name => new name` (or `endpointId => new name`) lines (`#` comments) |
| `devices rename ... --speakable` | Auto-fix new names DACS would reject (hyphens→spaces, strip control chars) |
| `devices duplicates` | Detect devices exposed twice (native + HA twin, or any shared display name) |
| `devices capabilities` | Per-appliance **detail** read from alexapy's GraphQL smart-home query: applianceTypes, capability count, model, connectedVia, HA entityId |
| `devices state [<target>...] [--all]` | Read live smart-home state (power, brightness, colour, temperature…) |
| `devices on\|off [<target>...] [--all]` | Turn appliances on / off (`--yes` to execute) |
| `devices light <target> [--on\|--off] [--brightness N] [--color <name>] [--color-temperature <name>]` | Drive a light's power / brightness / colour (`--yes` to execute) |
| `devices lock\|unlock [<target>...] [--all]` | Lock / unlock via `Alexa.LockController` (`--yes` to execute; verified by re-read) |
| `devices temperature [<target>...] [--all] [--setpoint N] [--adjust N] [--scale celsius\|fahrenheit] [--mode heat\|cool\|auto\|off\|eco\|custom]` | Drive a thermostat's target setpoint / mode (`--yes` to execute; verified by re-read) |
| `discover` | Trigger Alexa smart-home device discovery (`--yes` to execute) |
| `scenes list` | List the smart-home **scenes** (`SCENE`/`SMARTPLAY` appliances) with the phoenix entityId activation uses |
| `scenes activate <target...> [--all]` | Tap a scene — `Alexa.SceneController` `Activate` on `PUT /api/phoenix/state` (`--yes` to execute; `ok` from the controlResponses code) |
| `guard status` | Read Alexa Guard's arm state (away vs home) |
| `guard set away\|home` | Arm / disarm Alexa Guard (`--yes` to execute) |
| `echos list` | List the physical Echo devices on the account |
| `echos bluetooth` | Show the bluetooth devices paired to each Echo, account-wide (name, MAC, connected) |
| `echos pairings [<device>]` | Paired sinks for **one** Echo, with the `address` that `echos connect` takes |
| `echos connect <name\|mac> [--device ...]` | Connect an already-paired bluetooth device to an Echo (`--yes` to execute) |
| `echos disconnect [--device ...]` | Disconnect **every** bluetooth sink from an Echo (`--yes` to execute) |
| `echos wake-words` | Show the configured wake word per Echo |
| `echos wake-word [<device>]` | Show ONE Echo's wake word (default: first online) |
| `echos wake-word-catalog [<device>]` | The wake words an Echo supports **in its locale** (`/api/wake-words-locale`); the configured word marked |
| `echos set-wake-word <device> <word>` | Set an Echo's wake word — matched case-insensitively against that catalog (`--yes` to execute; verified by re-read) |
| `echos dnd` | Read the current do-not-disturb state of every Echo |
| `echos preferences [<device>]` | Per-Echo preferences: **timezone**, locale, temperature/distance units, postal code |
| `echos wifi [<device>]` | One Echo's wifi details (SSID, signal, security, MAC/IP) |
| `echos notification-volume [<device>]` | The "Alarms, Timers, and Notifications" volume per Echo (read) |
| `echos set-notification-volume <device> <0-100>` | Set that volume for one Echo (`--yes` to execute; verified by re-read) |
| `echos equalizer [<device>]` | Per-Echo bass / mid / treble (-6..+6); the whole roster by default, `None` bands for a device with no equalizer |
| `echos set-equalizer <device> --bass -6..6 --mid -6..6 --treble -6..6` | Set one Echo's bass/mid/treble — all three required (`--yes` to execute; verified by re-read) |
| `echos sounds [<device>] [--type alarm\|timer]` | The alarm/timer sound catalog per Echo (read): a summary row per Echo, or the full catalog with the current default marked |
| `echos set-default-sound <device> <sound> [--type alarm\|timer]` | Set an Echo's default alarm/timer sound by id or name (`--yes` to execute; verified by re-read) |
| `echos background <url> [--device ...]` | Set an Echo Show's background to an https image URL (`--yes` to execute; non-https refused before login) |
| `kids profiles` | List the Amazon Kids child profiles in the household (name, age, directedId) |
| `kids status [<device>]` | Amazon Kids state per Echo — every Echo, or one named speaker |
| `kids enable <device> --child <name\|id>` | Turn Amazon Kids ON for an Echo by assigning it to a child profile (`--yes` to execute) |
| `kids disable <device>` | Turn Amazon Kids OFF for an Echo, unassigning it (`--yes` to execute) |
| `groups list` | List device-groups (rooms): name, id, member count/names, child-group count/names |
| `groups create <name> [--entity ... \| --endpoint ... \| --child-group ...]` | Create a device-group with members and/or nested child groups (`--yes`) |
| `groups add <group> [--entity ... \| --endpoint ... \| --device ... \| --child-group ...]` | Add members / child groups to a group by name/id (`--yes`) |
| `groups remove <group> [--entity ... \| --endpoint ... \| --device ... \| --child-group ...]` | Remove members / child groups from a group by name/id (`--yes`) |
| `groups set <group> [--entity ... \| --endpoint ... \| --device ... \| --child-group ...]` | Replace a group's entire member + child-group set (`--yes`) |
| `groups delete <group>` | Delete a device-group by name/id (`--yes` to execute) |
| `multiroom groups` | List the **multiroom music groups** (whole-home audio; stereo pairs/home theater excluded) |
| `multiroom devices [--premise <id>]` | List the WHA-capable Echo speakers that can join a music group |
| `multiroom spaces` | List the device-group spaces a new music group rides under (`spaceId` + name) |
| `multiroom create <name> --member <echo> --member <echo> ... --space <space>` | Create a music group of 2-10 speakers (names or serials; `--yes` to execute; verified by re-read) |
| `multiroom delete <group>` | Delete a music group by name/id (`--yes` to execute; verified by absence) |
| `routines list` | List Alexa routines (behaviors) with trigger utterance + action-target summary |
| `routines run <name\|id>` | Trigger a routine via `behaviors/preview` (`--yes` to execute) |
| `notifications list` | List alarms / timers / reminders |
| `notifications add-reminder <label> --device ... [--in N \| --at MS]` | Create a reminder (`--yes` to execute) |
| `notifications add-alarm --device ... [--in N \| --at MS]` | Create an alarm (`--yes` to execute) |
| `notifications add-timer --device ... --duration N` | Create a timer (`--yes` to execute) |
| `notifications show <id\|label>` | Show one notification (row + the raw record an edit is built from) |
| `notifications pause <id\|label>` | Pause an alarm/reminder (status `OFF`) without deleting it (`--yes` to execute) |
| `notifications resume <id\|label>` | Re-enable a paused alarm/reminder (`--yes` to execute) |
| `notifications reschedule <id\|label> --in N \| --at MS` | Move an alarm/reminder to a new time (`--yes` to execute) |
| `notifications snooze <id\|label> [--minutes N]` | Push an alarm/reminder further out — default 9 min, Amazon's own snooze (`--yes`) |
| `notifications delete <id>` | Delete a notification (`--yes` to execute) |
| `lists list` | The account's lists — shopping, to-do, custom (id, name, type) |
| `lists show <list>` | One list's detail (id, type, archived, version, active-item count) |
| `lists create <name>` | Create a custom list (`--yes` to execute) |
| `lists set <list> [--name <new>] [--archive\|--unarchive]` | Rename / archive / restore a whole list (`--yes` to execute) |
| `lists delete <list>` | Delete a WHOLE list, items and all (`--yes` to execute) |
| `lists items <list> [--limit N] [--pages N] [--status active\|complete] [--contains text]` | Items in a list, paged + filtered |
| `lists add <list> <text>...` | Add items to a list (by name or id; `--yes` to execute) |
| `lists check\|uncheck <list> <item>` | Mark an item complete / re-open it (by name or id; `--yes`) |
| `lists rename <list> <item> <new-name>` | Rename an item (by name or id; `--yes` to execute) |
| `lists remove <list> <item>` | Delete an item (by name or id; `--yes` to execute) |
| `media status [<device>]` | Show what an Echo is playing (state, title, artist, album, provider, volume) |
| `media play\|pause\|next\|previous\|forward\|rewind [<device>]` | Transport control on an Echo (`--yes` to execute) |
| `media stop [<device>] [--all]` | Stop playback on one Echo, or every device with `--all` (`--yes`) |
| `media volume [<device>] --level 0-100` | Set an Echo's volume (`--yes` to execute) |
| `media shuffle\|repeat [<device>] --state on\|off` | Toggle shuffle / repeat (`--yes` to execute) |
| `media play-music <phrase> [--device ...] [--provider ...]` | Play music by search phrase from a provider (`--yes` to execute) |
| `announce <text> [--device ...]` | Speak an announcement on all (or one) Echo (`--yes` to execute) |
| `speak <text> [--device ...]` | Say text on one Echo via TTS — **no announcement chime** (`--yes` to execute) |
| `push <text> [--title ...] [--device ...] [--dropin]` | Push a notification to the **Alexa app** — silent in the house (`--yes` to execute) |
| `dnd <device> on\|off` | Toggle do-not-disturb on a device (`--yes` to execute) |
| `run command "<utterance>" [--device ...]` | Run literal text as if spoken to Alexa — reaches everything (`--yes` to execute) |
| `run sequence <name> [--device ...]` | Run a built-in behaviour (weather, joke, good-night…) (`--yes` to execute) |
| `run sound <alias\|id> [--device ...]` | Play a soundbank sound (`--yes` to execute) |
| `run skill <amzn1.ask.skill...> [--device ...]` | Launch a skill by id (`--yes` to execute) |
| `run catalog [--kind sequences\|sounds]` | List the known sequences / sound aliases (no account needed) |
| `activity history [--limit N] [--hours N] [--device ...] [--contains ...]` | Recent voice turns: what was said and what Alexa replied |
| `activity records [--limit N] [--device ...] [--contains ...]` | The legacy activity feed (carries per-activity ids + status); filters help pick ids for a selective clear |
| `activity last [--limit N]` | The last Echo that answered, and what it was asked |
| `activity clear [--items N]` / `activity clear --device ... --contains ...` / `activity clear --ids <id,...>` | Delete voice recordings — bulk N-recent, or selectively by Echo/text/ids; preview first, `--yes` to execute; irreversible |
| `events status` | Report the push-event stream's readiness WITHOUT opening a socket: the account's websocket URL and whether the saved session has the device-signing key (`mac_dms`) the stream needs |
| `events listen [--timeout S] [--max-events N] [--service ...] [--channel ...] [--contains ...]` | Watch the live push-event stream (read-only — no `--yes` needed): device events as they happen, collected until the timeout / cap / peer close, always disconnecting; filters are client-side |
| `repl` | Interactive shell (default when no subcommand) |

### Multiroom music groups (whole-home audio)

`multiroom` is the app's "Speaker Groups" screen: cluster 2-10 Echo speakers
into one group that plays music *together* (`music everywhere`), or delete
one. Distinct from `groups` (smart-home device groups / rooms) — a music
group **rides under** one of those, via its `spaceId`:

```bash
cli-anything-alexa multiroom devices          # the WHA-capable speakers
cli-anything-alexa multiroom spaces           # device-group spaces a group can ride
cli-anything-alexa multiroom create "Everywhere" \
    --member Kitchen --member Study --member Garage --space Downstairs   # preview
cli-anything-alexa multiroom create "Everywhere" \
    --member Kitchen --member Study --member Garage --space Downstairs --yes
cli-anything-alexa multiroom groups           # list (id, name, member serials, space)
cli-anything-alexa multiroom delete Everywhere --yes               # verified by absence
```

Nothing is sent unless `--yes`. The dry-run pins the exact members and space
verbatim; the executed run resolves members against a **fresh** devices read
and the space against a fresh spaces read (never a cached roster), reports
`created` from alexapy's own post-create re-read, and `ok` is `True` only
when the new group was actually identified on it (`null` when Amazon can't
confirm — a refusal is never reported as success). The delete reports `ok`
from alexapy's verify-by-absence re-read.

### Prune housekeeping

The `devices prune` flow is the scripted version of the manual orphan-cleanup:
HA's `alexa: smart_home:` filter over-exposes entities, creating hundreds of
appliances. Maintain a whitelist of entity ids you actually want exposed (one
per line, `#` comments allowed) and prune the rest:

```bash
cli-anything-alexa devices prune --whitelist exposed-entities.txt          # preview
cli-anything-alexa devices prune --whitelist exposed-entities.txt --no-dry-run --yes
```

Only `manufacturerName == "Home Assistant"` appliances are candidates; native
Hue/Wemo/Tuya appliances are never touched.

### Device-groups (rooms)

`groups` manages Alexa **device-groups** (the "rooms" / groups you see in the
app) over the modern **GraphQL** API at `/nexus/v1/graphql` (the legacy
`/api/phoenix/group` REST endpoint is dead — it hard-401s). Members are
addressed by Alexa endpoint id (`amzn1.alexa.endpoint.*`), by Home Assistant
`--entity` id (resolved to its endpoint via the `endpoints` query — the same
`..._<domain>#<object_id>` tail parse used for appliances), or by Alexa display
name with `--device`. **`--device` is how you target native / non-HA devices**
(e.g. Tasmota-Wemo plugs) that have no HA entity — it resolves a device by its
normalized display name; an ambiguous name aborts and lists the matches.

```bash
cli-anything-alexa groups list
cli-anything-alexa groups create "Den" --entity light.den_lamp --entity media_player.den_tv   # preview
cli-anything-alexa groups create "Den" --entity light.den_lamp --yes                           # execute
cli-anything-alexa groups add "Den" --entity switch.den_fan --yes      # ADD delta (HA entity)
cli-anything-alexa groups add "Den" --device "Lounge Plug" --yes      # ADD a native (non-HA) device by name
cli-anything-alexa groups remove "Den" --entity light.den_lamp --yes   # REMOVE delta
cli-anything-alexa groups set "Den" --entity light.den_lamp --yes      # REPLACE whole member set
cli-anything-alexa groups delete "Den" --yes
```

**Nested / child groups (the rollup pattern).** A group can contain *other
groups* — e.g. a "Downstairs" group made of your per-room groups. Use
`--child-group "<name|id>"` (repeatable, resolved by normalized group name → id)
on `create` / `add` / `remove` / `set`. `groups list` shows each group's child
groups alongside its devices.

```bash
cli-anything-alexa groups create "Downstairs" --child-group "Living Room" --child-group "Kitchen" --yes
cli-anything-alexa groups add "Downstairs" --child-group "Hallway" --yes     # ADD a child group
cli-anything-alexa groups remove "Downstairs" --child-group "Kitchen" --yes  # REMOVE a child group
```

Groups are looked up by id or by friendly name (case/space/punctuation
insensitive). Three API gotchas are handled internally and worth knowing:

- **Member / child-group id lists are GraphQL `[String!]` arrays.** They must
  serialize as real JSON arrays. Passing a single `json.dumps`'d string makes
  GraphQL coerce it into a 1-element list and the server **silently no-ops** (no
  error, nothing changes). The variables builders pass real Python lists.
- **Child groups use `childDeviceGroupIds` + `childDeviceGroupIdsUpdateOperation`**
  (ADD/REMOVE/REPLACE), exactly mirroring the member fields; the child field/op
  are omitted entirely on a member-only call.
- **`create` must not send `associatedUnitIds`** — doing so triggers
  `BAD_REQUEST`. Alexa auto-associates the unit from the member devices, so
  create takes `friendlyName` + `memberDeviceIds` (+ optional
  `childDeviceGroupIds`) only.

### Renaming, duplicates & discovery

```bash
cli-anything-alexa devices rename "Lounge Twigs" "Lounge Lights"        # preview
cli-anything-alexa devices rename light.kitchen_big "Kitchen Spots" --yes
# bulk rename — sed-style regex over EVERY device name (dry-run preview first):
cli-anything-alexa devices rename --pattern 's/^Spots - (.*)/\1 Spots/'
cli-anything-alexa devices rename --pattern 's/^TH - //' --yes
cli-anything-alexa devices rename --map renames.txt                      # 'old => new' lines
cli-anything-alexa devices duplicates                                  # find double-exposed devices
cli-anything-alexa devices delete --name "Old Plug" --verify --yes    # delete + re-check it didn't re-sync
cli-anything-alexa discover --yes                                      # trigger a device-discovery sweep
```

- **`devices rename <target> <new-name>`** renames via the GraphQL
  `setEndpointFriendlyName` mutation. `<target>` resolves in precedence order:
  exact applianceId → exact endpoint id → exact display name → normalized
  (case/space/punctuation-insensitive) display name. **If the target matches
  more than one device** (a native appliance and its Home Assistant twin can
  share a name) the command **aborts and lists the matches** so you disambiguate
  by applianceId or endpoint id.
- **Bulk rename — `--pattern` / `--map`.** `--pattern 's/REGEX/REPL/[ig]'`
  applies a sed-style Python-`re` substitution (capture groups `\1`, flags
  `i` case-insensitive / `g` global) to **every** device's current name; the
  ones that change form the rename set. `--map <file>` reads
  `current name => new name` (or `endpointId => new name`) lines (`#` comments).
  Both print a full `old -> new` **preview table** and are **dry-run by default**
  — re-run with `--yes` to execute. No-op renames (new == old) are skipped.
- **DACS rejects non-speakable names.** Amazon's rename API validates the new
  name through DACS and **refuses hyphens / non-speakable strings**
  (`"Invalid input. Invalid input from DACS"`, `BAD_REQUEST` — e.g.
  `"elt-k8s-1 Temperature"` is refused while `"elt k8s 1 Temperature"` is
  accepted). Pass `--speakable` to auto-transform new names (hyphens → spaces,
  strip stray control chars, collapse whitespace). Without it, the CLI **pre-warns**
  about non-speakable names and, on an actual DACS rejection, shows a friendly
  suggestion instead of the raw GraphQL error.
- **`devices duplicates`** lists every display name exposed by more than one
  endpoint, flagging the classic *native + HA twin* (the same physical device
  surfaced both natively and via the HA bridge). It only reports — you decide
  which copy to drop, then `devices delete` it.
- **`devices delete`** still takes positional applianceId(s), and now also
  `--entity <ha.id>` and `--name "<display>"`, which resolve to the applianceId
  via the endpoints query (same ambiguity-abort rule as rename). **Native
  (non-HA) devices re-sync from their cloud skill/bridge** (e.g. Tuya re-syncs
  from Smart Life, Philips Hue from the bridge), so deleting them in Alexa alone
  often doesn't stick — the command **warns** when a target isn't
  `manufacturerName=="Home Assistant"`, and **`--verify`** re-runs discovery,
  waits ~12s, re-queries, and reports which just-deleted devices **re-appeared**
  (those need removing at source).
- **`discover`** triggers a smart-home discovery sweep
  (`POST /api/phoenix/discovery`).

### Smart-home state & control

`devices state` reads live capability values over `/api/phoenix/state`, and
`devices on/off/light` writes them back. Targets resolve exactly like `rename`
(applianceId / endpoint id / display name, ambiguity aborts), and `--all` is
available on the read and the on/off writes.

```bash
cli-anything-alexa devices state "Kitchen Lamp" --json
cli-anything-alexa devices state --all --json
cli-anything-alexa devices off "Lounge Plug" --yes
cli-anything-alexa devices light "Kitchen Lamp" --on --brightness 40 --color soft_white --yes
```

Locks ride the same `/api/phoenix/state` controlRequests — `Alexa.LockController`
is one more action verb in the family the lights and Guard already use
(`turnOn`, `setBrightness`, `controlSecurityPanel` — now `lock` / `unlock`).
A lock write's response answers nothing useful, so every executed write is
**verified by a fresh re-read**: `ok` is `true`/`false` from the `lockState`
Amazon holds, and `null` when the verify read answered nothing (device
unreachable or throttled) — "could not check", never a silent pass. `JAMMED`
is reported as `lockState` verbatim and counts as `ok: false`.

```bash
cli-anything-alexa devices lock "Front Door" --yes          # verify row follows the write
cli-anything-alexa devices unlock "Front Door" --yes
cli-anything-alexa devices lock --all --json                # every lock on the account
```

Thermostats ride the same controlRequests family — `setTargetSetpoint` /
`adjustTargetTemperature` / `setMode`, the actions the Alexa app itself sends
for the temperature dial (alexapy's `set_light_state` builder has no
thermostat actions, so the request is built locally and sent through
`AlexaAPI._static_request`, exactly like the lock surface). One command, three
verbs: `--setpoint` (absolute) and `--adjust` (relative) are mutually
exclusive; `--mode` may ride along with either ("set to 21 and switch to
heat"). Like the locks, every executed write is **verified by a fresh
re-read** of `Alexa.ThermostatController.targetSetpoint` — three-valued `ok`,
`null` = the verify read answered nothing. An `--adjust` write is verified
against the setpoint as it was *before* the PUT (read just prior), so the
relative nudge is checked against what the thermostat actually held; if that
pre-read answers nothing, `ok` is `null` — never a guessed pass. A thermostat
reporting in the other scale still verifies honestly (69.8 °F ≈ 21 °C — the
comparison converts, with half a degree of cross-scale slack).

```bash
cli-anything-alexa devices temperature "Hall Thermostat" --setpoint 21 --yes
cli-anything-alexa devices temperature "Hall Thermostat" --adjust -1 --scale fahrenheit --yes
cli-anything-alexa devices temperature "Hall Thermostat" --setpoint 21 --mode heat --yes
cli-anything-alexa devices temperature --all --setpoint 21 --json
```

**Scenes — tap what the app taps.** Scenes (Amazon's `SCENE` appliance
vocabulary, plus the sibling `SMARTPLAY` "smart play" markers) are one-tap
commands, not devices. alexapy owns
none of the `Alexa.SceneController` surface, so like the locks and thermostat
the request is built locally and sent through `AlexaAPI._static_request`:
one `Activate` controlRequest per scene on the shared `PUT /api/phoenix/state`.
A scene is *instantaneous* — there is no held state to re-read after the write,
so there is no verify re-read; instead `ok` is read off the write's own
response (`controlResponses[].code`): `true` on `SUCCESS`, `false` on a failure
code, and `null` when the response answers nothing — never a silent pass.
Targets resolve like every other control command, scoped to scenes only (a
light is not a scene and refuses locally), and a scene with `entityId: null`
is listed but not activatable.

```bash
cli-anything-alexa scenes list --json
cli-anything-alexa scenes activate "Movie Night" --yes
cli-anything-alexa scenes activate --all --yes      # every scene (careful)
```

`guard` reads and writes Alexa Guard's arm state:

```bash
cli-anything-alexa guard status
cli-anything-alexa guard set away --yes
```

### Voice commands & behaviours — `run`

`run command` sends **literal text through Alexa's own parser**, which makes it
the single highest-leverage call on the account: anything Alexa understands by
voice — including skills and devices this CLI has no typed command for — is
reachable through it. `run sequence` / `run sound` / `run skill` trigger the
built-in behaviours, the soundbank and a skill by id. Alexa answers *out loud*
and the behaviours endpoint returns no payload, so read back what happened with
`activity history`.

```bash
cli-anything-alexa run catalog                      # the known sequences + sounds
cli-anything-alexa run command "turn off the kitchen lights" --yes
cli-anything-alexa run sequence good-night --device "Bedroom Echo" --yes
cli-anything-alexa run sound doorbell --yes
cli-anything-alexa run skill amzn1.ask.skill.<uuid> --yes
```

Unknown *ids* are passed through (Amazon keeps adding behaviours and sounds), but
an unknown friendly **name** is refused locally with the alternatives listed —
the API answers an unknown sequence with a generic failure that tells you
nothing. `--queue-delay` batches everything issued within that window into one
behaviour node; omit it and alexapy's own per-call default (0 for text/skills,
1.5 for sounds/sequences) applies.

### Voice history — `activity`

```bash
cli-anything-alexa activity history --hours 2 --json            # transcript + Alexa's reply
cli-anything-alexa activity history --device "Kitchen Echo" --contains lights
cli-anything-alexa activity records --limit 50                  # legacy feed, has ids
cli-anything-alexa activity records --device "Kitchen Echo"     # same, filtered — ids for a selective clear
cli-anything-alexa activity last                                # who answered last
cli-anything-alexa activity clear --items 20 --yes              # bulk: the 20 most recent — irreversible
cli-anything-alexa activity clear --device "Kitchen Echo" --yes # selective: only that Echo's recordings
cli-anything-alexa activity clear --contains "weather" --yes    # selective: only turns matching text
cli-anything-alexa activity clear --ids act-1,act-2 --yes       # selective: explicit ids from `activity records`
```

`activity history` uses the privacy view
(`/alexa-privacy/apd/rvh/customer-history-records`) because it is the only feed
carrying **both halves** of a turn. `--hours` is a real query window, not a
client-side filter. `DEVICE_ARBITRATION` rows — the wake-word races Amazon
records when several Echos hear the same "Alexa" — are dropped unless you pass
`--include-noise`. `activity clear` deletes real recordings; when Amazon refuses
an entry (a 404: nothing to delete) the result reports the clear as **partial**
rather than clean.

**Selective `activity clear` (v0.11.0).** `--items` deletes only the N *most
recent* as a block; the underlying endpoint is a per-id
`DELETE /api/activities/<id>`, so the same ids `activity records` carries can name
exactly the recordings meant. `--device`/`--contains` (combinable) fetch the
legacy feed (`--limit`, default 100) and preview the matching rows; `--ids`
deletes ids verbatim without a fetch. Selective modes and `--items` are mutually
exclusive. Every selective run builds ONE plan — the preview is what `--yes`
deletes — and an empty match is reported as "nothing deleted", not an error.
Each id is deleted with its own request and the result is **three-valued**:
`cleared: true` only when every id is confirmed gone; a refused id (404 — no
recording behind it) and an unanswered id get separate lists with their own
remedies, because an unconfirmed id may still exist.

### Media & voice on Echo devices

`media` drives the *physical* Echo speakers (see `echos list`), not smart-home
appliances. `DEVICE` is an accountName or serialNumber; **omit it and the first
online Echo is used**, matching how `announce` and `routines run` pick a runner.

```bash
# what is the kitchen Echo doing right now?
cli-anything-alexa media status "Kitchen Echo" --json

# transport control (dry-run by default, like every other mutation)
cli-anything-alexa media pause "Kitchen Echo"          # preview
cli-anything-alexa media pause "Kitchen Echo" --yes    # execute
cli-anything-alexa media next --yes                    # first online Echo

# volume is a human 0-100 here (alexapy wants 0.0-1.0 — the CLI converts)
cli-anything-alexa media volume "Kitchen Echo" --level 35 --yes

cli-anything-alexa media shuffle "Kitchen Echo" --state on --yes
cli-anything-alexa media play-music "miles davis" --provider SPOTIFY --yes

# stop everything in the house
cli-anything-alexa media stop --all --yes
```

**`announce` vs `speak`.** `announce` (`send_announcement`) plays Alexa's
announcement tone and can fan out to every device. `speak` (`send_tts`) is the
plain say-something path on a **single** speaker with no chime — alexapy
documents TTS `targets` as non-functional, so the CLI binds to the requested
device instead of passing targets.

```bash
cli-anything-alexa speak "the oven is done" --device "Kitchen Echo" --yes
```

**`push` — the silent channel.** `push` sends the message to the **Alexa app**
on your phone (`send_mobilepush`) rather than out of a speaker, which is what you
want from a script that might run at 3am. `--dropin` uses
`send_dropin_notification` instead, whose notification offers to drop in on the
resolved Echo. Both ride the behaviours API, so they still resolve an Echo (the
first online one by default) even though nothing plays on it.

```bash
cli-anything-alexa push "the washing machine finished" --yes
cli-anything-alexa push "check the nursery" --dropin --device "Nursery Echo" --yes
```

Echo state lives under `echos`:

```bash
cli-anything-alexa echos bluetooth --json     # paired phones/laptops, account-wide
cli-anything-alexa echos pairings "Kitchen Echo"   # one Echo, with the addresses
cli-anything-alexa echos wake-words           # ALEXA / ECHO / COMPUTER per device
cli-anything-alexa echos wake-word "Kitchen Echo"  # one Echo's wake word
cli-anything-alexa echos wake-word-catalog "Kitchen Echo"  # the words THIS Echo accepts
cli-anything-alexa echos set-wake-word "Kitchen Echo" computer --yes  # change it
cli-anything-alexa echos dnd                  # current DND state (the `dnd` command writes it)
```

**Echo Show background.** `echos background` sets an Echo Show's background
image (`PERSONAL_PHOTOS` slot) to an https URL. Only **https** is accepted: the
URL is validated before any session is touched, because alexapy merely warns
about plain `http://` and posts it anyway — Amazon then shows nothing.

```bash
cli-anything-alexa echos background "https://example.com/sunrise.jpg" --device "Kitchen Show" --yes
```

**Notification volume.** The volume alarms, timers and reminders play at —
the "Alarms, Timers, and Notifications" slider in the app — is a per-Echo
setting separate from the media volume `media volume` writes. `echos
notification-volume` reads the account-wide state (one row per Echo;
`--json` carries the `softwareVersion` the write URL embeds), and
`echos set-notification-volume` writes it for one Echo. Amazon answers the
write with nothing useful, so the executed write **re-reads** the state and
reports `ok` from what Amazon holds — `null` means the verify read answered
nothing, never a quiet pass. Volumes must be whole numbers 0–100 (the device
stores an integer percentage; `30.5` is refused rather than silently rounded)
and are validated before any session is touched.

```bash
cli-anything-alexa echos notification-volume --json
cli-anything-alexa echos set-notification-volume "Kitchen Echo" 50 --yes
```

**Equalizer: bass / mid / treble.** The Sound-settings sliders of the Alexa
app are three signed bands per Echo, each an integer from **-6 to +6**.
`echos equalizer` reads the whole roster (one row per Echo; a device with no
equalizer — a plug, a display — shows `None` bands rather than disappearing),
or just one device with `echos equalizer "Kitchen Echo"`. `echos
set-equalizer` writes one device, and **all three bands are required**:
Amazon zeroes any band left out, so a partial write would silently flatten
the others to 0. Bands are validated before any session is touched.
Amazon answers the write with nothing useful, so the executed write
**re-reads** the equalizer and reports `ok` from what Amazon holds — `null`
means the verify read answered nothing, never a quiet pass.

```bash
cli-anything-alexa echos equalizer --json
cli-anything-alexa echos set-equalizer "Kitchen Echo" --bass 2 --mid 0 --treble -1 --yes
```

**Alarm / timer sounds.** Every Echo has its own catalog of sounds it can
play for an **Alarm** or a **Timer** (the "Alarms → sound" picker of the
Alexa app) and a default per alert type. `echos sounds` reads the whole
roster — one summary row per Echo (a device Amazon cannot answer for shows
`None` rather than disappearing) — or one device's full catalog with
`echos sounds "Kitchen Echo"`; the current default is marked `default: true`.
`--type timer` switches to the timer catalog.

`echos set-default-sound` writes one device, defaulting to the **alarm**
catalog (`--type timer` for timers). SOUND is matched by sound **id first**
(ids are case-sensitive), then by display name — see the ids with
`echos sounds DEVICE`. The target is resolved against a *fresh* catalog read
(ids are only knowable from it, the same freshness rule the version-gated
list edits follow), so a device record without `softwareVersion` is refused
before anything is sent — the catalog call rides on it. Amazon answers the
write with nothing useful, so the executed write **re-reads** the
default-sound record and reports `ok` from what Amazon holds — `null` means
the verify read answered nothing, never a quiet pass. Preview by default;
`--yes` to execute.

```bash
cli-anything-alexa echos sounds --json
cli-anything-alexa echos sounds "Kitchen Echo" --json
cli-anything-alexa echos set-default-sound "Kitchen Echo" bd0001 --yes
cli-anything-alexa echos set-default-sound "Kitchen Echo" "Bell" --type timer --yes
```

**Wake word.** The words an Echo answers to ("Alexa", "Echo", "Amazon",
"Computer", …) are **per-device** and depend on the model *and* its current
locale — `echos wake-word-catalog` reads the words THIS Echo actually
accepts (`/api/wake-words-locale`; one summary row per Echo by default, the
full word list with the configured word marked `current: true` when you name
a device). `echos set-wake-word` writes one device: WORD is matched
case-insensitively against that fresh catalog (a word the device's locale
does not support is refused, never sent — `sent: false` with Amazon
answering nothing is not a reportable state), so it is validated against the
device's own catalog the same way sound ids are resolved against the sound
catalog. Amazon's put is answered by alexapy's own re-read, and the CLI adds
a one-shot uncached read of its own so `ok` is three-valued (`true` agreement
/ `false` differs / `null` could-not-check). Preview by default; `--yes` to
execute.

```bash
cli-anything-alexa echos wake-word-catalog --json
cli-anything-alexa echos wake-word-catalog "Kitchen Echo"
cli-anything-alexa echos set-wake-word "Kitchen Echo" computer --yes
```

**Per-appliance detail.** `devices capabilities` reads alexapy's own GraphQL
smart-home query (`get_devices_gql`) — the only read that returns
`applianceTypes`, the capability list (shown as a count), `modelName`,
`connectedVia` and the HA `entityId` per appliance. Targeting still resolves
through the canonical `endpoints` query; this is read-only enrichment.

**Bluetooth: connect / disconnect, not pair.** `echos connect` calls
`pair-sink`, which connects a sink that is **already paired** — the initial
pairing handshake (putting the phone in pairing mode, confirming the code) is
Alexa-app/voice-only. A target that isn't in `echos pairings` is refused locally
with the list of what *is* paired, because Amazon answers `pair-sink` for an
unknown address with a bare `200` and does nothing. The name or any spelling of
the MAC resolves the pairing; the `address` string Amazon reported is what gets
posted. `echos disconnect` is **all-or-nothing** — Amazon has no per-sink
disconnect endpoint — so it drops every connected sink on that Echo.

```bash
cli-anything-alexa echos pairings "Kitchen Echo" --json
cli-anything-alexa echos connect "Jon's Phone" --device "Kitchen Echo" --yes
cli-anything-alexa echos connect aa-bb-cc-dd-ee-ff --yes    # any MAC spelling works
cli-anything-alexa echos disconnect --device "Kitchen Echo" --yes
```

> **Device records are adapted, not passed through.** alexapy's device-bound
> methods read `device_serial_number` / `_device_type` / `_device_family` /
> `_locale` as **attributes** off the object handed to `AlexaAPI(device, login)`,
> but `get_devices()` returns plain dicts. `core/device_ref.py` translates one
> into the other; passing the raw dict raises `AttributeError` from inside
> alexapy (its `_catch_all_exceptions` decorator re-raises anything that isn't a
> connection/login error). Every device-bound call site goes through `DeviceRef`.

### Amazon Kids (child mode)

`kids` reads the household's child profiles and turns Amazon Kids on/off per
Echo by assigning the speaker to a child. Because that changes what the speaker
will *do* (kid-safe content, restricted purchasing/calling), `enable`/`disable`
require an explicit target Echo rather than defaulting to the first online one.

```bash
cli-anything-alexa kids profiles --json          # name, age, directedId
cli-anything-alexa kids status                   # every Echo
cli-anything-alexa kids status "Playroom Echo"   # just one
cli-anything-alexa kids enable "Playroom Echo" --child Alice --yes
cli-anything-alexa kids disable "Playroom Echo" --yes
```

**These writes report nothing, so the CLI verifies.**
`enable_child_mode`/`disable_child_mode` are declared `-> None` and wrapped in
alexapy's `_catch_all_exceptions`, so a rejected request and a successful one
look identical at the call site. Worse, the assign rides a *different* host (the
localized parent dashboard, `parents.amazon.co.uk` / `eltern.amazon.de`) with a
*different* csrf token (`ft-panda-csrf-token` echoed into `x-amzn-csrf`), and
alexapy only logs at **debug** if that token is missing — so a rejected assign is
silent. Every write here therefore re-reads the device state afterwards and
reports `ok` from what Amazon actually holds. An unknown child name is refused
locally with the known profiles, and siblings sharing a first name abort with
their `directedId`s.

> **"Unknown" is not "off".** `get_child_mode` returns `None` when the state
> could not be read, which is a different answer from `False`. `kids status`
> leaves the column blank in that case rather than reporting kids mode as off.

### Routines

`routines list` surfaces each routine's trigger utterance and a best-effort
**action-target** summary (action-node type / operations / SmartHome target id),
parsed from `/api/behaviors/v2/automations`.

> **Editing an existing routine is brittle and destructive — do it in the Alexa
> app.** It is not cleanly impossible: `updateAutomation` is rejected (*"not
> supported for automation type: ROUTINE"*) and a REST `PUT` 404s, but
> `batchUpdateAutomations` *does* mutate a `ROUTINE` — it needs an opaque
> scripted-source blob the read API won't return, so a malformed attempt
> **partially applies** (it can strip the routine's action and leave it
> action-less), and the `/api/behaviors/v2/automations` read goes **stale** so
> you can't even trust it to verify. This CLI therefore **list**s and
> **trigger**s routines but does not edit them.
>
> **Re-probed 2026-10-07 (create/update/delete still not scriptable):**
> - REST writes are closed: `POST /api/behaviors/automations` and
>   `/api/behaviors/v2/automations` return **401** with the CSRF header, and also
>   with the app's OAuth access token as `x-amz-access-token` or `Bearer`.
> - GraphQL `batchCreateAutomations(ScriptedAutomationInput{type: ROUTINE,
>   settings})` answers `INTERNAL_FRAMEWORK_FAILURE` for every `settings` shape
>   tried (the legacy automation object, the same as a JSON string, wrapped in
>   `{"automation": …}`, `sequenceJson`, empty id), with or without the token.
>   The format is undocumented; the Alexa app's own bundle is the only source.
> - Reads that DO work: `GET /api/behaviors/automations/<automationId>` (no `v2`)
>   returns one routine in full; GraphQL `automations(input:{filter:{types:[ROUTINE]},
>   limit:<=20, includeSourceCode:true})` needs an `Accept-Language` header (the
>   `locale` input is ignored) and returns `Routine` objects without `settings`.
> - A routine's light actions usually target **groups**
>   (`virtual@LIGHT@<customer>` + `filter.groupId`, or the group id itself), so
>   "make routine X also switch device Y" is often a `groups add`, not an edit.
> - The Alexa app's bundle (com.amazon.dee.app, Hermes `index.bundle.hbc`) shows the app
>   itself creates/updates routines via REST `POST /api/behaviors/automations` and
>   `/api/behaviors/automations/{automationId}`, auth added by its native layer. Replaying
>   that with cookies + csrf + an ADP device signature (`x-adp-token`/`x-adp-signature`,
>   `SHA256WithRSA:1.0`, HA's registered-device `mac_dms`) still returns **401** on
>   `alexa.<region>` and 400 on `eu-api-alexa.amazon.com`. Note HA stores that device key as
>   PKCS#8, so alexapy's own signer (which wraps it as `RSA PRIVATE KEY`) cannot load it.

### Alarms, timers & reminders

`notifications` lists, creates, **edits** and deletes the `/api/notifications`
surface. An edit targets a notification by **id or label** and is planned
before it is written: the dry-run prints the exact `field: from -> to` diff, and
`--yes` applies that same plan.

```bash
cli-anything-alexa notifications list --json
cli-anything-alexa notifications show "Wake up"          # row + the raw record
cli-anything-alexa notifications pause "Wake up"         # preview the diff
cli-anything-alexa notifications pause "Wake up" --yes   # status ON -> OFF
cli-anything-alexa notifications resume "Wake up" --yes
cli-anything-alexa notifications snooze "Wake up" --minutes 15 --yes
cli-anything-alexa notifications reschedule "Wake up" --in 3600 --yes
cli-anything-alexa notifications repeat "Wake up" daily --yes
cli-anything-alexa notifications repeat "Bin night" weekly --days Tue --yes
cli-anything-alexa notifications repeat "One-off alarm" none --yes   # clear the rule
cli-anything-alexa notifications delete <id> --yes
```

**Recurring alarms & reminders.** Alarms and reminders can repeat, exactly the
way the app's "Repeats" picker does. New ones take `--repeat
daily|weekdays|weekends|weekly` (add `--days Mon,Thu` with `weekly` to name
the weekdays), and `notifications repeat` sets or **clears** the rule on an
existing alarm/reminder. Under the hood this writes Amazon's
`recurringPattern` (`DAILY` / `WEEKDAYS` / `WEEKENDS` / `WEEKLY`) plus
`rRuleData.byWeekDays` for a named-day weekly rule; `none` removes both fields
(the explicit absence the app writes for "no repeat"). `notifications list`
gains a `recurring` column, edits keep the rule (whole-record PUT), and
`repeat` obeys the same plan → dry-run diff → `--yes` → verify cycle as every
other edit. Timers cannot repeat — a timer counts down exactly once — so the
CLI refuses before any write.

**An edit is a whole-record PUT, not a patch.** `/api/notifications` *replaces*
the notification with the body it is given, so every edit starts from the record
Amazon returned and changes one or two fields. A hand-rolled minimal body is
accepted silently and quietly drops what it omitted (recurrence, the owning
device) — which is why `notifications show` exposes the raw record.

**A reminder fires off its LOCAL wall-clock fields.** Alongside `alarmTime`
(epoch ms), a record carries `originalDate`/`originalTime` — the date and
time-of-day *in the owning Echo's timezone* that the app shows and the schedule
is rebuilt from. Moving `alarmTime` alone leaves those stale, so
`reschedule`/`snooze` rewrite them using that Echo's own `timeZoneId` from
`echos preferences`; the `tz` field in the output says which clock was used, and
falls back to `UTC` (visibly) when the preference can't be read.

**Pause ≠ delete, and a paused alarm keeps its schedule.** `pause` sets
`status: OFF`, leaving the alarm (and its recurrence) in the list; `resume` puts
it back. `snooze` defaults to Amazon's own **9 minutes** and measures from the
alarm's time when that is still ahead, or from *now* when it has already fired.

> **Timers cannot be rescheduled or snoozed.** A timer counts down via
> `remainingTime` from the moment it was set and has no `alarmTime` to move, so
> the CLI refuses locally (before any write) and tells you to delete and
> recreate it.

> **The PUT can't tell you it worked, so the CLI re-reads.** `set_notifications`
> is wrapped in alexapy's `_catch_all_exceptions`: a rejected request and an
> accepted one both come back empty. Every edit therefore re-reads the
> notification afterwards and reports `ok` from what Amazon actually holds —
> and `ok: null` (with a note) when Amazon throttled the verify read, because
> "could not check" is not "did not work".

Ambiguity is refused, never guessed: two alarms sharing the label *"Wake up"*
abort with both ids so you can pick one, the same rule `devices rename` follows.

### Shopping & to-do lists

`lists` reads and writes the Alexa app's list surface — the shopping list, the
to-do list and any custom lists — which lives on Amazon's **www** host at
`/alexashoppinglists/api/v2/...` (not `alexa.amazon.<tld>`), so the calls ride
alexapy's session helper with the right subdomain. Items are addressed by
**name or id**, lists by **name or id**, and every write is dry-run by default,
`--yes`-gated, and **verified by re-reading** the list afterwards.

```bash
cli-anything-alexa lists list --json                     # shopping / to-do / custom
cli-anything-alexa lists show Groceries --json           # one list: type, archived, version, count
cli-anything-alexa lists create Groceries --yes          # a new custom list
cli-anything-alexa lists set Groceries --name Pantry --yes  # rename (or --archive / --unarchive)
cli-anything-alexa lists delete Groceries --yes          # whole list, items and all
cli-anything-alexa lists items Shopping                  # what's on the list
cli-anything-alexa lists items Shopping --status active  # or --complete / --contains tea
cli-anything-alexa lists add Shopping "Oat milk" "Tea" --yes
cli-anything-alexa lists check Shopping "Oat milk" --yes     # mark complete
cli-anything-alexa lists uncheck Shopping "Oat milk" --yes
cli-anything-alexa lists rename Shopping "Oat milk" "Oatly" --yes
cli-anything-alexa lists remove Shopping "Oat milk" --yes
```

Three API traits are baked in:

* **Writes are version-gated.** Every item carries a `version`; the
  check/uncheck/rename/delete URLs must send the version *as read*, so an edit
  reads the item fresh (never from a cached row) and dry-run previews show the
  version the `--yes` run will send. A stale version (a concurrent edit — Home
  Assistant or the app) is refused.
* **The writes answer nothing useful, so every write re-reads.** Add reports
  each name's status from a fresh page (`active`/`complete`, or `null` when the
  item is not on page 1 of a long list — "added, not visible yet" is not
  "failed"); check/uncheck/rename report `ok` from what Amazon actually holds;
  `remove` reports `verified` from the item's absence.
* **The items fetch is paginated** (`nextToken`); `lists items` follows
  `--pages` pages at `--limit` (max 100) per page and says whether more remain.

Ambiguity is refused, never guessed: two custom lists with the same name (or
two items with the same name) abort with the ids to pick from.

**Whole lists** (0.18.0) ride the same host one level up, the app's list
buttons: `lists create <name>` (POST), `lists show <list>` (the per-list
envelope — type, archived flag, current version, active-item count), `lists
set <list> --name <new> --archive` / `--unarchive` (rename + archive, PUT) and
`lists delete <list>` (DELETE). The list edits are version-gated too — the
version comes from a fresh `/<id>/fetch` read, pinned in the dry-run preview —
and verified by re-read: rename/archive report the harness-wide three-valued
`ok` from what Amazon holds afterwards, `delete` reports absence from a fresh
roster. Created lists report `verified: true` when the roster lists the new
name and `null` when it hasn't caught up yet (never a premature `false`). Two
caveats the API imposes: an archived list may drop out of the roster (pass the
list id to `lists set --unarchive` it), and `lists set`/`lists delete` refuse
when Amazon exposes no version to gate on.

### Account & device introspection

```bash
cli-anything-alexa auth whoami --json      # customer id / name / email / Prime Music
cli-anything-alexa echos preferences       # timezone + locale + units per Echo
cli-anything-alexa echos wifi "Kitchen Echo"
```

`auth status` checks the **cookie**; `auth whoami` checks that the cookie still
buys an **account** (`/api/users/me`) and exits non-zero when it doesn't — the
sharper signal when a rotated Home Assistant cookie has gone stale underneath
you. `echos preferences` is also the read that explains a notification edit's
`tz`.

### Push events — `events`

```bash
cli-anything-alexa events status --json                # stream readiness, no socket
cli-anything-alexa events listen                        # watch live for 30s
cli-anything-alexa events listen --timeout 120          # watch for two minutes
cli-anything-alexa events listen --max-events 5         # stop after 5 events
cli-anything-alexa events listen --service FABE         # the protocol frames, not tuning chatter
cli-anything-alexa events listen --channel events --contains "light" --json
cli-anything-alexa events listen | tee events.log       # record what the smart home does
```

Everything else in this CLI **pulls** — the CLI asks, Amazon answers. The
push-event stream is the one surface that **pushes**: after login, Amazon
keeps a WebSocket open on the account's dp-gw gateway (`dp-gw-na-js` on
`amazon.com`) and delivers device events to the app as they happen. The CLI
rides alexapy's own `WebsocketEchoClient` (the TWIG binary protocol is not
re-implemented); each decoded event is rendered as a row — service (FABE/TUNE),
channel (`handshake`/`events`/`heartbeat`), message type, device, payload.

`events status` reports the websocket URL and whether the saved session still
carries the **device-signing key** (`mac_dms`) alexapy needs to build a client
— a cookie imported from an arbitrary source may lack it, in which case the
listen is refused up front (no socket opened) with the fix: re-authenticate.
`events listen` is read-only, so it does not need `--yes`; the `--contains`
filter matches against the payload JSON too. Every failure (connect refused,
protocol error, close hiccup) lands in the summary's `error` — a listen that
saw nothing never lies about why.

## Whitelist file format

```
# lights + switches I expose to Alexa
light.kitchen_big
switch.barista_machine_power   # inline comments allowed
sensor.master_bedroom_sensor_temperature
```

## Config / profile

`~/.config/cli-anything-alexa/config.json` (mode 0600) stores only the account
email and region. The cookie pickle sits alongside it as
`alexa_media.<email>.pickle`. **Neither is ever committed.** Per-key env
overrides: `CLI_ALEXA_EMAIL`, `CLI_ALEXA_URL`.

**Where the cookie lives** is resolved once, deterministically, by this
precedence: `--cookie-dir <path>` flag → `CLI_ALEXA_COOKIE_DIR` env →
`$HOME/.config/cli-anything-alexa` (only when `$HOME` is a real directory) → a
stable `/tmp/cli-anything-alexa` fallback. The fallback matters in containers
where `$HOME` is unset or `/`: without it a write (`import-pickle`) and a later
read (`auth status`) could disagree on the directory. With `--cookie-dir`/env
set the CLI reads the cookie **in place** at `<dir>/.storage/alexa_media.<email>.cookies`
(HA's layout) and never copies into it.

## Gotchas

- **Unofficial API.** Endpoints can change; heavy use can trip Amazon's bot
  defences. Treat it as best-effort.
- **Region matters.** A `amazon.co.uk` account talks to `alexa.amazon.co.uk`.
  Set it with `--url amazon.co.uk` / `--url amazon.com` and persist via
  `auth login` or `config save`.
- **Mutations are guarded.** Everything that changes state is dry-run by default
  and needs `--yes`.
- **Proxy URL reachability.** The login proxy binds loopback by default; from a
  remote/headless host, SSH-tunnel the port or use `--host 0.0.0.0`.

## Tests

```bash
pip install -e '.[test]'
python3 -m pytest tests/ -v
```

The tests cover the **pure logic** — appliance-id → entity parsing, whitelist
filtering / prune planning, table formatting, notification payload builders +
edit planning (id/label resolution, whole-record diffs, local wall-clock
recomputation, snooze arithmetic),
device-group GraphQL variables builders / name-normalization / lookup /
entity→endpoint resolution, smart-home capability-state decoding, sequence /
sound / skill-id normalisation, activity-feed flattening, bluetooth address
canonicalisation and proxy-URL formatting — plus the live wrappers against a fake
`AlexaAPI` and every CLI command path (including the **dry-run-by-default**
contract on all mutating commands). No `alexapy` traffic and no live account.

```bash
python3 -m pytest tests --cov=cli_anything --cov-report=term-missing
```

1329 tests, 90% statement/branch coverage; CI fails the build under 87%.

## License

MIT — see [LICENSE](LICENSE).
