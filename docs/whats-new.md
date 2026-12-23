# What's new

This checkout is **0.3.5**. The latest published release is **0.3.5**: [download it here](https://github.com/sAnct1x/Arelis/releases/latest). The 0.2.4 to 0.2.9 installers were broken (they closed at startup), so use 0.3.0 or newer.

Notes: [v0.3.5](releases/v0.3.5.md). Older:
[v0.3.4](releases/v0.3.4.md).
[v0.3.3](releases/v0.3.3.md).
[v0.3.2.1](releases/v0.3.2.1.md).
[v0.3.2](releases/v0.3.2.md).
[v0.3.1](releases/v0.3.1.md).
[v0.3.0](releases/v0.3.0.md).
[v0.2.9](releases/v0.2.9.md).
[v0.2.8](releases/v0.2.8.md).
[v0.2.7](releases/v0.2.7.md). [v0.2.6](releases/v0.2.6.md).
[v0.2.5](releases/v0.2.5.md). [v0.2.4](releases/v0.2.4.md).
[v0.2.3](releases/v0.2.3.md). [v0.2.2](releases/v0.2.2.md).
[v0.2.1](releases/v0.2.1.md).

## 0.3.5

Qwen4-35B-A3B becomes the default local chat model, built-in FLUX.2 klein 4B
image generation replaces the need for a separate ComfyUI install, Arelis's
Qt Quick 3D figure gains a single-piece sheer silk gown and full Mixamo motion
suite, the Reality stage is retired, and 0.3.5 ships hardened sandboxing,
Overseer 3D upgrades, Android companion v11, and full QA fixes. Full notes:
[v0.3.5](releases/v0.3.5.md).

- Models, Reality retirement & QA fixes: upgraded the default local model to `unsloth/Qwen4-35B-A3B-GGUF` (`UD-IQ4_XS`, 2 shards ~32.0 GB with `mmproj-BF16.gguf` multimodal vision; `UD-IQ3_XXS` ~28.7 GB smaller fallback); retired the 3D Reality/Earth/Solar stage and its `solar`/`earth` tools and `Ctrl+8` shortcut to focus on core assistant, Sentinels, and avatar/Filament quality; bumped the Android companion to `versionCode 11` (`0.3.5`); and fixed 15 QA/live-benchmark issues across SMS intent guards, compound scientific `temperature` detection, `run_task`/JSON analyze routing, `diagnostics`/`watch` routing, multi-step mutation progress tracking, ODE `y'(x)` parsing, `analyze` column aliases, and multi-CSV SQL JOIN loading.
- Launch splash & handoff: replaced the basic loading rings with a 60 FPS mathematical **Harmonic Astrolabe & Keplerian Orrery** (live Newton–Raphson Kepler solver $E - e \sin E = M$, golden-angle phyllotaxis, Schwarzschild-warped geodesic grid, and Einstein ring) using Arelis's unified display/mono font stack, non-blocking shell-build pumping, reduced-motion Ready state handling, and a synchronized orbital-bloom cross-dissolve into the main window.
- Avatar, Filament & Window UX: refined Arelis's Qt Quick 3D idle posture with a grounded lower-body stance (planted feet, no sliding or whole-body spin), naturally hanging arms, living finger curl/breathing, skeleton-locked veil shaders, embodiment bridge in the stable prefix, precomputed QQ3D pipeline cache (eliminating main-thread stalls), frameless top-border resize with a bottom-right size grip, and calmer Filament tree, dust layers, and idle tray/minimize timer guards. See [avatar.md](avatar.md).
- Chat, LLM & performance: worked steps painted in chat stay cleanly formatted without duplicate wrap-ups, KV cache prefixes stay warm across multi-round turns and same-model rewarm, optional `agent.reasoning_effort` supports scalar or per-role configuration (omitted by default and on `think=False` spoken turns), and background indexing skips overlapping batches. See [models.md](models.md).
- Sentinels: added Interceptor AST checks (`ast:parse`, `ast:audit_syntax`, `ast:detect_banned_calls`), per-unit Recall/Retask routes, mission modes (`multi`, `arxiv`, `horizons`, `wikipedia`, `security_audit`), HTTP/1.1 keep-alive for `/api/snapshot` polling, and clarified `sentinel_status` warrant reporting so completed audit receipts are never misread as pending tasks.
- Code sandbox & OS lockdown: Linux (`seccomp-BPF`) and macOS (`sandbox_init`) enforce kernel-level single-process lockdown alongside Windows job objects, and blocked `run_script` network or outside-write attempts immediately raise an Allow/Deny retry card and re-run on approval. See [code-sandbox.md](code-sandbox.md).
- Browser & Windows desktop: added natural intent routing, multi-monitor negative-coordinate click/window geometry preservation, UIA value reads, Win11 Notepad per-character UTF-16 pacing and blank-tab opening (`Ctrl+N`), and stronger dialog guards. See [desktop-control.md](desktop-control.md) and [browser-control.md](browser-control.md).
- Memory & Settings: active facts automatically deduplicate via `MemoryStore.consolidate_duplicate_facts`, Settings fact lists support full keyboard and screen-reader navigation, and two-part questions retrieve facts for each distinct part. See [memory.md](memory.md) and [accessibility.md](accessibility.md).
- Voice timing: lowered default `wake_silence` from 900 ms to 500 ms alongside headset-only barge-in default, optional Parakeet TDT v3 STT, 1400 ms Smart Turn ceiling, and optional voice lane. See [voice-wake.md](voice-wake.md).
- Pictures: new pictures now use a built-in engine (stable-diffusion.cpp and FLUX.2 klein 4B) on Windows, so you do not need a separate ComfyUI install. Chat pauses while a picture is made (about two minutes on a 12 GB AMD card) and shows that in the chat. When the picture is done, chat is started again right away (loading still takes about a minute). A waiting message is answered after that. The first use downloads about 5 GB, with an Allow card even if pictures are set not to ask first, and unfinished files are removed if it fails or you stop it. In a narrow chat window the message box wraps so it does not cover the clear or attach buttons. ComfyUI stays as an optional choice in Settings. Editing a picture with a prompt is not ready yet on the built-in engine; exact crop and resize stay on image_edit. There is no added content filter. See [image.md](image.md).
- Chat history: conversations are saved as she writes, so a crash or Stop mid-reply keeps the words already on screen. History search looks through message text in every saved chat, not only recent titles. Open History (Ctrl+Shift+F) to find an earlier conversation and click it to reopen the whole thread. Starting the app still opens a new chat; yesterday's thread stays in History. When a long chat is summarized so later replies still fit, exact numbers, equations and decisions are kept word for word, and a line in the transcript marks where that happened. The original messages stay in History. See [chat-history.md](chat-history.md).
- Sentinels: "Stand down those 3 Harvesters" now retires exactly 3 and leaves the rest, and the reply says how many were retired. Asking to stand down a whole caste still retires every unit of it. See [sentinels.md](sentinels.md).

- Sentinels: chat is hidden and disabled while the Overseer is open, including the composer and per-token painting, and comes back for the current theme when the Overseer closes, including a reply that arrived while it was open. Screen readers see it as hidden or disabled. See [sentinels.md](sentinels.md).

- Voice: talking over her with "Stop. What's two plus two?" is now heard as one question, including "Stop.". The ear uses a small beam and a "plus" hint so "plus" is less likely to come back as "Please"; if it still does, that wording is repaired. Spoken replies skip the thinking pause, so the first sentence can start as soon as it is ready, including after a tool such as weather. See [voice-wake.md](voice-wake.md).

- Sentinels: in the Overseer, idle units now circle the core on tilted bands, one per caste, that split into more lanes and widen as the swarm grows (up to 128 units). Tripwires ride the outer edge ring. See [sentinels.md](sentinels.md).
- Sentinels: in the Overseer, each harvest result's real title and web address now fly from its source along an arc and down into the core as glowing text. Results with no title show no text. See [sentinels.md](sentinels.md).
- Sentinels: in the Overseer, a unit fetching data reaches toward its target with one pair of front tentacles for each open request (up to three), and its other tentacles curl, loosely when idle and tighter when busy. See [sentinels.md](sentinels.md).
- Sentinels: the Overseer opens faster after the first time. Closing it saves its compiled shaders, so the next start does not compile them again. See [sentinels.md](sentinels.md).
- Sentinels: screen readers and UI Automation can now pick an Overseer mission Mode (multi, arxiv, horizons, wikipedia, security_audit) directly from the Mode box. See [sentinels.md](sentinels.md).
- Sentinels: patrolling Wardens no longer leave small red dots on their way back to the hive. Those packets now take the Warden colour; rose stays for real threats.
- Sentinels: the close x at the top right of the Overseer shows again. It had been hidden under the 3D scene since the scene moved to its own window. See [sentinels.md](sentinels.md).
- Sentinels: the Overseer inspector docks on the right outside the scene (360 px, sized to its content) only while a unit is selected. LIVE shows reported fields; missing ones are listed once as "Not reported by the hive yet". Retask and Recall drop "(unavailable)" and keep a tooltip; Retire asks to confirm in place. See [sentinels.md](sentinels.md).
- Sentinels: Overseer tentacles sway slowly while a unit patrols and curl faster when it is working or engaged, driven by the unit's real state on the GPU. See [sentinels.md](sentinels.md).
- Sentinels: in the Overseer, the first three scroll-wheel notches now tilt and close in evenly from the default view instead of snapping steeply on the first notch, and scrolling back out returns to the default view. See [sentinels.md](sentinels.md).
- Sentinels: the Overseer now opens on a wide, low view of the whole hive, sized to the window, with all four edge sources and their names on screen (Wikipedia no longer hides behind the console). Fit swarm returns to that view. See [sentinels.md](sentinels.md).
- Sentinels: Overseer edge sources now show their names (arXiv, Wikipedia, Horizons, Web) with "fetching" or "idle" under them, and a refused Dispatch says why (for example, an empty query). See [sentinels.md](sentinels.md).
- Sentinels: Overseer edge sources (arXiv, Wikipedia, Horizons, Web) light up with a beam only while a real harvest fetch hits that source. See [sentinels.md](sentinels.md).
- Spreadsheets: Excel files Arelis writes now hold real numbers, dates and percents, live formulas, a styled header row, and charts inside the sheet. She can also edit a copy of your own workbook without losing its other sheets, styles or charts, and refuses if saving would drop something like a pivot table. See [spreadsheets.md](spreadsheets.md).
- Sentinels: the Overseer event log collapses repeats (×N with a first to last time), merges a pack's start and finish into one plain line ("Tripwire pack of 3 ran verify, all ok"), keeps failures on their own line, drops debug text like "ok=True, title=", and never cuts off its bottom line. Turn Repeats ×N off to see every line. See [sentinels.md](sentinels.md).
- Sentinels: the Overseer's pill row is now a status strip: Threats (0 reads All clear), Defenders, Units by caste (every caste shown, even at 0), Warrants (hover for what it counts) and Last event (click to jump to it in the console). On narrower windows the last three become compact chips with the detail in a tooltip. See [sentinels.md](sentinels.md).
- Code: Arelis can write and run Python herself in a sandbox, with no Allow card: its own folder, no network, no other programs, and time and memory caps. Charts it saves show in chat. If the code wants to change one of your files, she asks first and only the paths you allow change. See [code-sandbox.md](code-sandbox.md).
- Files: Arelis reads Word, Excel, CSV, markdown, LaTeX, FITS, HDF5 and NetCDF files as well as PDFs, and can convert between them (Word or markdown or PDF, CSV or Excel, LaTeX to PDF when a TeX engine is installed, science data to CSV or Excel with a quick-look plot, and image formats). See [read-and-convert-files.md](read-and-convert-files.md).
- Sentinels: rose in the Overseer now means a real threat only. A Warden's routine patrol shows in the Warden colour, and returned research sources show in the Harvester colour. Hover Warrants to see what it counts. Labels read Mode, Caste, Task and Ring, and search hints are easier to read. See [sentinel-overseer-colours.md](sentinel-overseer-colours.md).
- Sentinels: View, then Sentinels (or the mote below the orbit) opens an inset, frameless Overseer that follows the theme, fades Arelis and the orbit tree while it is open, and restores them on close, quit, or an error. If Sentinel is offline it says so and offers Start. Demo theater is off. Visual and load acceptance on a real machine is still pending. See [sentinels.md](sentinels.md).
- Sentinels: Arelis can now read the swarm when you ask: status and emergency stop, units by caste or state, the event log with the Overseer's filters, and the castes. Read only. See [sentinels.md](sentinels.md).
- Sentinels: the Overseer draws on its own render thread, so the main window no longer stutters while it is open or freezes when it opens. See [sentinel-overseer-window.md](sentinel-overseer-window.md).
- Sentinels: while they run, the hive may retask an idle warden or tripwire when it sees a repeat host signal (an exposed bind, a new port, a busy peer, a file-baseline change, or a canary). That is a fixed timer rule, not Arelis choosing, and not a firewall. Listed peers in the window are records only. See [sentinels.md](sentinels.md).
- Sentinels: Arelis can deploy, stand down, retask or start a research mission, and trigger the emergency stop. Retask only covers what a caste can actually do: fetch a page, search arXiv, Horizons or Wikipedia, scan sockets, check a URL, intercept, watch a folder, verify, clean text or HTML, inspect an archive, or have a stalker list and inspect local processes, run a heuristic rogue check, or read host RAM use. A research mission is accepted and starts at once; she will not say it finished, and its result or failure shows in the event log. Only you can undo the emergency stop. See [sentinels.md](sentinels.md).

## 0.3.4

Filament becomes the main room, with Arelis standing beside her orbit tree,
a cleaner startup, and the webcam off until you ask for it. Full notes:
[v0.3.4](releases/v0.3.4.md).

- Launch: a small splash shows her energy breathing right away, with a line that says what is loading (Loading model, Starting voice, Building her). It closes when the main window appears.
- Launch splash: the rings sit centred in a slightly taller plate, clear of its top edge and of the status line.
- Arelis uses her new Quick 3D figure by default. Set `ARELIS_AVATAR_ENGINE=web` for the old figure.
- Filament uses the Quick surface (her tree orbit) by default. Set `ARELIS_SURFACE=widget` for the old orbit.
- Filament: the orbit tree's fibers move at the full frame rate, and the window draws each frame once instead of twice, so the main window stutters less.
- Launch: the window no longer freezes while her figure loads, so the tray menu opens and Quit works right away.
- Filament tiles: dragging a tile by its title keeps the size you gave it. An edge resize stops at the tile's smallest and largest size instead of snapping back on the next drag.
- Privacy: Filament no longer turns the webcam on by itself. Hands (which uses the camera) starts off every launch, even if it was on last time, and turning Hands off closes the camera.
- Privacy: the camera tile starts closed every launch, even if it was open last time, and switching from Filament to Sodium with Hands on closes the camera unless its tile is open or Track is on.
- Privacy: opening the camera window no longer turns the webcam on. It opens with the camera off and a Start camera button; the webcam starts only when you click it (the button then reads Stop camera) and stops when you close the window.
- Privacy: coming back from idle reopens the camera window with the webcam off too.
- Filament: Notify grows from its spot on the tree on every open; it no longer flashes at full size first on a second open.
- Filament: clicking a chat in the History tile opens that conversation in the chat tile. Before, it loaded into the closed chat tile, so the click looked like it did nothing. Clicking the chat you are already in just opens the chat tile.
- Startup: the loading splash now stays up until the app is whole: the model is loaded, Arelis is drawn, the Filament tree has grown and a full frame is painted. Then the window appears in one step, never half drawn. The splash line says what it is waiting on, and Arelis now notes how long each part of startup took, so slow starts can be tracked down. If something takes more than 5 minutes, the app opens anyway.
- Tree base: the right-hand roots are as visible as the left, and the band of strands that ran right from the trunk's foot and ended abruptly now fades out smoothly.
- Filament: Arelis stands about 15% smaller, feet on the same floor line, so she has headroom and reads as standing beside the tree. Her hub, the strands and tiles that grow from it, and the floor light at her feet follow her new size. Night and Sodium are unchanged.

## 0.3.3

New chat model and some cleanup. Full notes: [v0.3.3](releases/v0.3.3.md).
The chat model is Qwen3.6 35B-A3B on llama.cpp, downloaded on first
run. Attached pictures reach the model. Rooms and the Workspace dock
are gone; Reality stays as its own view. Sentinel lives in the repo
and starts with Arelis from a source checkout (not in the installer
yet). Plus a batch of fixes and security updates.

Filament tiles and the chat have no size limit, can sit anywhere
(even outside the main window), and reopen at the size and spot you
left them. A tile grows out of its own node on the tree. The tree
keeps drawing and moving under the open chat. "Hey Arelis" and the conversation
button sit at the top right. The tree's base reaches out in all
directions, its light starts beside her rather than between her feet,
and its short strands fade away instead of stopping short.

## 0.3.2.1

Two picture fixes. Full notes: [v0.3.2.1](releases/v0.3.2.1.md).
A background cutout and a diagram write under the data folder with a
short path, no username. Chat says the image is ready.

## 0.3.2

Mostly fixes, plus a couple of new picture tools. Full notes:
[v0.3.2](releases/v0.3.2.md).
Weather answers work properly now. A plot chart is drawn with the
reply. A diagram is saved to a file. The picture does not show in
chat, and Workspace does not open it yet. A background cutout is
saved to a file. The picture does not show in chat. Workspace can
fail to open that picture. Longer jobs are not cut off halfway.
When a script asks for your OK, you see the whole script first.
Typed text and contacts stay out of the logs.

## 0.3.1

Fixes only. Full notes: [v0.3.1](releases/v0.3.1.md).
Upgrade safety copies now sit next to the data folder so a wipe
uninstall keeps them, and a failed copy stops the update. Choosing to
remove your data when uninstalling now really removes it, and your
backups are kept. A data folder you chose yourself is left alone.
Status lines say, in plain words, what is ready, off, or not set up
yet. Apps and Features shows plain Arelis. Short captcha-mention
pages, math and unit replies, calendar and booking wording, Done-only
page-read replies, the workspace place line, and a few path and Pay
card guards are fixed.

## 0.3.0

A large release, and this list is not complete. Full notes:
[v0.3.0](releases/v0.3.0.md).
New for you: Simplified Chinese (Settings, Language), a `run_task`
tool, confirm cards that preview writes and program runs, a switch for
the daily update check, mail, texts and deletes that show the card
whatever the confirm settings say (the Filament testing look is exempt
for mail and texts), a safety
copy of your records before an in-app upgrade (not made when upgrading
from 0.2.9 itself), plain first-run error messages, and a captcha or
login wall that hands the page to you, with a Windows notification that
should appear after two minutes (not yet seen on a real PC). Her Chrome
still keeps your sign-ins between runs (a setting starts her window empty
every run); that leaves a persistent, possibly signed-in profile on
disk. Earth lost its optional camera-search layer. A new install no
longer shows a phone notification warning at startup. Phone
notifications start after you create a pairing code in Settings, Notify.

## This checkout

The house now serves the companion APK. Settings → Notify grows a
camera QR when `companion/arelis.apk` is present (`python
scripts/build_companion.py`). A paired phone offers a newer
versionCode and installs it with one tap. Gemma tries this PC first.
Signing stays in env secrets - nothing that can sign as you is in git.

Notes for the tree you have now. Reality's room still ships. Earth and
the true-scale globe stay on a source checkout. The 3D plate does not
go in the installer.

**0.2.9.** Weather for *here* omits `place`. Forget drops listed
episodes, not only facts. A local file read stays the file.
**Hey Arelis** latches Talk. Full notes:
[v0.2.9](releases/v0.2.9.md).

**Daily driver.** Scanned PDFs without embedded JPEGs
render through pypdfium2; a missing rasterizer is a named fail, not
silence. Settings → window picks Chat / Research / Vision tags.
`research_report` and the webcam both pause on Allow. `/tools` lists every tool by name and one
line - same list from the idle TOOLS chip. A first-run profile
actually paints that chip now (plus the TRY asks); an empty
`_idle_ghosts` used to skip the paint and leave the column blank.
`remind me in 20 minutes` is
an in-process timer (tray + notify), not a Windows scheduled job.
`notes` lists and searches the same pages `keep this:` already writes.
`recall action=docs` is "search my PDFs". `transcribe` points the warm
voice engine at a file and will not load Whisper mid-turn. `workspace
patch` applies a unified diff. `sql` is read-only SELECT on memory.db
or a CSV. `agenda free` answers when Thursday is open. `pdf` merges,
splits, and rotates. A turn that hangs unlocks after 90s. The
shimmer says what she is doing, without a countdown. Export conversation sits next to copy ·
again. History search hits message bodies. Workspace Ctrl+Z reaches
the editor. Voice Listen/Speak asks you to restart instead of a
footer nobody sees. Failures land in chat, not only in a closed
Thinking dock. Type `/tools` if you forget any of that.

**Allow.** Named local work is the grant - pictures, files, seeing, her
window. Mail, texts, deletes, Pay, and programs still show the card.
Settings splits that mode from the class boxes: uncheck a class to never
ask, except mail, texts and deletes, which always show the card (the
Filament testing look is exempt for mail and texts). Don't ask again
turns a class off with the same exception. Ask me everything puts every
card back.

**Images.** Generation is Comfy: aspect (square / 16:9 / portrait),
style (photoreal, watercolor, anime, oil, sketch, cinematic), `n=4`
for four versions, and img2img when she is handed a file - "make this
look like a watercolor" passes `path=` on `image`, it does not invent
a new scene. Cut-out, outpaint, and "change the left of the picture"
stay on `image` (`remove_background`, `outpaint=all`, `mask_region=`).
Pixel-exact work stays on `image_edit`: resize, `crop=left/right/center`,
`scale=2` upscale, rotate, flip, grayscale, blur, vibrance, and "add
text in the middle that says Arelis" (that last one is still an
overlay in the desk face, not an SMS to "right in the middle").
The Workspace picture well names the file and prompt, the rail is
square thumbs with the open one ringed, and left / right walk it. A pasted photo plus
"who is this?" may name a public figure; the live camera still will
not name who is in the room.

**Workspace.** The desk does not pop open empty on every research
start. A PDF or research report she just wrote lands on the desk and
opens the tile then. Opening a file no longer leaves a vacant brown
column beside the page. Listing a folder they named outside the
current project opens that folder in Folders - it does not stay on
the Arelis tree. A named file she reads stays the body - HTML / JS /
CSS is not a scrape card of title tags. `grep` / `find` locate
something when she does not already have the path.

**Notifications.** The inbox is an unread pile - no read/unread dots.
Click a row (or the live pill) and the thing opens: a text becomes
the chat tile, a finished job opens the file, a calendar lead opens
the day, a task opens the tasks tab, mail opens a reader you can
reply from. Snooze is 5 / 15 / 60 minutes or tomorrow. Clear still
empties the rest. A phone re-index no longer dumps last week's texts
as new.

**Texts.** Chat tiles keep the thread across a restart. Bubbles show
a time. Send writes the buffer once; a failure marks that bubble with
retry. Minimize goes to the taskbar. Contacts have a Text action.
A quiet week no longer kills the companion: inbound rediscovers the
PC instead of posting a stale IP, the radio service keeps WifiWatcher
alive without opening the app, and queued texts last 30 days. Sideload
this APK - the one already on the phone still has the old path. Doze
can still mute Google Messages; Battery Unrestricted.

**Mail.** Settings → notify takes the Gmail address and app password
and can mint the phone token. No secrets.yaml edit. Jobs that email
you say so when mail is missing.

**Calendar.** She can create events locally without Google. A dead
refresh token writes the event locally, then the calendar tile opens
Google in the browser so you can sign in again - no terminal command.
Pending events push after that and show **queued** or **failed** on
the chip. The same title and time is one Google event - a retry or
a rewritten list/today call does not insert a second copy. A month cell with more than three events shows **+N more**.
The event sheet uses a date popup and a notes textarea. A standing
auth miss is a **sign in** chip, not a modal.

**Turns.** Each ask gets a one-line goal after the regex layer. A
temperature spec is not weather; a complete SMS draft that still says
"I love her" is not sent; a Bloomberg captcha is not the research
report. The last tool receipt has to serve that goal or the turn
unlocks and tries again. A derivation stays in chat on the fast chip
(not a 32-round research loop, not an automatic md→pdf). Year ranges
like 1960-2026 are not subtraction. Compact job/episode stamps
(`20260810-011327`) and "2-3 hours" in a story are not homework.
Tomorrow's weather with no city named uses the profile - omit
`place`, do not geocode the profile city (first gazetteer hit) or "to morrow".
Forget drops listed episodes, not only facts. The same research query does not
run twice because `max_sources` changed. `email it to me` is you, not
a contact named "it". A successful send no longer dies on a leftover
calculator gate. A hard CAS integral runs in a child process that
can be killed. It must not freeze the glass or ignore Stop. "Hard math tonight" is
not a calculator turn and not a warmup quadratic. A definite integral
    tries a high-precision numeric + identify before SymPy hunts a dilog
    antiderivative; timeout is not "no closed form exists." A second
    identical cas/python call this turn drops the schemas so she writes
    instead of spinning three empty retries. gradient and directional
    take a comma list (`wrt`, `at`, `dir`); the direction is normalized.
    factor / expand are first-class actions (`x^3-8` is `(x-2)(x^2+2x+4)`),
    not a calculator refuse.

**Watch.** The house now watches the doors it opened: LAN ingest is
rate-limited and locks a client after repeated bad tokens; outbound
catalog / web calls have a burst budget (Earth live skips a refresh
when muted). **house ▾ → Watch.** Ask "are we safe?" and she reads
that snapshot - she is not antivirus and does not scan the rest of
the PC.

**Phone door.** The glass attaches to a detached `--core` only when
that core holds the lock - another window already listening on
`:8765` is not a core. If the core never answers, this window opens
the door itself. A second shortcut click still raises the glass
that is already running.

**Look stills.** A screenshot she took to see a page, the desk, or
the screen is deleted after vision or OCR. Leftovers go on launch.
Pictures she generated stay. Say save/keep if you want the capture.

**Look at a monitor.** Ask her to look at a book, a problem, or
something on the left / right / second / vertical display. She
grabs that monitor or window, reads the text (tiled on a huge
page), and answers. She does not have to highlight it in the
other app. "What's on the screen" is the desk; "this page" /
"this tab" is her Chrome. A follow-up about the next paragraph
or problem stays on that look.

**Desk.** `desktop` opens and drives apps on your Windows session:
Notepad, Calculator, Explorer, the same Stop / Pause / Go strip as
her Chrome. A typed or spoken ask is the grant; delete / Pay / UAC
still pause. A screenshot of a monitor is a grab (`screenshot`), not
named-control `snapshot`. She does not get a shell, a raw `.exe` path,
or System32 as a folder to rummage. Web stays `browser`. See
[desktop-control.md](desktop-control.md).

**Browser.** Her Chrome (`data/browser-profile/`) is the window you
watch - a normal window on one desk (~60% of that monitor), not the
1 / 2 / 3 span. It opens in front of Arelis, then you move and resize
it; she still drives it over CDP without the window focused. "Open
twitter in your browser" is a tab, not a room.
Tell her the errand - she plans the clicks. Snapshot ranks
visible controls (including one shadow root and same-origin iframes).
Search waits for result links, then returns a short list; `click(nth=1)`
opens the first. Type into a field by its label (`into="search"`).
`find`, new/close tab, back / forward / reload. The Drive strip says
what she is about to click. **Stop**, **pause**, and **go** work from
the strip or out loud, on sodium and filament. Sign-in on X / Twitter
(onboarding / `mode=login`) is your turn - she does not keep clicking
Continue with phone. If you grab the mouse in her window she freezes
instead of fighting you; a click timeout no longer drops the tab. If
something else is already on port 9222, she will not attach to it,
but an empty process scan does not abandon a window she already
attached. Mid-turn CDP death relaunches her Chrome once. Housekeep
still prunes Cache / GPU only; Cookies and Login Data stay.

**Turns.** The full tool schema array rides every turn so the model server can
reuse the prefix. Descriptions are one line and param essays are
stripped; the policy is a telegraph, not the skill-card essays. A
greeting that skipped schemas (the 0.2.3 clock-ask shortcut) blew that
cache and made the next real question pay ~40s of prefill. Tiny asks
(clock, hello, thanks, "who are you") still stream;
tool-bearing turns still hold the answer until the tools finish. "Who
is this" is not identity. Chat and weather stay at 8 model/tool
rounds. A source inspect or solar-sim assess gets 16, and she is told
to fanout-read `arelis/physics/engine.py` / `constants.py` /
`horizons.py` / `scene.py`
instead of listing the repo root. Research gets 32 rounds, 8
distinct searches, and 16 distinct pages; `research_report` reads 8
sources by default. Empty after a long scrape asks her to write
instead of pasting the page; a short fact still ships from the tool.
A kitchen-sink `research_report` query retries shorter, without a
year filter. "Deeply research" is a 32-round ask even on the default
fast chip. A folder she is Allowed to read includes the files inside
it; a root deny does not send her walking up to Documents. Same query, same URL, same folder list, or same
file read is blocked - that is a loop, not more work. A new path
still runs. A larger context window does not raise the everyday cap.
Extra rounds are for crawls that actually spend them.

**First message.** Launch pins the model, then seeds that prefix. The
window says **loading the model…**, not **thinking…**, until the seed
is done.

**Voice.** Conversation and dictate are Sherpa-ONNX (Kroko Zipformer)
with a small beam, not greedy first-token lock. Speech out is Kokoro-82M
`af_heart` on CPU (Piper fallback). End of
turn is Silero plus Smart Turn v3 when the ONNX is present. Headset
barge-in is the next question. A spoken **what did you say** / **I
didn't hear that** replays the last answer - no model turn, no
"what did I say that you wanted me to repeat?". Messy transcripts
drop ah/um and borrow names she just said (tighten → Titan). "What
did I say" without a topic is not a recall search. She does not
cut a new clip on every period - a short opener waits for the next
sentence so playback does not stall. Idle **Hey Arelis** accepts the
spellings Whisper actually writes here (Arilis, Rellis, Hair Relus)
and a short clip is no longer dropped silent. A bare doorbell
latches Talk and stays on **listening** until you say the question.
Close-to-tray no longer kills the ear. Wake starts on Sherpa
instead of waiting out a HuggingFace Whisper check. [voice-wake.md](voice-wake.md). Those
weights are not in the setup `.exe`. First open fetches them with the
model; the idle line says **getting the ear…** until wake can hear, and
only then **say "hey arelis"**.

**Hands.** Source checkout only (`.[spatial]`). On filament a **hands**
chip sits in the slim title bar after **arelis** (click **arelis** for
the same menu as a right-click) and before 1 / 2 / 3. The chip starts
the C920 session - the camera tile is inspect only and can stay closed.
Sodium is still camera → Track. Pinch tap is
a click (frozen at pinch-down); pinch plus travel grabs a tile rim or a
Reality disc, and that grab turns with the wrist and dollies with a
real reach. Two pinches scale. Open palm
scrolls the list under that hand; a fast release flicks a held tile
across the 1 / 2 / 3 span. Thumb-index apertures paint on the HWND
under each hand. `logs/hands.log` + `logs/hands.jsonl`. Rest, minimize,
and leave-filament tear the camera down; the chip brings it back.

**Glass.** One lowercase voice. Thinking is the essay - no `think` /
`model` / `tool` prefixes - with housekeeping as a footer. Looking
at a page streams that essay the same way a text turn does.
A finished research notice keeps the markdown path: double-click opens
it, right-click is Open / Open with… / Show in folder.
Workspace is the desk - notes you kept and files she wrote, not an empty
folder tree. Folders is still there underneath. Launch tidies scrape
dumps, the action ledger, spoken-reply wavs, old drops, stale logs,
and her Chrome caches. Dated memory copies are off. Settings
tabs are `audio` / `window` / `allow` / `notify` / `roots` /
`memory`. Idle readout is `the model server` / `listening`, not caps. After
the last finished answer: `copy` · `again`. Tables in an answer
are columns, not orange cages. An empty history title is **new
chat**; the lamp follows the click; dates say today / yesterday.
Hue stays sodium (`#ff7a22`). **sodium** is the default face.
View → themes picks the room; `filament (testing)` is a
checkout experiment that wants a row of desks - three
monitors is the intended layout. Slim title bar (arelis · hands · 1 2 3) and say
“hey arelis” stay on the primary desk (the middle one)
even when 2 / 3 are lit. 1 / 2 / 3 are how many desks,
not Windows monitor numbers. Default is one desk on the
primary; 2 adds the desk to its right, 3 is the whole
row. The window follows the OS display scale (1080p / 2K
/ 4K / mixed DPI) the same way Chrome does; Settings →
window → Interface scale is an extra zoom if type still
looks small. First open fits the current work area. The field is not a
composer - type on the chat plate. Voice status replaces
the wake once she is actually listening or talking.
Each plate has its own particle on the current - same
speed as the title, click the bead or the word. Some dust
runs hotter; every strand carries some. The coil is only at first rest
or after unused idle. While a turn is running, `thinking`
breathes on the current - a clock, not a blink - next to
the warmer think weather. Talk does not need a chat tile. Right-click
an open plate for translucency. The field remasks only on span /
resize, not every tick; dust glows are stamped from RAM, not
rebuilt; the camera plate asks for 720p and converts off the
HWND thread. Sodium stays the default. Icons
stay unlabeled.

**Jobs.** Timed prompts email a digest. Calendar tile → **jobs**. Needs
mail. Already in the installer; the page is new. [jobs.md](jobs.md).

**Reality.** The permanent room (slash id `physics`). Source checkout
only for the plate: Ctrl+8 / View → Reality, true-scale solar
(`.[astro]`) and hands (`.[spatial]`). Not in the installer. A
Kepler bootstrap is labeled placeholder until Horizons VECTORS land;
orbit beads chase only the inspected body, not the whole 40 AU field.
Reality
cannot be forgotten. Travel to is a solar-lab warp to any body.
Enter appears after you arrive at Earth - the zone door in the
same window. Closer bands reveal more. Earth is a zone, not a
second room.

Earth wheel zoom no longer fights hundreds of street-name labels;
chips stay readable on imagery; planes point along track; a click
does not freeze the globe. Cameras / traffic / sites fetch on their
own thread so CelesTrak cannot stall Columbus, and OSM webcams query
the look box instead of the whole continent. A public
`contact:webcam` or `website:webcam` opens on click. The URL stays
off the pin. An IP camera still does not. Earthquakes and fires paint as heat
from space, not as icons, and only once that chip is on. A bigger
quake or a hotter pixel is a bigger glow. Named storms and monitored
volcanoes stay marks. An empty Cameras chip is a hole, not every phone on
Wi-Fi. Walking the look box refetches those city catalogs, not only
planes and ships - last city's pins do not occupy the next.

Now: `arelis/earth/feeds.py` is **109 shipped / 25 keyed / 3 later / 4 out**.
Live is distance-gated (`arelis/earth/lod.py`): from space only
satellites are fetched; closer in, local planes (TLE refresh stays);
closer still, boats and planes; at city scale every toggled
layer, still boxed to the look area so she does not hammer every 511
from orbit. The globe keeps the satellite sample through approach, and caps
the swarm in near/city (ISS and a tracked mark stay). Satellites
and ISS start on. The first descent into approach, near, or city
turns on flights, vessels, or cameras. An explicit off stays off.
A rate limit, a missing AISStream key, and a feed that does not
answer stay named misses. They do not stamp as a quiet sky.
Weather, traffic, military, and drones stay a click. The bar
only lists what the current band can show. Distance is a sentence
(from space / in the city), not a toggle. Enter turns Live on so
air and sea refresh on TTL while tracks coast. Slash finds a city
or a street address; Enter flies there. Orbital marks are the full
catalog, not a nadir patch. Say take me to Tokyo, or Japan,
Illinois, Africa, the UK, home. Typed or spoken.
A Find miss is loud, not a hop to 0, 0, and it does not sit on
the ISS ride card. Leave Earth cancels a spoken Enter that was
still queued. Travel to another body leaves the zone first.
Until Cesium is ready the NASA disc stays; the plate is not a
black HUD. Live off stays Live off
while a coast snapshot is in flight.
Click a country or city
to fall toward it. Click the ISS to ride along; Esc or empty sky hops off.
City and near keep no sat swarm - only a hot station.
Radio and cameras list in a right-side HUD tile; camera peek / View / More
stay on that glass, not a second window.
Enter Earth keeps the NASA disc until GIBS tiles land, then
frames the sunlit limb (not a night starfield at 20°N 0°E). City
scale uses OSM under photoreal so 8 km is not a pale smear.
Enter Earth jumps the clock to now. The camera is an observer
(`arelis.physics.observe`): physics stays true; the plate commits
when accumulated motion crosses half a pixel - every body, orbit
and IAU spin. Travel standoff does not show Earth spin. Earth zone is Cesium;
solar lab is native GL; never both live. Enter Earth destroys the
offscreen context, then mounts Cesium in a child process when the
solar lab used GPU - not `QWebEngineView` in the same process as the
share group, and not `--disable-gpu`. Leave Earth kills the child
(or the in-process view), then recreates solar GL. Native NASA disc
is fallback only. The Cesium plate is opaque (no leftover solar
frame through the night side); sodium HUD stays in Qt. NASA GIBS (Web Mercator
Level 8, fog off) is the ground if no
Google key is pasted; Photorealistic 3D cities light up at 8 km and
below when `earth.google_maps_key` is set. City scale without that key
drapes OSM under GIBS so the sit is streets, not a z8 smear. Natural Earth country lines paint on
the Qt disc so landfall still reads if Cesium is down. The GL Earth
map shares that frame - Greenwich is the texture center, not the seam.
The Earth
software sphere can grow once you have fallen in so the NASA albedo
still reads; optional `earth_8192.jpg` (Blue Marble shallow topo) is
preferred when present; Streets is a named-road overlay on the planet (not a swap of the whole globe to OSM carto), with a compass and a distance meter (Cesium emit only - Find does not write the dest as the current eye; click for a pin; map scale only closer in); Cesium pins are WGS84 from ECEF.
The Overpass footprint module stays in-tree; the chip is off the bar.
Viewsheds say No terrain. Collision stays no mesh, no DEM. OpenSky uses a bbox
(1 credit) once you have a look box. Reality telemetry is on while
I tune it: `logs/reality.log` + `logs/reality.jsonl`
(`arelis/physics/telemetry.py`). Stream URLs never land there.

Earth grew another worldwide catalog batch: ALGO and DelDOT cameras
with official look-from, NZTA and Quebec 511 camera pins, Quebec
events, Autobahn roadworks, and no-key WZDx for NC / IN / KS / WA /
NB / PE / YT / AK / NV. Keyed adapters are wired and wait on paste:
WSDOT cameras + alerts, OHGO, DriveNC cameras, NSW cameras,
DriveTexas conditions, and the Travel-IQ CARS fleet. Same-host
completeness pass added South Australia closures, Main Roads WA
roadworks + events, INGV / GEOFON / IRIS / NRCAN / GeoNet station
text, MoDOT cameras, Quebec construction and road conditions, and
Fintraffic / Lithuania / Quebec road-weather stations. Individual
cars stay a labeled hole.
Enter Earth locks the plate to now when the lab can, takes one
published snapshot, then coasts. Leave clears; re-enter refetches.
Live keeps pulling on TTL / look walk - not a one-hertz poll.
Air and ships coast as interpolated, then dead-reckoned, then stale.
Sats keep SGP4 between TLE polls. Each Earth layer and solar body kind has
its own sodium mark (`arelis/ui/earth_marks.py`) - Qt overlay, Cesium
billboards, inspect card, and solar roster share the same drawn paths.
Heading is the nose of the air/sea mark. A photoreal miss does not
kill the globe. Overlay paints freshness
and an inspect card with source. Completeness is the anti-beacon:
do not thin a region. Mid-ocean VHF is deaf; I do not buy sat-AIS.
Starlink is a sample, not a painted shell. Individual cars stay a
labeled hole. WGS84 on `earth.local_camera` is enough for an owned pin.
Click an owned camera for live footage (the stream you pasted), sitting
in the frustum when heading is set. Official publisher stills refresh
on click when the catalog JSON includes them. Stream URLs stay off the
pin. The lab camera uses ecliptic north as up.

Next: more no-key 511 / WZDx / camera inventories and official still
CDNs (WA/TX cameras stay keyed); VIIRS only if Mines opens FINAL without a
login. Out stays out (sat-AIS, unowned cameras, face index, VIN).
[earth.md](earth.md).

**Mail.** There is no Mail tab. Credentials live in `data/secrets.yaml`.

## 0.2.8

Daily-driver pass: scanned PDFs, the missing tools, Allow holes,
and a model picker after setup. Full notes:
[v0.2.8](releases/v0.2.8.md).

## 0.2.7

The rest of the house after 0.2.6. Pictures, the desk, mail,
texts, calendar, and she does the thing you asked. Earth on a
checkout. Full notes: [v0.2.7](releases/v0.2.7.md).

## 0.2.6

The conversation 0.2.5 did not prove. Deep research is 32 rounds even
on the default fast chip. Empty chat after a scrape asks her to write
instead of pasting the page. A granted folder includes the files
inside it. Full notes: [v0.2.6](releases/v0.2.6.md).

## 0.2.5

The persona is unchanged. Every turn still lists every tool so the
prefix cache lives, but the skill-card essays are gone: telegraph
policy plus skinny schemas. Static prompt is about 5,500 tokens
instead of about 22k. Full notes: [v0.2.5](releases/v0.2.5.md).

## 0.2.4

The glass, the prefix, and Reality as a permanent room. The 3D plate
and the Earth zone are still checkout-only. Full notes:
[v0.2.4](releases/v0.2.4.md).

## 0.2.3

- **First open names a model.** After the folder question she looks at
  this PC, recommends one tag, and pulls it. Confirm it, or pick Gemma /
  DeepSeek. One model at a time - both chips are that tag. An upgrade
  from 0.2.2 that never pinned a tag is asked once.
- **Rooms come back.** The last room you actually entered is there on
  the next launch. Leave if you want orbit instead. Creating a room
  without going in does not count. Jobs never resume a room.
- **Mail, SMS, and calendar stay dark** until they are connected. They
  are hidden from Systems. Chat will say she cannot, instead of calling
  a tool that always fails.
- **A clock ask skipped the tool list** in that installer. This checkout
  keeps the schemas on (prefix cache) and skips the web floor instead.
- **Typing in the window** no longer raises a `TypeError` on every
  keystroke.
- **Run a program.** Name a `.py` in the project - she starts it,
  waits, and answers from what it printed. Allow first (Settings →
  Allow → programs). Not a shell, not her own test suite, not
  `schedule run_now`. A room with `kind: code` leans on that plus
  files. You can still run the file yourself.
- **Documents.** PDF, Word, spreadsheet, or a markdown note - a real
  file. Open / show in folder. In a room: that room's `documents`
  folder. In orbit: `outputs/documents/`. Chat is not the document.
  TeX in the body (`$$`, `\( \)`, `\frac`) becomes unicode math in
  every format, including the chat bubble and the desk markdown preview.
- **Charts.** Same open / show chip. Room `plots` folder, or
  `outputs/plots/` in orbit. `path=` is a table (CSV). The PNG name
  is `out=`. A graph of position over time is python then plot, not
  matplotlib in the cell.
- She can read her own source (`workspace` read of `arelis/…` /
  `docs/…` on a checkout; installed copies get a read-only package
  root). Inspect is read + `git_info`; writes to her package still
  Allow.
- **Mail.** Trash, archive, mark read/unread, move, make a folder.
  Allow first. Looking still does not mark mail read. Jobs cannot change
  the mailbox.
- **Calendar tile.** Ctrl+7 still opens the local calendar. Chat will not
  pretend Google is connected until you connect it.
- **Phone.** One sideloaded app. Scan the QR on the same Wi-Fi. First
  open of the day is a new chat (orbit), like glass; yesterday stays
  in **chats**. If the PC is away, Gemma on the phone (install after
  pair, ~2.6 GB). Those words copy in when the house is back.
