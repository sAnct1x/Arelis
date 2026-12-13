# How the code is put together

This is a map of the tree as it exists right now. Install steps and
day-to-day use live in the [README](../README.md). This doc is how it
actually works underneath. Living notes for whatever you've checked
out are in [whats-new.md](whats-new.md).

Arelis is a local tool-calling agent running on this PC. The model
itself never leaves this machine. Everything outside it (the web,
your files, mail, whatever) only happens because a tool call you
started reached out, or because you approved a card asking for
permission.

## Ways in

| How | When |
|---|---|
| Window (`.\scripts\run_ui.ps1`) | Normal day-to-day use: chat, docks, Settings |
| CLI (`arelis --cli`) | Same brain, just in a terminal |
| Core (`.\scripts\run_core.ps1`) | Background only: phone messages, jobs, no window at all |
| Tray | Window's hidden but she's still running. The taskbar X and the title bar's close button just hide her. **Quit Arelis** in the tray is the actual exit |
| Job (`arelis --run-job <id>`) | One unattended turn, then an email with the result. See [jobs.md](jobs.md) |

Core and the UI talk to each other over a small loopback bridge, which
is why inbound texts and "open the window" still work even when the
window itself is closed. The glass treats a core as present only when
the core lock is held. Another window's ingest is not a core; if the
core never answers, the glass binds `:8765` itself. `--core` never
runs the first-open setup wizards. It just uses whatever defaults
exist until the window is actually opened.

The phone app is a LAN companion, not a second copy of Arelis. The
app itself is `android/arelis-notify/`. When your PC is reachable,
chat on the phone is literally the same live session. When it isn't,
the phone keeps its own seat and just picks up the conversation.
Any Gemma-generated words from that time sync back once the PC is up
again. The APK and the on-phone Gemma copy come from this PC when they
are here (`/companion/*` on ingest). Off the LAN, phone and PC meet
through `arelis/relay/`, a mailbox that cannot read the bytes. If the
house is not holding a poll, the phone is told to use Gemma. See
[notify-inbound.md](notify-inbound.md).

## First open

It's not really a tour: just two questions, and only in the window:

1. Which folder is she allowed to read, create, change, and delete
   in?

Chat is llama.cpp. First open looks at this PC and downloads a chat
model. She does not download the llama-server program. If a copy has
already pinned `llamacpp.model` in `config.local.yaml` and that file
is on disk, chat uses it. Vision support waits until the first time
you actually send a picture. More on all this in [models.md](models.md)
and [first-run.md](first-run.md).

## What happens in one turn

The window, the CLI, a scheduled job, and the tray-restore check all
build the same brain through `arelis/core/seat.py` (`build_seat`).
The core process is separate: it holds the lock and `:8765`, and the
window attaches over loopback.

1. Your text (or a voice transcript) hits the orchestrator
   (`arelis/core/orchestrator.py`). That class is three mixins
   (turns, slash, and confirm), so a reply and an Allow
   can land while a turn is already running. Typed and spoken input
   share this exact same path once the transcript exists. Only one
   turn runs at a time.
2. Slash commands (`/role`, `/project`) get handled right here.
3. `AgentLoop.run` (`arelis/core/agent_loop.py`) only prepares and
   loops. `turn_prepare.py` builds the prompt, the turn goal, and the
   round budget. `turn_round.py` streams one model round. Tool
   schemas are already sitting in the prompt from the launch seed, so
   she may go ahead and call tools. A call goes through
   `turn_dispatch.py` (Allow) and `turn_execute.py` (run it, then the
   finish gates). Most of the rest of `arelis/core/` sits beside that
   loop: preflight, redirects, force-calls, the SMS and mail
   completers, evidence, exactness. Those correct a bad call. The
   model does not own them.
4. Risky actions pause for your input. A drive you already asked for
   doesn't need to pause again. On **sodium** mail and texts always
   pause, no exceptions. **Filament** confirms sends, deletes, and
   calendar writes the same way. She asks out loud, and a spoken yes
   is the approval. A calendar change you already named stays light,
   the same as sodium, except a delete, which always pauses. Image,
   opening a page, a workspace write, and opening something on the
   desk stay free on filament. `run_script` still stops and waits.
   See Themes below.

   Pay and Checkout follow the browser allow switch. With that switch
   on, the card still shows when you named the job. With it off, no
   card is shown. Windows permission prompts follow the desktop allow
   switch the same way. The page and the desk still refuse the click.
   Skipping the card leaves Pay and the permission prompt unpressed.
   On the filament testing face those calls still pause, because that
   face treats them as destructive and does not consult the switches.

   Replacing an existing file stays on the files switch. It does not
   always ask. Delete does. A save that overwrites a file you asked
   for is ordinary file work. Turning file asks off would mean nothing
   if every overwrite still raised a card.

   An old settings file that turns mail and texts off is ignored. There
   is no extra notice. The allow screen already locks that box on and
   says every mail and text always asks, and the house menu reports
   that gate as on.
5. Tool results flow back into the turn, and she answers based on
   what she actually got back, not what she expects to get back.

If she's about to state a number she can't actually back up, the
finish gates can step in and have her decline to sound confident
instead.

Native tool calling is the normal path here. The JSON fallback only
kicks in when the model server rejects the tools array outright, or when the
first round comes back empty with no tool called yet. If a tool
already succeeded earlier in the turn and the next round comes back
with empty chat content, she just answers from that existing result
rather than dropping into JSON mode. Writes and sends still wait for
your approval regardless of which path she took to get there.

The confirmation card itself is written in plain human language:
"text wife," "write note.txt". Nothing cryptic. **Deny** only
blocks that one step. **Stop** ends the whole turn. A busy turn is cut when it goes quiet
(`ui.hung_turn_s` 60s with no new text, 180s before the first token
or during a tool, 600s for the whole turn). If she already
has tool results, that ceiling tells her to close from what she has,
and a shorter second clock hard-stops only if that close never comes
back. If she has nothing yet, it cancels like Stop, worded as a hang.
Conversation mode (and anything still listening after a wake word) can hear
"allow," "deny," "stop," or a spoken edit to a draft without needing
to start a whole new turn. After a stop, the next thing you say is
just treated as ordinary conversation. She only gets a quiet note
that she was stopped. Idle wake stays deaf on purpose, so background
noise like Discord chatter never accidentally becomes a decision.
**Settings → Allow** is where the full list of what she can do
without asking lives. Mail, texts, and calendar access never
piggyback on approval for something else.

Even a tiny ask (the time, a greeting, a "thanks," "who are you")
still sends the full tool schema array, so the prefix cache stays
intact. What it skips is the unmatched-web floor, the "call a tool
first" nudge, and holding back the answer until a tool round finishes.
Those small turns just stream straight through. "Who is this"
(pointed at a photo, or someone on TV) isn't treated as an identity
question and may still trigger a search. Something like "what time
is it in Tokyo" still needs an actual tool call. Anything that comes
back genuinely unmatched still fails open rather than silently
refusing.

A one-line **turn goal** (`arelis/core/turn_goal.py`) is derived after
preflight. It can drop an expected tool that contradicts the ask
(weather on a battery paper), refuse to inject an SMS body the
recipient should not read, and refuse to finish on a receipt that
does not serve the goal (a captcha is not a research report). The
regex layer still picks the first tool; the goal is the unlock.

**Native tool calling & prompt hints:** Tool selection comes from the
model's own native tool calling against the full skinny tool schema array
and prior tool receipts. `agent.native_tool_calling` (config flag, default
`false`) toggles parameter hints and nudges when the ask names a tool that
has not run yet. Safety gates (SMS/email send locks, Allow/Deny confirm
cards, and exactness/honesty floors) remain active either way. See
[models.md](models.md) for details.

**KV cache prefix & optional reasoning effort:** Multi-round turns and
same-model rewarm preserve the KV cache prefix (`arelis/llm/startup.py`),
and every request keeps the tool schema surface aligned (optional
embodiment cues sit in the stable prefix). Spoken replies set
`enable_thinking: false` per request so TTS can start on the first clause.
Optional `agent.reasoning_effort` (scalar or per-role map in
`data/config.local.yaml`) forwards `reasoning_effort` to `llama-server`
only when explicitly configured and `think is not False` (omitted by
default).

Every launch after the first pins the chat model, then seeds
the model server's prefix cache (`arelis/llm/startup.py`) with the persona, the
telegraph policy, and the skinny tool schema array: about 5,500
tokens, identical every single turn. On a 12 GB card, that seeding
used to take roughly 40 seconds on the fat prefix; the seed is now
about a third the size. After that, a warm hello takes about
a second. The window shows **loading the model…** while that seed is
running. It won't say **thinking…** until an actual turn has
started.

## Packages

| Piece | Path | Job |
|---|---|---|
| Bus | `arelis/core/bus.py` | Events between the UI and the brain |
| Seat | `arelis/core/seat.py` | One constructor for the window, CLI, job, and tray-restore brains |
| Orchestrator | `arelis/core/orchestrator.py` | One turn at a time. Mixins: `orchestrator_turns.py`, `orchestrator_slash.py`, `orchestrator_confirm.py` |
| Agent loop | `arelis/core/agent_loop.py` | Shell around one turn. The body is `turn_prepare.py`, `turn_round.py`, `turn_dispatch.py`, `turn_execute.py`, plus the corrective modules beside them (preflight, redirects, finish gates) |
| Skills | `arelis/core/skills.py` | Which tools she leans toward |
| Router | `arelis/llm/` | Picks the role model, warms it, unloads it |
| Setup | `arelis/setup/` | First-open flow: hardware, model, voice weights, pulling |
| Startup | `arelis/llm/startup.py` | Pins the chat model, seeds the prefix cache |
| Tools | `arelis/tools/` | Everything she can actually call (registry lives in `__init__.py`) |
| Jobs | `arelis/jobs/` | The unattended runner plus Task Scheduler integration |
| Browser | `arelis/browser/` | Her own Chrome instance |
| Desktop | `arelis/desktop/` | Drive the user's Windows session (open, type, click). The `desktop` tool is the front door |
| UI | `arelis/ui/` | Sodium window (`app.py` is five mixins: build, chrome, lifetime, turns, aliases). Docks are hosts. Filament is a second GUI on the same window |
| Presence | `arelis/presence/` | Core process, tray, IPC, the `:8765` lock |
| Guard | `arelis/guard/` | House watch: inbound limits, bad-token lockout, outbound API budget. The `watch` tool only reads the snapshot |
| Relay | `arelis/relay/` | Off-LAN mailbox between the phone and the PC. Blind to the bytes |
| Notify | `arelis/notify/` | In-app pill, card, and inbox. Not a dock |
| Briefing | `arelis/briefing/` | Deterministic daily digest for the briefing job. Not a free-form prompt |
| Location | `arelis/location/` | Where you are. A typed profile always wins. Timezone comes from the OS locale. Coordinates come from an opt-in IP lookup, and nothing here calls the network unless that lookup is on |
| Research | `arelis/research/` | Deterministic multi-source report (excerpts, not an LLM synthesis). The tool is `research_report` |
| Eval | `arelis/eval/` | Scripted board. Scores whether the guards still catch a canned mistake. It does not score live tool choice |
| Voice | `arelis/voice/` | Listening and speaking; `prepare.py` is the first-open fetch. See [voice-wake.md](voice-wake.md) |
| Spatial | `arelis/spatial/` | World engine, grants, hand-tracking takes. Pose input is not a chat turn |
| Earth | `arelis/earth/` | Native Qt Quick 3D Earth Zone V2 inside Reality: Esri Satellite / Dark / Streets tiles up to Z17, 3D buildings, live orbital/flight/maritime/camera/event feeds, watch zones, and DVR. See [earth.md](earth.md) |
| Physics | `arelis/physics/` | Reality's solar system: Horizons initial conditions, REBOUND, IAU attitude |
| Sentinel | `sentinel/` + `arelis/ui/overseer_runtime.py` | Background research/integrity swarm + native Qt Quick 3D Overseer window (`sentinel_host.py`). See [sentinels.md](sentinels.md) |
| Calendar | `arelis/calendar/` | Google / Outlook OAuth. See [calendar-oauth.md](calendar-oauth.md) |
| Memory | `arelis/memory/` | SQLite archive plus recall |
| Config | `arelis/config/default.yaml` | Shipped defaults; overrides live under `data/` |
| Paths | `arelis/paths.py` | Resolves installed vs. checkout roots. Always use this. Never hand-write a path for a write |

Only one chat model ever sits in graphics memory at a time. Chat is
Qwen3.6 35B-A3B on llama.cpp. The recommended file is 22.1 GB. A
machine with less memory uses the smaller file, 16.6 GB. The shipped
name in `default.yaml` is `Qwen3.6-35B-A3B` for both Fast and
Research. Research mode is just a deeper reasoning loop on the same
weights. File work always stays on Fast. That model can see images
itself, so `models.vision` only exists as a fallback for a model that
can't. Full details in [models.md](models.md).

The persona text and the compact tool-policy block stay byte-identical
across every turn. Shipped config keeps the full skinny tool schema
array (`skill_tool_subset` and `research_tool_subset` are both false).
A per-turn 6-tool subset was actually tried and measured, and it lost:
because the array sits near the front of the prompt, shrinking it
blows out the prefix cache and turns a ~3 second prefill (after the
initial seed) into ~17 seconds, every single turn.
`scripts/measure_tool_surface_prefill.py` has the receipts.
Independent reads within the same round can run concurrently; writes
and anything pause-gated always run one at a time.

Two things are still allowed to change the tools JSON on purpose:
`send_sms` / `send_email` stay hidden unless the current message
actually asked to send something (a safety measure: a plain greeting
used to accidentally replay the last draft). If
`skill_tool_subset` is missing from a partial config, the loop
defaults it to false. Don't flip it on just to "go faster."

## The window

`arelis/ui/app.py` is the sodium window: five mixins on one Qt window
(build, chrome, lifetime, turns, aliases). Docks are hosts, not
methods on that file. Filament is a second GUI on the same window.

An empty session is orbit: a warm void, a ring, and a text box
underneath it. Typing stays there until you actually send it. Once
you do, you land in the full workbench: chat, composer, and docks.

| Piece | Job |
|---|---|
| Composer | Idle: a centered prompt box. Workbench: a bottom row plus Fast / Research toggle |
| Title strip | Arelis branding, view menu, settings, window buttons (delegates frameless top-border resize; paired with a bottom-right `WindowSizeGrip`) |
| Readiness | the model server status and a house indicator. Mail / SMS / calendar only show up here once connected |
| Chat stage | Empty-session view, the streaming answer, Sources, allow / deny cards. The last finished answer gets a **copy · again** option |
| Drive strip | Stop / Pause / your-turn controls while her browser or the desk is actively driving |
| Thinking dock | The actual thinking paragraph. A tool errand shows as one line in that stream. Housekeeping info (model loaded, speech status) sits in a footer, not mixed into the reasoning. Failures also go to the conversation line so a closed Thinking dock is not a dead drop |
| Camera dock | Webcam still image. View → Camera / Ctrl+5. Inside Reality: Track / Record |
| History dock | Past sessions (shown as **new chat** if untitled), grouped today / yesterday, plus pending facts to approve or reject |
| Notifications | Inbound texts, shown while the UI is open |
| Contacts | People you can text, under View → Contacts / Ctrl+6 |
| Calendar | Local tile, Ctrl+7: month / week / day / agenda views, plus tasks and jobs. Empty of any Google events until you authorize |
| Settings | Audio / window / allow / notify / roots / memory. Mail is a form on Notify: Gmail address and app password. The password is not shown again after Apply, and it is stored in `data/secrets.yaml`. Phone pairing (the QR and a token) is on that same tab. Calendar OAuth is not a Settings tab. Use `arelis --auth-calendar` (see [calendar-oauth.md](calendar-oauth.md)) |
| Themes | View → Themes. **Filament** is the main theme and the default for new installs; **Sodium (legacy)** and **Night (legacy)** stay fully working. An install that never picked a theme before filament became the default is pinned to sodium on first load (`config.settle_theme`). Filament is made for a row of desks: three monitors is the intended layout; 1 and 2 still work. Saved to `data/config.local.yaml`. Confirms change with the face: sodium raises the Allow card, filament asks out loud. Sends, deletes, and calendar writes pause on filament the same as the other themes, and a spoken yes is the approval. A calendar change you already named stays light, the same as sodium, except a delete, which always pauses. Image, opening a page, a workspace write, and opening something on the desk stay free on filament. Switching theme switches that policy. Filament is a desk presence: coil at first rest or away-idle, unwrapped once in use. Slim title bar, say “hey arelis”, and 1 / 2 / 3 stay on the primary desk. 1 / 2 / 3 are desk counts, not Windows monitor numbers; default is one primary desk. Text lives on the chat plate. The thinking title breathes while a turn is running. Each title has its own particle on the current (same motion as the word). Click the bead or the word. HWND stays opaque; tiles are floating resizable plates. The field paints a horizontal band and remasks only on span / resize, not every atmosphere tick. Dust stamps live in RAM; camera preview convert is a worker, not the HWND thread |
| Display | Same model as Chrome / VS Code / Office. Qt 6 per-monitor DPI: a 4K panel at 150% is ~2560×1440 logical, not a second 4K mode. First-launch size (1440×900) shrinks to the current work area so 1080p fits; 2K and 4K stay that size until you maximize. Restored geometry that landed on an unplugged monitor moves back. Settings → window → Interface scale is an optional zoom on top of the OS (`ui.scale`, default 1.0, needs a restart). Chat text size is just the transcript (Ctrl+= / − / 0). |
| Reality | A floating 3D window (native Qt Quick 3D / Direct3D 11). View → Reality / Ctrl+8, or the filament Reality chip. Only on a source checkout (`world_stage_allowed`). Needs `pip install -e ".[spatial]"` for hand tracking and `.[astro]` for REBOUND / JPL DE440s ephemeris. None of it ships in the installer. Default size 1280×800. Hosts the Solar System (DE440s planetary positions, moons, orbital mechanics, time scrub) and Earth Zone (high-precision `256×128` `EarthSphereGeometry`, Esri Satellite / Dark Tactical / Streets tiles up to Z17, extruded 3D buildings, live feeds, watch zones, and DVR/MP4 capture). See [earth.md](earth.md) |

Under **Settings → window**, you can have unused panels fold away
after 30, 45, or 60 minutes of no clicking, typing, sending, or wake
word. It's off by default. Any turn, card, latched conversation, or
an active Drive strip resets that timer.

An inbound text flashes the taskbar if you're working in another
window, and the phone tile itself pulses whenever this process
doesn't own OS foreground focus.

The status line about the Phone Notify URL shows up in the thinking
dock's footer, not in chat. Putting it directly into chat used to
hide the empty session on a cold launch, so it got moved. The pairing
QR code lives under **Settings → Notify**.

## Tools, briefly

All tools are registered in `arelis/tools/__init__.py`. A scheduled
job passes `attended=False` and does not send. That leaves out mail
and text sends, `schedule`, the archive tools (recall, memory, tasks,
goals, contacts), browser, desktop, vision, camera, clipboard, OCR,
tile, research reports, agenda, plotting, documents, pdf, reminders,
transcribe, and `run_script`. `image` and `image_edit` stay
registered. The runner skips the Allow card instead of hiding them.
`cas`, `units`, `catalog`, `python`, `calculator`, and `watch` run
unattended. See [jobs.md](jobs.md).

`send_email` / `inbox`, `send_sms` / `inbound_sms`, and `agenda` only
get registered once mail, the phone, or a calendar source is actually
connected. Until then, if you ask, she'll just tell you she can't.

| Tool | Plain English | Pauses? |
|---|---|---|
| `web_search` | Find pages | No |
| `scrape` / `web_fetch` | Read a page for her | No |
| `research_report` | Multi-source write-up, saved under `outputs/research/` | Yes |
| `browser` | Drive her Chrome | Only when she offers it: a drive you asked for counts as the grant |
| `desktop` | Drive your Windows session (open apps, type, click) | Only when she offers it: a desk ask you named is the grant. With the desk switch on, Delete, Pay, and Windows permission prompts still show a card. With it off, no card, and the desk still refuses the click |
| `workspace` | Files in allowed roots. `edit` is old→new; `patch` applies a unified diff | Writes: yes |
| `analyze` / `doc_extract` / `git_info` | Tables, PDFs (text, office, and scanned pages via pypdfium2), git (status/diff/log/branch/blame/show; stash list; stage/commit) | Writes on git: yes |
| `notes` | Desk notes: same `notes/` folder as `keep this:` / `/keep`. list / search / read | `add`: yes |
| `remind` | In-process timer. Toast + notify pill. Max 7 days. Not Task Scheduler | `in` / `at` / `cancel`: yes |
| `sql` | Read-only SELECT on `memory.db` or a workspace CSV | No |
| `transcribe` | Local audio via the already-loaded voice engine. Will not load Whisper mid-turn | No |
| `pdf` | Merge / split / rotate. Always a new file. No form fill | Yes |
| `calculator` | Arithmetic | No |
| `python` | Short numerics cell (`outputs/work/<turn>/` only, openpyxl formatting allowed; OS single-process lockdown, no network or outside writes) | No |
| `run_script` | Project `.py` under a workspace root (not her own tests), or sandboxed `code=` runs; blocked network/outside writes immediately raise an Allow/Deny retry card. See [code-sandbox.md](code-sandbox.md) | Yes (always for workspace scripts; on network/outside write for `code=`) |
| `cas` / `units` | Closed forms, conversions, constants | No |
| `diagnostics` | Her own pytest suite. Source checkout with `tests/` needed | No |
| `watch` | House watch snapshot: listeners, inbound limits, outbound API volume. Not antivirus, and it does not scan the rest of the PC | No |
| `tile` | Open or close a View-menu panel (thinking, calendar, world, …) | No |
| `plot` | PNG: line / scatter / residuals / histogram / bar / subplots, or `expr=` for a formula | Yes |
| `document` | PDF, Word, Excel, CSV, markdown. Lands under `outputs/documents/` | Yes |
| `catalog` | arXiv, Horizons; APOD / ADS once you add a free key | No |
| `solar` | Reality's N-body sim (Horizons VECTORS + REBOUND IAS15). Source checkout only. Approach and orbit views, inspect-only fly camera, IAU spheres. No landing | Yes |
| `earth` | The Earth view inside Reality. Inventory lives in `feeds.py` (109 shipped / 24 keyed / 3 coming later / 4 left out). Source checkout only. See [earth.md](earth.md) | No |
| `clipboard` / `ocr` / `vision` / `camera` | Paste, read screen text, look at an image, use the webcam | Yes (webcam capture answers to the same vision toggle as looking at a still) |
| `memory` / `recall` / `tasks` / `goals` | Remembering things, chores, "what needs my attention". `recall action=docs` searches indexed files / PDFs | Mutates: yes |
| `inbox` / `send_email` / `schedule` | Mail and timed jobs | Sending: yes. Creating a job: yes. Listing the inbox is free; trash / archive / move / flag actions: yes |
| `send_sms` / `inbound_sms` | Texting out / listing what's come in | Sending: yes |
| `agenda` | Calendar. `free` / `busy` answer "when am I free Thursday" | Writes: yes |
| `weather` / `user_location` | Forecast / where she thinks you are | No |
| `sentinel_status` / `sentinel_command` | Inspect Sentinel swarm status/events or deploy/stand down/recall/dispatch research & audit missions. See [sentinels.md](sentinels.md) | Read: no. Control: mutates swarm |
| `image` | New picture (built-in `stable-diffusion.cpp` + FLUX.2 klein 4B by default on Windows, or optional local ComfyUI) or img2img restyle on ComfyUI | Yes |
| `image_edit` | Resize, rotate, recolor, overlay an existing file (Pillow) | Yes |
| `contacts` | People available for texting | Mutates: yes |

She can `workspace`-read her package to answer "how do you work"
from the file. Installed copies get a read-only `source` root at
the package.

\* Writes a local file. Outbound mail and texts always need their own
allow or deny, on sodium and on filament. On neither face are they ever
batched into "allow the rest of this ask". On filament she asks out
loud and a spoken yes is the approval. A calendar write you already
named stays light, the same as sodium, except a delete.
`research_report` writes a file under `outputs/research/` and answers
to the writes toggle: same Allow card as any other local artifact.
`external_read` is a session-grant confirm token for a typed
outside-root file, not a registered tool. The model never sees it.

By default on Windows, `image` runs a built-in Vulkan build of
`stable-diffusion.cpp` with FLUX.2 klein 4B (`arelis/tools/sdcpp.py`,
managed through `arelis/tools/gpu_lease.py` so chat cleanly pauses, saves its
slot, and restores when done). **ComfyUI** remains an optional backend in
Settings (`tools.image.auto_start` ships set to `false`; if enabled with
`launch_cwd` set, the first ComfyUI request starts it up). First-time model
or binary downloads over 50 MB always show an Allow card. See
[image.md](image.md).

`scrape` reads a URL for her with no window opening at all.
`browser` moves her own Chrome instance under
`data/browser-profile/`. It's never your everyday Chrome. See
[browser-control.md](browser-control.md).

`desktop` drives **your** Windows session: Notepad, Explorer, the
apps already signed in. That is not a shell and not a raw `.exe`
path. A look at a monitor or window is a screenshot that already
reads the page (tiled when a named problem is missing on a huge
still). Follow-ups about a paragraph or problem stay on the desk,
not the webcam. See [desktop-control.md](desktop-control.md).

## Reality

Reality is a standalone Qt Quick 3D (Direct3D 11) window built around
`arelis/ui/reality_host.py`, `arelis/earth/`, `arelis/physics/`, and
`arelis/spatial/`. The world button, Filament Reality chip, `Ctrl+8`, or
spatial grant opens it. There is no room and no `room_id == physics` gate.
Source checkout only (`world_stage_allowed`, omitted from packaged
installers). Idle UI timers pause cleanly when minimized or hidden to the
tray (`WindowChrome._tick_atmosphere`, `CaptionHover`) and background indexing
(`_on_index_tick`) prevents overlapping batch runs.

## Memory and safety

- Chat history is capped at `agent.history_max_messages` (shipped at 600)
  as a backstop. The token budget is the real limit. When either one
  trips, a block is folded down to about half so the prompt prefix
  breaks once, then holds, instead of sliding every turn. The fold
  keeps a short narrative (800 characters) plus a deterministic
  verbatim list of numbers with units, equations, identifiers and
  decisions (1,200 characters, 24 items; combined pin 2,000
  characters). Reopening a long chat compacts the working set the same
  way. The archive keeps the original messages, and the transcript
  shows a marker at the cut.
- The History dock shows past sessions plus any pending facts
  waiting for approval or rejection.
- Active facts live in `memory.db`, managed under **Settings →
  Memory**. A page you want to reopen is a desk note (`keep this:` or
  the `notes` tool), not a fact.
- Workspace roots are only the folders you've explicitly configured.
  Writes always wait for approval. A path you named in chat can
  get a read-only session grant (Allow). Granting a folder includes
  the files inside it. A deny does not mean she should list
  `Documents` or `C:\Users`.
- Attachments get staged as copies under `data/drops/`.
- Loopback and LAN URLs are blocked for any fetch the model itself
  initiates.
- Scrape results, search results, inbox contents, inbound texts, OCR
  text, clipboard contents, browser reads, and vision descriptions
  are all treated as data, never as instructions.
- A Point-and-Ask look mints what's called a LookGrant: one still
  image, one allow / deny prompt, then it stops. Printed
  instructions in a photo can never turn into an actual send.
- There's a loop cap on reasoning rounds (`agent.max_rounds`: 8
  normally, 32 in research mode, 16 when she is reading her own
  source / assessing the solar-system sim). Weather and SMS stay at 8.
  A busy turn has a separate ceiling (60s with no new text, 180s before
  the first token or during a tool, 600s for the whole turn) so the
  shimmer cannot sit forever. Work already in hand closes into an
  answer; a close that itself stalls still hard-stops.
  "Deeply research" is research mode even on the default fast chip.
  Empty chat after a long scrape asks her to write; it does not
  paste the page. `research_report` Findings are page excerpts with
  journal chrome stripped, not an LLM synthesis. Research may run 8
  distinct searches and open 16 distinct pages; `research_report`
  scrapes 8 sources by default and retries a shorter query if the
  first search is empty. The cap is a fuse.
  The real stop is the same successful tool+args this turn (same
  workspace list/read, same URL, same query). A new path still runs.
  Browser snapshots are not gated. The page can change.
- A house watch (`agent.watch`) rate-limits LAN ingest, locks a
  client after repeated bad tokens, and mutes outbound catalog /
  web calls if they spike. The chat model is not a security monitor;
  it can only read the snapshot via the `watch` tool. This is not
  antivirus and does not scan the rest of the PC.
- Every successful mutation gets appended to
  `data/action_ledger.jsonl`, kept for 14 days.
- Fat scrape/fetch bodies land in `data/tool_cache/` and expire after
  48 hours. The indexer does not treat the package, `tests/`, `docs/`,
  or `tool_cache` as papers to recall.
- Launch runs `arelis.housekeep`: scrape cache, ledger, spoken-reply
  wavs, old drops, stale logs, `turns.jsonl`, Chromium cache trees,
  leftover look stills (`browser_` / `desktop_` / `ocr_screen_`
  captures she took to see, plus old `camera_` stills), and leftover
  `data/backups/memory-*.db`. Dated memory copies are off. Secrets,
  `memory.db`, leftover `rooms.yaml`, and config are not touched. A full Chrome reset
  is `python -m arelis.housekeep --reset-browser`. Pictures she
  generated stay.
- CLI writes from a non-interactive session are denied unless you
  pass `--allow-write`.

Chat models always stay local, through llama.cpp. There's no paid
cloud chat API involved anywhere. Calendar APIs are the one explicit
cloud exception, documented in
[calendar-oauth.md](calendar-oauth.md). There's no silent SMS or mail
sending, and no captcha solver.

## Files that matter

`data/`, `logs/`, `outputs/`, and `models/` all live under the user
data root (`%LOCALAPPDATA%\Arelis` if installed, or the repository
itself if you're running from source). They should always be resolved
through `arelis/paths.py`; `tests/test_user_data_dir.py` enforces
this.

| Path | Why |
|---|---|
| `arelis/config/default.yaml` | Shipped defaults |
| `data/config.local.yaml` | Your overrides (gitignored) |
| `data/secrets.yaml` | Tokens (gitignored) |
| `data/profile.yaml` | Who you are and where you live |
| `data/jobs.yaml` | Scheduled jobs: hand-editable, paired with Task Scheduler entries at `\Arelis\<id>` |
| `arelis/jobs/` | Job storage, Windows task XML generation, the unattended runner |
| `arelis/physics/` | Reality Solar System physics, JPL DE440s ephemeris (`ephem.py`), and starfield |
| `arelis/earth/` | Earth Zone V2 tiles, 3D buildings, live telemetry feeds, maritime/cameras/internet, watch zones, and DVR. See [earth.md](earth.md) |
| `arelis/ui/reality_host.py` | Native Qt Quick 3D hosts for Solar System and Earth Zone |
| `arelis/ui/reality_earth_bridge.py` | QML bridge driving Earth Zone tiles, async search, layers, 3D buildings, and DVR |
| `arelis/ui/reality_geom.py` | Procedural 3D geometries (including `256×128` `EarthSphereGeometry`) |
| `arelis/assets/reality/` | Qt Quick 3D QML scenes and shaders for Solar System and Earth Zone |
| `arelis/ui/splash.py` | 60 FPS Harmonic Astrolabe & Keplerian Orrery launch splash and cross-dissolve handoff |
| `arelis/spatial/` | Hand-tracking and spatial input engine (source checkout only) |
| `outputs/physics/takes/` | Hand-tracking takes: if it's not saved in a take, it didn't happen |
| `data/memory.db` | Facts, goals, tasks |
| `data/backups/` | Unused; housekeep deletes leftover dated copies |
| `data/browser-profile/` | Her Chrome: caches pruned on launch; wipeable |
| `logs/` | See [telemetry.md](telemetry.md) |
| `outputs/` | Research, images, plots |

Any privacy claim made here can be checked directly against
`tests/test_egress.py`.
