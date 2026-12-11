# <img src="docs/logo.svg" alt="" width="44" align="absmiddle"> Sweatmark

**One shared memory of your training for all your AI agents. They read it over MCP and propose plan changes; you approve or reject each one.**

*Formerly FIT Studio.*

<img src="docs/approval.gif" alt="Reviewing an assistant's suggestion: keep one change, write a note for the assistant, approve" width="960">

*Synthetic example data.*

Sweatmark imports FIT, GPX, TCX and JSON workout files, a whole Strava export or an Apple Health export, into a local library, and picks up new files from an inbox folder by itself. It shows each session's data and splits, keeps your goal, your training plan and a training diary, and compares the plan with what you actually did. An AI assistant such as Claude Desktop connects over [MCP](https://modelcontextprotocol.io); a chat without MCP can get the same picture from a context pack you copy. It can read all of this, but it cannot edit it: it can only **propose** a change to the goal or plan, with a reason and the workouts it is based on, or suggest an answer to a diary question. You review the before/after, keep all of it or only some changes, leave a note the assistant can read, and approve or reject. Every accepted change is kept as a new version.

## Try it

You need **Python 3.11 or later** ([python.org](https://www.python.org/downloads/)). Download the repository (**Code → Download ZIP**) and extract it, then:

- **macOS**: double-click **`start.command`**.
- **Windows**: double-click **`start.bat`**.
- **Linux**: run `sh start.sh`.

The first launch installs what it needs; the browser opens at <http://127.0.0.1:8765>. Later launches work offline.

Or install it as a command with [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/maizitto/sweatmark.git
sweatmark
```

Then click **Load example**. You get synthetic workouts, a goal, a plan with a finished block and a coming week, and one suggestion from an "example assistant". Open **Plan**: see which sessions were done, missed or different, then review the suggestion.

### Sandbox: try the whole flow first

Double-click **`sandbox.command`** (macOS) or **`sandbox.bat`** (Windows), or run `sh start.sh --sandbox` / `sweatmark --sandbox`. Sweatmark opens on a **guided tour** with a separate practice library in `~/Sweatmark Sandbox`, never your real one:

1. Drag the sample files from `Try these files` into `Inbox`: a run with new personal bests, a heart-rate spike and a GPS jump; an Apple Health export with cardiac drift; the same run again (imported once); a broken file (reported, not guessed).
2. Look at the analysis, rate the effort, add your shoes, see your training load and routes.
3. Run the **example assistant**: a real MCP client with fixed, visible rules instead of a language model. It reads your plan, load and bests and proposes threshold intervals for your watch. Review it, keep part of it, leave a note, approve.
4. Connect your own assistant to the sandbox and ask it about your week.

`--sandbox --reset` starts over; deleting the folder removes it.

## What it does

- **Library.** Import FIT, GPX, TCX, JSON or JSONL files, whole folders, the ZIP of a Strava bulk export or of an Apple Health export. The original files are stored byte for byte next to the parsed data. Re-importing the same file does nothing. Search covers your notes; filter by sport, dates, distance or rated sessions.
- **Inbox folder.** Sweatmark watches `~/Sweatmark Inbox` while it runs (`Inbox` inside the library folder when you use `--data-dir`): drop a file, a ZIP or an unzipped Apple Health export there and it is imported within seconds, with a notice when it holds a new personal best. Files stay where they are and are read once, also across restarts; a file that could not be read is tried once more after an hour, for example in case it was still downloading from a cloud folder. A GPX or TCX saved with a `.fit` name is read as what it is. In **Settings**, choose another folder with your system's folder dialog, or turn watching off.
- **Apple Health.** The `export.zip` from the Health app (or its unzipped folder): every workout with heart rate, distance, power, pauses and the GPS route, read as a stream so a multi-gigabyte export works on a laptop. In the same pass: sleep, resting heart rate and HRV per day.
- **Sleep and recovery.** From the Apple Health export: minutes asleep per night (in bed and awake are not counted, and overlapping records from the watch and the phone count once), resting heart rate and HRV (SDNN, as Apple records it) per day. **Progress** shows the last 7 days next to the 28 before and the weekly means. These are your own values against your own earlier values: no readiness score. They are as fresh as your last export.
- **Workout detail.** Heart rate, pace or speed and power over time, laps, the route drawn from the GPS track (no map service is contacted) and data-quality notes. Gaps in the recording are left empty.
- **Possible duplicates.** Two recordings of the same session (one from the watch, one from another app) are stored as two workouts, because ids come from the content. The list and the detail mark them when they share the sport, start at most 2 minutes apart and have a distance within 3% and a duration within 10%. Nothing is merged or deleted: remove one, mark it as not counted (it stays in the library but leaves weekly totals, training load, gear distance, personal bests and trends), or mark them as not duplicates. Until you choose, both count.
- **Measurement errors left out.** Heart-rate spikes (a strap losing contact, a wrist sensor locking onto cadence) and GPS distance jumps are left out of zones, best efforts and drift, and the detail says how many. The stored data is not changed.
- **Best efforts and cardiac drift.** Each workout shows its fastest 1 km, mile, 5 km… with their rank in your library, and, for steady runs and rides of 40 minutes or more, aerobic decoupling: how much the pace (or power) per heartbeat fell from the first half to the second. When it is not given, the detail says why: a structured session, a pace that changed by more than 10% between the halves, or too few samples.
- **Structured workouts as run.** For a workout the watch ran step by step, each work repetition with its target and the share of its time inside the target, read from the steps the watch writes into the `.fit` file.
- **Pool swims.** Sets as the watch recorded them, with the rest after each set (the watch logs a pause at the wall as a lap with no distance) and SWOLF averaged over the set's active lengths only.
- **How it felt.** Rate each workout's effort from 1 to 10 and add a note: legs, sleep, weather, pain. Weekly totals add an effort load (effort × minutes).
- **Splits your way.** 1 km splits are saved at import. You can also show 400 m, 1 mile, 5 km, every 5 minutes or any length you type. They are calculated from the recorded samples when you ask; the saved data does not change.
- **Heart-rate zones.** Enter your maximum heart rate once and each workout shows time in five zones (below 65%, 65–80%, 80–88%, 88–95%, 95% and above of your maximum), counting active time only.
- **Progress.** Personal bests found inside any run (fastest 1 km, mile, 5 km, 10 km, half and full marathon), best cycling power from 5 seconds to an hour, and an aerobic-efficiency trend: speed per heartbeat on steady runs, easy runs only once you set a maximum heart rate.
- **Comparable sessions, side by side.** For each workout, earlier sessions of the same sport within ±15% of its distance, each with the reason it was chosen and the pace and heart-rate differences. Open any of them side by side: the time gap at every 100 m, like a watch's virtual partner, and the 1 km splits of both.
- **Training load.** Fitness (42-day average), fatigue (7-day average) and form, from effort × minutes or from time in heart-rate zones. Weeks whose load jumps more than 30% above the previous four are marked.
- **Shoes and bikes.** Add your gear with a replacement limit; new workouts of the chosen sport get it automatically and the distance adds up. Change it in any workout.
- **Your routes.** Every GPS track you recorded, drawn on top of each other (more often run, darker line), grouped by area, with drag and zoom. Drawn in your browser from your own data. A base map is optional and off by default: its tiles come from the OpenStreetMap tile servers, which then see your IP address and the map areas on screen, not your tracks.
- **Goal and plan, versus what you did.** Each planned session is matched to a workout of the same sport on the same day: *done*, *different* (duration more than 25% off), *missed* or *upcoming*. Weekly totals show recorded against planned minutes. Put the plan in your calendar (`.ics`) or on your watch: each upcoming session as a `.fit` workout. Sessions can have steps (warm-up, `5 × (3 min @ 4:10–4:22/km + 2 min recovery)`, cool-down) with pace, heart-rate or power targets; the watch follows them step by step. Once you have run one, the plan compares each planned repetition with the one the watch recorded: length against the plan, and whether the lap's average pace, heart rate or power was inside the target.
- **Suggestions you control.** Approve all of a suggestion or only some changes, and leave a note. The assistant reads your note and what was kept.
- **Every version kept.** Goal and plan keep their history. Bring back an earlier version with one click; it is saved as a new version.
- **See what the assistant read.** The Plan page shows when an assistant last called Sweatmark and which tools it used, with their arguments but never the results.
- **Diary.** Write down a question ("Is my heart rate lower at the same effort than in October?"), attach workouts as evidence, and close it with your own conclusion. A connected assistant can suggest an answer with the numbers, the workouts it used and what the data cannot tell; you keep or dismiss it, and the conclusion stays yours to write.
- **Export and backup.** Compact or detailed JSON/JSONL for any AI tool, with GPS and device identifiers excluded unless you include them. A **context pack** puts goal, plan versus actual, weekly totals, recent sessions and your diary in one Markdown text to paste into any AI chat. One-click backup of the whole library, and restore.
- **English and Italian** interface (button at the bottom of the sidebar). Install it as an app from the browser's address bar (Chrome, Edge, Safari's *Add to Dock*); it still runs only on your computer.

<img src="docs/library.jpg" alt="The library: totals, distance per session, time by sport and a workout's detail" width="960">

<img src="docs/progress.jpg" alt="Progress: personal bests for 1 km to 10 km with the top three each, and the aerobic-efficiency chart" width="960">

## Connect your AI assistant (MCP)

The **Plan** page shows the exact configuration for your computer and your client, with a copy button: **Claude Desktop, Claude Code, Codex CLI, OpenCode, Gemini CLI, Cursor, VS Code, LM Studio**, and any other client that starts a local MCP server. The model must support tool calls. For Claude Desktop it looks like this:

```json
{
  "mcpServers": {
    "sweatmark": {
      "command": "/path/to/sweatmark/.venv/bin/python",
      "args": ["/path/to/sweatmark/run.py", "--mcp"]
    }
  }
}
```

With pipx the command is `sweatmark` and the arguments are `["--mcp"]`. OpenCode, for example, takes the same command in `opencode.json`:

```json
{ "mcp": { "sweatmark": { "type": "local", "command": ["sweatmark", "--mcp"], "enabled": true } } }
```

**Clients that take a URL** (Open WebUI and others): on the Plan page choose **By URL** and **Start the HTTP server** (it starts again with Sweatmark until you stop it), or run `sweatmark --mcp-http`. It listens on `127.0.0.1:8767` and every request needs the library's token, as `Authorization: Bearer <token>` or inside the address (`http://127.0.0.1:8767/<token>/mcp`). **New token** locks out every client that has the old one.

**ChatGPT** connects only to servers on the internet. Without a connector: copy the **context pack** (Export page) into the chat; ChatGPT reads it, and you carry any change into the plan yourself. With a custom MCP connector, where your ChatGPT plan allows it: start MCP over HTTP (read-only is a good idea), open a tunnel to it yourself (for example `cloudflared tunnel --url http://127.0.0.1:8767`) and add the tunnel's address with the token path as a custom MCP connector. While the tunnel runs, anyone with that address can read your training summaries; stop it and make a new token when you are done.

| Tool | What the assistant gets |
| --- | --- |
| `get_training_context` | Current goal and plan with their versions, suggestions waiting for you and your three latest decisions with your notes |
| `get_plan_adherence` | Each planned session with what was actually done, and for sessions with steps each planned repetition against the recorded one |
| `get_weekly_summary` | Sessions, minutes, distance and effort load per week, against planned minutes |
| `list_workouts`, `get_workout` | Sessions and their splits, without GPS or identifiers, with your effort rating and note, best efforts, cardiac drift (or why it is not given), the repetitions of a structured workout with time in target, possible duplicates (or the workout it duplicates, when you left it out of the counts), gear and the values left out as measurement errors; time in heart-rate zones once you set your maximum |
| `get_splits` | Splits of any length or duration for one workout |
| `get_records` | Personal bests for running distances and cycling power, all time or recent months |
| `get_efficiency_trend` | Speed per heartbeat on steady runs over time, with a rolling median |
| `get_comparable_workouts` | Earlier similar sessions, with reasons |
| `compare_workouts` | Two sessions aligned by distance: time gap every 100 m and splits |
| `get_training_load` | Fitness, fatigue, form and weekly load, with weeks that rose sharply |
| `get_recovery` | Sleep, resting heart rate and HRV per day from an Apple Health export, weekly means, last 7 days against the 28 before |
| `get_gear` | Shoes and bikes with distance, sessions and replacement limit |
| `list_diary_questions` | Your questions, evidence, conclusions and the answers suggested so far |
| `propose_change` | Suggests a new goal or plan, sessions with steps included; it waits for your approval |
| `answer_diary_question` | Suggests an answer to an open diary question, with the workouts it cites and what the data cannot tell; you keep or dismiss it |
| `get_proposal` | Your decision, your note, and which changes were kept |

If you edit the plan while a suggestion is open, that suggestion becomes outdated: approving it can never overwrite a newer version. Suggestions expire after 72 hours. Use `--read-only` (or `SWEATMARK_MCP_READ_ONLY=1`) to remove `propose_change` and `answer_diary_question` entirely.

The approval step limits what the assistant can do **through Sweatmark's MCP tools**. It is not a sandbox. Any program running as your user can call the local dashboard or open the library file. That includes an assistant that can also run shell commands or edit files. Only give those broader permissions to assistants you trust.

## Your data

- Everything stays in one SQLite file, `~/.sweatmark/library.sqlite3`, readable only by your user account: workouts and their original files, how they felt, gear, goal and plan with every version, suggestions and your decisions, the diary, which inbox files were already read, and what the assistant last called. Use `--data-dir` or `SWEATMARK_DATA` to put it somewhere else. Restoring a backup saves the current library first in `backups/` next to it.
- The dashboard listens only on `127.0.0.1`. There is no account, no telemetry, and Sweatmark itself never calls an AI service: the assistant you connect does. The only request to the internet is the optional base map on Progress, off by default.
- Data you let an assistant read goes to that assistant's provider under their terms.
- Sweatmark shows data; it is not medical advice.

Limits: 32 MB per file (8 GB for a ZIP archive or an Apple Health export, 2 GB for a backup), 20,000 workouts per library. The inbox watches the newest 5,000 files in its folder.

## Options

| Option | |
| --- | --- |
| `--port 8766` | Use another port |
| `--no-browser` | Do not open a browser tab |
| `--data-dir PATH` | Library folder (`SWEATMARK_DATA`) |
| `--watch PATH` | Watch this folder instead of the inbox chosen in Settings (`SWEATMARK_WATCH`) |
| `--no-inbox` | Do not watch any folder (`SWEATMARK_NO_INBOX=1`) |
| `--mcp` | Run the MCP server on stdio instead of the dashboard |
| `--mcp-http` | Run the MCP server over HTTP on `127.0.0.1:8767` (token required) instead of the dashboard |
| `--read-only` | With `--mcp` or `--mcp-http`: no `propose_change` or `answer_diary_question` (`SWEATMARK_MCP_READ_ONLY=1`) |
| `--sandbox` | Practice library with sample files and a guided tour (`~/Sweatmark Sandbox`, or `--data-dir`) |
| `--reset` | With `--sandbox`: start the sandbox over |
| `--version` | Print the version |

`start.command`, `start.bat` and `start.sh` pass these options on, for example `sh start.sh --watch ~/workouts`.

### Docker

```bash
docker build -t sweatmark .
docker run --rm -p 127.0.0.1:8765:8765 -v sweatmark-data:/data -v "$HOME/Sweatmark Inbox":/inbox sweatmark
```

The dashboard has no login: publish the port on `127.0.0.1` only, as above. To use MCP over HTTP from the host, also publish `-p 127.0.0.1:8767:8767`. The container runs as an unprivileged user; the library lives in the `sweatmark-data` volume and files put in `~/Sweatmark Inbox` are imported automatically.

## Supported files

- FIT activity files, with CRC validation. Multisport files are split when session boundaries are clear.
- GPX tracks. GPX has no timer, so active time is the elapsed time, pauses included, and distance is measured from the track; the workout says so.
- TCX activities with laps, heart rate, cadence, speed and power.
- Apple Health exports (`export.zip` or the unzipped folder): workouts with heart rate, distance and power samples, pause events and the GPX route. Each workout keeps a small archive with its own part of the export as the original file.
- ZIP archives such as a Strava bulk export: every supported file inside is imported on its own, `.gz` files included, and Strava's `activities.csv` names the sport when a file does not. XML files that declare entities are refused.
- HealthKitExporter JSON (compact and earlier formats) and `fit-recap` archives.
- Sweatmark archives and JSONL with one workout per line.

Splits are 1,000 m plus the final remainder, timed from cumulative distance and excluding pauses when the FIT timer events allow it. Swimming keeps the source's laps. Estimated values are marked in `split_quality`.

## Tests

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

236 tests, synthetic data only. They cover imports (FIT, GPX, TCX, ZIP, Apple Health), splits of any length, heart-rate zones, effort ratings, personal bests and efficiency, calendar and FIT workout files, persistence, backup and restore (including upgrading older backups), the approval rules, restoring versions, plan adherence, the context pack, the inbox folder, data cleaning, cardiac drift, training load, gear, comparisons, structured workouts read back from the `.fit` file, the diary and suggested answers, structured workouts and pool swims, possible duplicates and leaving one out of the counts, planned repetitions against recorded ones, sleep, resting heart rate and HRV from an Apple Health export, the inbox retrying files, the sandbox and its example assistant, and real MCP clients over stdio and over HTTP (token in a header or in the URL, refused without it), on the current MCP protocol (2026-07-28) and on the previous one (2025-11-25), with parallel calls. CI runs them on Linux, macOS and Windows, and checks the three launchers and the pipx install.

15 browser tests drive the real page in headless Chromium (console errors, Content-Security-Policy violations, a 375 px phone screen, basic accessibility: names for every control, image alternatives, unique ids), and the code is checked with ruff and mypy:

```bash
.venv/bin/python -m pip install playwright && .venv/bin/python -m playwright install chromium
.venv/bin/python -m unittest discover -s e2e -v
.venv/bin/ruff check sweatmark tests e2e scripts run.py && .venv/bin/mypy
```

`scripts/benchmark.py` builds a synthetic library and times the import and the main pages. With 5,000 workouts of one hour each (373 MB), importing takes 11.6 ms per workout, the library page 37 ms and personal bests 158 ms from cache (25 s once, in the background, after an update that changes how workouts are analysed), on an Apple-silicon laptop.

## License

[Apache-2.0](LICENSE). The bundled fonts, Inter Tight and IBM Plex Mono, are under the SIL Open Font License ([texts](sweatmark/static/fonts)).

Made by [Matteo Masitto](https://masitto.it).
