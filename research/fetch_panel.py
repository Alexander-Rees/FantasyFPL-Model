"""Cache dated Vaastav inputs outside the repository."""

import os
from pathlib import Path
from urllib.request import urlopen

ROOT = Path.home() / "FPL-Research" / "panel23"
REVISIONS = {
    25: "73cf14c852c5bbafde20ba11ebc5acd6eff965aa",
    26: "f061aafa88a921dd70fd2b0f72b8020889d8e589",
    28: "446af195d2ee324a1217f34a5a2b591189efc983",
    29: "8a90a7cbf8dd336676a5d599605fe4fd5f9bcc40",
    30: "cbf39345fdfa826870e37b1b2c777b543fed56d2",
}

FILES = ("fixtures.csv", "players_raw.csv", "teams.csv")
HASHES = {
    25: "1854ca2da4aa92f4520999f34bdd50ca92e8961c5cb9edd0199835d391e7cb5c",
    26: "c658a72baa80c9f03aed6ab5a45ff758ae5782a08163d952c9743a94f0c4e37e",
    28: "e9a6228f9cc04c9b49a0bb4492c77ae47c926bca0bfc450f125305a78df4df08",
    29: "39ee1c3b71a075ad17308150cc8e45fdc9988f7bae7913c9532e64ef490551a1",
    30: "a179cfb8f0a64c2d8cbb21af832da943b8eee46fe70b4ef81a4399b8312478da",
}

if __name__ == "__main__":
    os.umask(0o077)
    for rev in REVISIONS.values():
        folder = ROOT / rev
        folder.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            path = folder / name
            if not path.exists():
                url = f"https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/{rev}/data/2023-24/{name}"
                with urlopen(url, timeout=30) as response:
                    data = response.read()
                path.write_bytes(data)
