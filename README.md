# canvas-today

A daily "what's due" page for Canvas. It reads your Canvas calendar feed and your course files, then opens one page showing what is overdue, due today, due this week, and worth starting on now.

## Setup (once)

```
python3 -m venv .venv
.venv/bin/pip install -e .
cp config.example.toml config.toml
```

1. In Canvas, open **Calendar** and click **Calendar Feed** (bottom of the right sidebar). Copy the URL.
2. Paste it into `config.toml` as `feed_url = "..."`. Treat it like a password: anyone with it can read your calendar. `config.toml` is never committed.
3. For each class, copy `courses/example.toml.sample` to `courses/<class>.toml` and fill in the grade weights and any exam dates from the syllabus. The comments in the sample explain each line.

Optional: add `alias today="/path/to/canvas_tool/.venv/bin/today"` to your `~/.zshrc` so you can type `today` anywhere. The examples below assume that.

## Daily use

| Command | What it does |
| --- | --- |
| `today` | Fetch the feed, build the page, open it in your browser |
| `today done k3f9` | Mark an item finished from the terminal (the 4-character id is shown on each row) |
| `today undo k3f9` | Un-mark it |
| `today check` | List items that didn't match a course or category, and mistakes in course files |
| `today schedule --at 10:00` | Open the page automatically every day at that time (add `--weekdays` for Mon–Fri only) |
| `today unschedule` | Stop the automatic run |

On the page itself, tick the box on a row to mark it done. A toast at the bottom offers Undo for a few seconds.

Two options go **before** the command name: `--no-open` (build the page without opening it) and `--offline` (use the last saved feed). Example: `today --offline check`.

## Reading the page

Items are grouped by urgency:

- **Overdue**: past due in the last 3 days and not marked done
- **Due today** / **Due tomorrow**
- **This week**: the next 7 days
- **Start preparing**: further out, but inside the lead time for that kind of item (exams 10 days, projects and papers 7)
- **On the horizon**: exams, projects, and anything worth 5% or more, up to 30 days out

Each row shows the course, the kind of item, when it is due, and its share of your grade when the course file knows it.

## Good to know

- **Canvas can't tell the tool what you've submitted.** Finished items stay listed until you tick them (or run `today done <id>`) or they pass their due date.
- **The page opens from `http://127.0.0.1:8787`.** `today` starts a small server on your machine that makes the tick-boxes work (it only accepts connections from this computer). It stops itself after 12 idle hours, and running `today` starts it again. If port 8787 is taken, set `port = 9000` (or any free port) in `config.toml`; `today` then falls back to the plain file and tells you ticking is unavailable. With `--no-open` no server is started.
- **Things not in Canvas** (an exam listed only in the syllabus) go in an `[[event]]` block in the course file.
- **Recurring noise** such as office hours can be hidden with `ignore_titles = ["Office Hours"]` in `config.toml`.
- **Asleep at the scheduled time?** The page opens when the laptop next wakes. If it was shut down, run `today` by hand.
- **No connection?** The last saved copy is used, and the page says so if that copy is old.
- **New item not labelled right?** Run `today check`, then add a keyword to the matching category in the course file.

Your feed URL, course files, syllabi and generated page all stay on your machine and are git-ignored.
