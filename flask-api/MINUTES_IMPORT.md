# Local expected minutes

Use only an export you can retain for personal analysis. Keep the original file
outside this repository. No vendor login, scraper, Actions job or production
database is involved. Nothing here changes published forecasts.

Normalize a single 2026–27 source and revision to UTF-8 CSV with this exact header.
This example is synthetic.

```csv
fpl_id,gameweek,fixture_id,minutes
11,19,91,67.5
11,19,92,0
12,19,,74
```

From flask-api with Python 3.11 and requests installed, replace the source label,
first upcoming gameweek, publication timestamp and file path. Omit --published
if the source does not supply a UTC timestamp.

```sh
python minutes_import.py sample 19 --published 2026-12-31T12:00:00Z < "$HOME/Downloads/minutes.csv"
python minutes_import.py sample 19 --report
```

Imports read the official public roster and schedule once with bounded retries.
Use numeric FPL IDs. Unmapped players are listed and excluded. Correct them at
the source. A blank fixture ID means a gameweek total. For one player and week
use either that total or one row per supplied match. A match permits 0–90,
a double permits 0–180 in aggregate and a blank permits only zero. Missing
players and missing fixtures stay absent. Coverage counts distinct players with
at least one observation, including partial double weeks.

The local store is ~/.local/share/fpl-private/minutes.sqlite. Each supplied
target week replaces its full previous set for this source and first week.
Omitted weeks retain their own timestamps. Identical replay preserves capture
time. An older publication or one missing a previously known publication time
cannot supersede a dated revision. Use the actual upcoming first week on each
import. Once its deadline passes, the next import uses a different first week,
preserving earlier forecasts even for overlapping targets. No historical
backdating is supported. The offline report flags data at least 24 hours old
by publication time or, when unknown, capture time. This provisional threshold
can be reviewed once a provider and update cadence are confirmed.

## Hosted next-round minutes

On a fixture check the public step also reads the upcoming gameweek's JSON once
from [Sideline Quant](https://sidelinequant.com/data). Expected minutes are
adapted from [Sideline Quant](https://sidelinequant.com), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
rounded to two decimals and keyed by player and fixture. FPL fields are separate.
No provider file, credential, or provider points enter the repository or artifacts.
Private Flyway V20 adds a minutes feed alongside fixtures and keeps one compact
successful pre-deadline observation per week. Use the existing protected market job
and verify the minutes status separately even on a successful market poll.

Require the published schema, licence, next week, deadline, player, side and
fixture identities. Require at least 90% player-fixture coverage and publication
within 24 hours. An older revision, bad response or unavailable feed retains
the last valid values with a stale warning. No estimate is transferred to
another fixture. The owner screen also marks an observation stale after six
hours without a check. Scenario inputs are component state only. The live
optimizer, forecasts and benchmark samples never use these overrides.
