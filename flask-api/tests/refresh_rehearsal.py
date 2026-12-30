"""Offline smoke test for the pinned runner environment, with no DB or secrets."""
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import manual_refresh as runner
from features import CUMSUM_COLS
from gameweek_decision import utc


def exercise():
    with gzip.open(Path(__file__).parent / "fixtures/gw18.json.gz") as recording:
        data, fixtures = json.load(recording)
    matches = {f["event"]: f["id"] for f in fixtures}
    players = {p["id"]: p for p in data["elements"]}

    def response(url, **kwargs):
        pid = int(url.rstrip("/").split("/")[-1])
        p = players[pid]
        history = []
        for gw in range(1, 18):
            row = dict.fromkeys(CUMSUM_COLS, 0)
            row.update(element=pid, round=gw, fixture=matches[gw], value=p["now_cost"],
                       transfers_in=0, transfers_out=0)
            for field in ("minutes", "total_points"):
                n, remainder = divmod(p[field], 17)
                row[field] = n + int(gw <= remainder)
            history.append(row)
        return Mock(status_code=200, json=lambda: {"history": history})

    env = {"GITHUB_RUN_ID": "111", "GITHUB_SHA": "a" * 40}
    with TemporaryDirectory() as tmp, patch.dict(runner.os.environ, env), \
            patch.object(runner, "fetch", return_value=(data, fixtures)), \
            patch.object(runner, "datetime") as clock, patch.object(runner.time, "sleep"), \
            patch.object(runner.requests.Session, "get", side_effect=response) as get:
        clock.now.return_value = utc("2026-12-29T14:00:00Z")
        payload = runner.prepare(Path(tmp))
        assert get.call_count == len(players)
    candidate = runner.load_candidate(payload, hashlib.sha256(payload).hexdigest(), "111", "a" * 40)
    assert len(candidate.players) == 691 and json.loads(candidate.metadata)["target"] == 18
    print("Verified offline training, artifact loading and candidate transfer.")


if __name__ == "__main__":
    exercise()
