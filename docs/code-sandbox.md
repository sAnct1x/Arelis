# Running code: the sandbox

When you ask Arelis to work something out in Python (fit a curve, run an
analysis, make a plot), she can now write the code and run it herself, with
no Allow card, in a sandbox. If that code needs to change one of your files,
or to use the network, she asks you first.

A short numerics cell (`python`) is for math, a fit, or a chart saved in
the work folder. It can also import openpyxl and write a formatted Excel
workbook with formulas, styled headers and an in-sheet chart into that
folder. It cannot use the network, and it cannot change a file
outside that work folder or a results folder. A write it only builds while
running is still refused, and nothing is changed there. Programs that need
the network or a file you named run through `run_script` in the same
sandbox: when a run is stopped on a network or outside-write boundary, Arelis
immediately raises the Allow/Deny card below and re-runs right away if you
allow it (or clears the card and records the decline if you deny).

## What the sandbox is

- **Its own folder.** The code runs in this chat turn's work folder
  (`outputs/work/<turn>/` in Arelis's data folder). It can create, change and
  delete files there freely. A chart it saves there as a PNG shows in chat.
- **Your files are read only.** It can read your data files in a workspace
  folder or the work folder. Reading a file outside those folders is
  refused; the same code should run through `run_script` so the file card
  can ask first. Writing, deleting, moving or renaming anything outside
  its folder is refused, and nothing is changed there.
- **No network unless you allow it.** A `run_script` attempt that tries to
  reach the internet or look up a host name is stopped before anything is sent,
  and you immediately see an Allow/Deny card naming the hosts or network access
  requested. If you allow it, the script re-runs right away with network access.
  If you don't, nothing changes.
- **No other programs.** It cannot start another program or a shell.
  That still holds if a library such as openpyxl or matplotlib hands the
  cell `os` or `sys`: starting a process, opening a network connection, or
  importing a blocked module is refused at run time.
- **Time and memory caps.** It stops after 60 seconds (she can ask for up to
  120). On Windows it also stops at 2 GB of memory or 130 seconds of CPU.

## When the code wants to change your files

The run is stopped at that outside write before anything outside the folder
changes, and you immediately see a card titled **Let this code change your files**.
It lists each path and what the code wants to do to it (write, delete or move),
and shows the whole code. If you allow it, that run re-executes right away and may
change exactly those paths. Network stays off unless the same card also
asked for it, and the caps stay on. If you don't, nothing changes.

Running a script that is already in one of your projects is unchanged: it
runs as you, with full access, after you allow it.

## What is enforced and what is best effort

Be clear on this: the sandbox stops mistakes and ordinary code. It is not a
security boundary against code written to escape it.

Enforced by the operating system (a Windows job object, Linux seccomp-BPF, or macOS sandbox profile):

- Only one process. Starting a second process (`fork`, `vfork`, `clone`, `execve`, `posix_spawn`, or `CreateProcess`) fails at the kernel level.
- On Windows, the 2 GB memory cap, the 130 second CPU cap, and automatic termination if Arelis stops waiting for the process or closes.
- On Linux and macOS, the 130 second CPU cap via `RLIMIT_CPU`.

Enforced by Arelis:

- The wall-clock limit. Arelis kills the process when time is up.
- The environment. The code gets no API keys, tokens or passwords from
  Arelis's environment.

Best effort (a Python audit hook inside the sandboxed process):

- The file guard, the network guard and the program guard. They catch
  everything that goes through Python itself, including numpy, pandas,
  matplotlib and astropy writes. A compiled library that writes files or
  opens connections on its own, or code that uses `ctypes`, is not seen.
  The same gap covers `os.open` / `os.rename` with an outside `dir_fd`, and
  `os.mkfifo`: those do not raise the audit events we catch.
- On macOS and Linux, starting another Python through multiprocessing
  spawn or forkserver is blocked by replacing `_posixsubprocess.fork_exec`
  before the script runs (that call raises no audit event). On Windows the
  job object already allows only one process, and `_winapi.CreateProcess`
  is audited.
- Proxy settings point at a closed local port, which also stops many
  compiled libraries that honour them.
- Connections to this computer (`localhost`) are allowed, because Python
  uses them internally. Listening on every interface (empty host,
  `0.0.0.0`, or `::`) is refused.

On macOS and Linux there is no Windows job object, so the 2 GB memory cap is not applied at the kernel level, while the CPU cap uses `RLIMIT_CPU` and process creation is blocked at the kernel level (seccomp-BPF on Linux, `sandbox_init` on macOS) in addition to the audit hook and `fork_exec` patch above.

## Not in this version yet

- Other languages (R, Julia, and so on).
- Editing code in your own projects through the sandbox.
