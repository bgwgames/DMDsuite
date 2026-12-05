# launchers - one double-click starts a server and opens its page

Nothing to install: Windows cmdlets and `python` on PATH. Each `.bat` here can be
double-clicked in Explorer: it starts that server if it is not already listening,
waits until the door actually answers, then opens the page in your default browser.
The servers keep running after the console window closes.

| File | What it does |
| --- | --- |
| `start-all.bat` | Assistant Suite, DMDsuite and Dispatch Assistant, one after another, then opens the Assistant Suite (checks + live hardware strip) |
| `start-assistant-suite.bat` | the Assistant Suite dashboard (port 8120); pass a folder to index at once: `start-assistant-suite.bat C:\Path\To\Project` |
| `start-dmdsuite.bat` | DMDsuite's own dashboard (port 8100) |
| `start-assistant.bat` | the Dispatch Assistant (port 8765) |
| `start-engine.bat` | the DMD engine on port 8000 - only if you want DMDsuite's live checks |
| `start-model-runner.bat` | loopback Ollama (port 11434); the Assistant Suite never needs it |
| `status.bat` | what is listening now, port by port, and who started it |
| `stop-all.bat` | stops the processes THIS launcher started, and their children |
| `open-logs.bat` | opens the `logs` folder in Explorer |

From a terminal, the same engine takes switches:

```
powershell -NoProfile -File _launch.ps1 -Service asstsuite -Browser
powershell -NoProfile -File _launch.ps1 -All -WithRunner -WithEngine
powershell -NoProfile -File _launch.ps1 -Service asstsuite -Folder C:\My\Project -Endpoint http://127.0.0.1:11434/v1 -Model qwen3-coder
powershell -NoProfile -File _launch.ps1 -Status
powershell -NoProfile -File _launch.ps1 -Stop -All
powershell -NoProfile -File _launch.ps1 -Restart -Service dmdsuite
```

## What "started" means here

A service is reported listening only after an HTTP request to its own port came
back: DMDsuite `/`, the Assistant `/`, the Assistant Suite `/`, the engine
`/api/health`, Ollama `/api/tags`. If a server does not answer within its budget
(8 s for the dashboards, 12 s the engine, 20 s Ollama) the launcher prints the
last log lines instead of claiming success. Clicking again when it is already
up says so and does not start a second copy:

```
Assistant Suite: already running at http://127.0.0.1:8120/ (HTTP 200) - not started a second time.
```

Ports live in one table at the top of `_launch.ps1` (`$Table`): change `Port`
there, or pass `-Port N` for a single service. `-Port` only applies to the
service you named.

## Folder placement and overrides

`launchers\` sits inside `Dispatch Engine`; the Dispatch Assistant is found as
the sibling `dispatch-assistant`. If they are elsewhere:

```
set DISPATCH_ENGINE=C:\Where\Dispatch\Engine
set ASSISTANT_ROOT=C:\Where\dispatch-assistant
```

State that the launcher keeps for itself (created on first run, safe to delete):

- `logs\<service>.log` and `.err.log` - what each server printed.
- `state\<service>.pid` - the process it started, and `state\assistant-store`
  for the Assistant's own index/history, so the launcher's Assistant keeps
  its data instead of starting empty.

## Safety habits, matching the suites

- **Nothing is stopped that the launcher did not start.** `stop-all` only acts
  on recorded pids, and before killing it re-reads that process's command line
  and checks it still matches the service. Windows reuses process numbers, so
  this is the guard:
  `the pid recorded here (1234) is alive but is not asstsuite, so it was NOT stopped`.
- **Memory is checked before starting another server.** Free physical RAM below
  5% (the same WMI class the Assistant Suite strip reads) prints a plain warning
  and refuses; `-Force` overrides it knowingly.
- **Loopback only:** every URL here is `127.0.0.1`, and the browser step is
  `explorer.exe <url>` with a `cmd /c start` fallback; if neither works you are
  told the address to type.
- **A started server is left running** when you close the window. To bring the
  stack up at sign-in, add `start-all.bat` to a Startup shortcut or a scheduled
  task - the script is idempotent, so running it twice costs nothing.

## Verified on this machine

- `-Status` reads all five ports; it correctly distinguishes a server this
  launcher started (`this launcher, pid 4244`) from one already running
  (`not by this launcher` - your own Assistant on 8765 is left alone).
- Start → verify → re-click (no second copy) → stop, with "nothing answers at
  ... now" after each stop.
- RAM line agrees with the Assistant Suite strip: 12 GB free of 63.9 GB
  physical RAM (19% free) at the time of testing.
- A mis-set path is reported, not guessed: `cannot start - no app.py in ...
  Set DISPATCH_ENGINE or ASSISTANT_ROOT to the right folder.`

Known limits, stated plainly: the launcher can only verify that a door answers,
not that the page painted correctly; `logs` are append-free (a restart overwrites
the previous run's log); and Ollama is optional - if `ollama.exe` is not found the
runner reports that and everything else still starts.
