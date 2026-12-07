# FIT Studio

**Your training history on your own computer. Your AI assistant can read it and suggest changes to your plan. Nothing changes until you approve.**

<img src="preview.jpg?raw=true" alt="FIT Studio: an assistant's suggested plan change waiting for approval" width="1200">

*Screenshot with synthetic example data.*

FIT Studio imports FIT and JSON workout files into a local library. It shows each session's data and splits, and it keeps your goal, your training plan and a training diary. An AI assistant such as Claude Desktop connects over [MCP](https://modelcontextprotocol.io). It can read all of this, but it cannot edit it: it can only **propose** a change, with a reason and the workouts it is based on. You review the before/after in the dashboard and approve or reject it. Every accepted change is kept as a new version.

## Try it in two minutes

You need **Python 3.11 or later** ([python.org](https://www.python.org/downloads/)).

**macOS**: download the repository (**Code → Download ZIP**), extract it and double-click **`start.command`**. The first launch installs what it needs; the browser opens at <http://127.0.0.1:8765>.

**Any system**:

```bash
git clone https://github.com/maizitto/fit-studio.git
cd fit-studio
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt   # Windows: .venv\Scripts\python
.venv/bin/python run.py
```

Then click **Load example**. You get synthetic workouts, a goal, a four-session plan and one suggestion from an "example assistant". Open **Plan**, compare before and after, tick *I have reviewed these changes*, and approve or reject.

## What it does

- **Library.** Import FIT, JSON or JSONL files or whole folders. The original files are stored byte for byte next to the parsed data, so you can always download them again. Re-importing the same file does nothing.
- **Workout detail.** Heart rate, pace or speed and power over time, 1 km splits, laps, and data-quality notes. Missing values stay missing; they are never filled in.
- **Comparable sessions.** For each workout, earlier sessions of the same sport within ±15% of its distance, each with the reason it was chosen and the pace and heart-rate differences.
- **Goal and plan.** Edit them yourself, or review an assistant's suggestions. Each change records who made it and why.
- **Diary.** Write down a question ("Is my heart rate lower at the same effort than in October?"), attach workouts as evidence, and close it with your own conclusion.
- **Export.** Compact or detailed JSON/JSONL for any AI tool. GPS coordinates and device identifiers are excluded unless you include them.

## Connect your AI assistant (MCP)

The **Plan** page shows the exact configuration for your computer, with a copy button. For Claude Desktop, add it to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "fit-studio": {
      "command": "/path/to/fit-studio/.venv/bin/python",
      "args": ["/path/to/fit-studio/run.py", "--mcp"]
    }
  }
}
```

For Claude Code: `claude mcp add fit-studio -- /path/to/fit-studio/.venv/bin/python /path/to/fit-studio/run.py --mcp`

| Tool | What the assistant gets |
| --- | --- |
| `list_workouts`, `get_workout` | Sessions and their splits, without GPS or identifiers |
| `get_training_context` | Current goal and plan with their versions |
| `get_comparable_workouts` | Earlier similar sessions, with reasons |
| `list_diary_questions` | Your questions, evidence and conclusions |
| `propose_change` | Suggests a new goal or plan; it waits for your approval |
| `get_proposal` | Whether a suggestion was approved, rejected or became outdated |

If you edit the plan while a suggestion is open, that suggestion becomes outdated: approving it can never overwrite a newer version. Suggestions expire after 72 hours. Set `FIT_STUDIO_MCP_READ_ONLY=1` to remove `propose_change` entirely.

The approval step limits what the assistant can do **through FIT Studio's MCP tools**. It is not a sandbox. Any program running as your user can call the local dashboard or open the library file. That includes an assistant that can also run shell commands or edit files. Only give those broader permissions to assistants you trust.

## Your data

- Everything stays in one SQLite file, `~/.fit-studio/library.sqlite3`, readable only by your user account. Use `--data-dir` or `FIT_STUDIO_DATA` to put it somewhere else.
- The dashboard listens only on `127.0.0.1`. There is no account, no telemetry, and FIT Studio itself never calls an AI service: the assistant you connect does.
- Data you let an assistant read goes to that assistant's provider under their terms.
- FIT Studio shows data; it is not medical advice.

Limits: 32 MB per file, 20,000 workouts per library.

## Options

`run.py --port 8766` uses another port, `--no-browser` does not open a tab, `--data-dir PATH` picks the library folder, and `--mcp` starts the MCP server on stdio instead of the dashboard.

## Supported files

- FIT activity files, with CRC validation. Multisport files are split when session boundaries are clear.
- HealthKitExporter JSON (compact and earlier formats) and `fit-recap` archives.
- FIT Studio archives and JSONL with one workout per line.

Splits are 1,000 m plus the final remainder, timed from cumulative distance and excluding pauses when the FIT timer events allow it. Swimming keeps the source's laps. Estimated values are marked in `split_quality`.

## Tests

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

The tests use synthetic data only. They cover imports, splits, persistence, the approval rules, the diary and a real MCP client over stdio.

## License

[Apache-2.0](LICENSE)
