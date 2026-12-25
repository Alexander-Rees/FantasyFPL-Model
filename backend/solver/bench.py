"""Measures the packaged hosted app from outside its CPU and memory limits.

Runs in its own container beside the app. It serves the local signing key, sends the same requests as
the browser, and reads the app's cgroup and processes. Started by scripts/benchmark-optimization.sh.
"""

import base64
import calendar
import glob
import http.client
import http.server
import json
import os
import signal
import socket
import ssl
import statistics
import subprocess
import sys
import threading
import time
import uuid

import fixtures
import fpl_solver

OUT = "/out/results.jsonl"
OWNER = "11111111-1111-4111-8111-111111111111"
JOBS = "/api/v1/me/optimizations"
LIVE, READY = "/actuator/health/liveness", "/actuator/health/readiness"
SIZE, SEED = int(os.environ.get("SIZE", 700)), 1


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def openssl(*args, data=None):
    return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True).stdout


def jwks():
    point = openssl("ec", "-in", "/out/key.pem", "-pubout", "-outform", "DER")[-64:]
    return json.dumps({"keys": [{"kty": "EC", "crv": "P-256", "alg": "ES256", "use": "sig", "kid": "bench",
                                 "x": b64(point[:32]), "y": b64(point[32:])}]}).encode()


def token():
    now = int(time.time())
    claims = {"iss": "https://project.example/auth/v1", "aud": ["authenticated"], "role": "authenticated",
              "sub": OWNER, "iat": now, "exp": now + 3600}
    body = ".".join(b64(json.dumps(part).encode()) for part in ({"alg": "ES256", "kid": "bench"}, claims))
    der = openssl("dgst", "-sha256", "-sign", "/out/key.pem", data=body.encode())
    size = der[3]
    r, s = der[4:4 + size], der[6 + size:]
    return body + "." + b64(b"".join(int.from_bytes(part, "big").to_bytes(32, "big") for part in (r, s)))


def serve():
    body = jwks()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("0.0.0.0", 443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain("/out/cert.pem", "/out/key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


ADDRESS = {}


def address():
    """Look the app up once. A slow lookup in the container network is not the app's latency."""
    if "app" not in ADDRESS:
        ADDRESS["app"] = socket.gethostbyname("app")
    return ADDRESS["app"]


def call(method, path, body=None, key=None, timeout=30):
    headers = {} if path.startswith("/actuator") else {"Authorization": "Bearer " + BEARER}
    if body is not None:
        body, headers["Content-Type"] = json.dumps(body), "application/json"
        headers["Idempotency-Key"] = key or uuid.uuid4().hex
    connection = http.client.HTTPConnection(address(), 10000, timeout=timeout)
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        text = response.read()
        return response.status, json.loads(text) if text else None
    finally:
        connection.close()


def timed(path):
    try:
        address()
    except OSError:
        pass  # Not started yet. The request below fails and is counted.
    started = time.monotonic()
    try:
        status, _ = call("GET", path)
    except (OSError, http.client.HTTPException):
        status = 0
    return time.monotonic() - started, status


class Traffic:
    """One request a second per path, like a platform health check and an open page."""

    def __init__(self, *paths):
        self.stopped, self.samples = threading.Event(), {path: [] for path in paths}
        self.threads = [threading.Thread(target=self.loop, args=(path,)) for path in paths]

    def loop(self, path):
        while not self.stopped.is_set():
            self.samples[path].append(timed(path))
            self.stopped.wait(max(0, 1 - self.samples[path][-1][0]))

    def __enter__(self):
        [thread.start() for thread in self.threads]
        return self

    def __exit__(self, *_):
        self.stopped.set()
        [thread.join() for thread in self.threads]


class Container:
    """Reads the app's own cgroup, so nothing here counts towards its limits."""

    def __init__(self, identifier):
        self.path = glob.glob(f"/cgroup/**/{identifier}", recursive=True)[0]
        self.stopped, self.peak, self.rss = threading.Event(), {}, 0
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def read(self, name):
        with open(f"{self.path}/{name}") as handle:
            return handle.read()

    def fields(self, name):
        return {key: int(amount) for key, amount in (row.split() for row in self.read(name).splitlines())}

    def processes(self):
        found = {}
        for pid in self.read("cgroup.procs").split():
            try:
                with open(f"/proc/{pid}/status") as handle:
                    rows = dict(row.rstrip().split(":\t", 1) for row in handle if ":\t" in row)
                found[int(pid)] = rows["Name"], int(rows["VmHWM"].split()[0]) * 1024, int(rows["VmRSS"].split()[0]) * 1024
            except (OSError, KeyError):
                pass  # It exited while being read.
        return found

    def sample(self):
        while not self.stopped.wait(0.02):
            live = self.processes().values()
            # A child that has not started its program yet still shares the app's pages.
            live = [row for row in live if row[0] in ("api", "python3", "cbc")]
            for name, high, _ in live:
                self.peak[name] = max(self.peak.get(name, 0), high)
            self.rss = max(self.rss, sum(rss for *_, rss in live))
            for name, amount in self.memory().items():
                self.peak[name] = max(self.peak.get(name, 0), amount)

    def memory(self):
        """Charged memory counts file cache the kernel can drop. The working set leaves out idle cache."""
        charged, stat = int(self.read("memory.current")), self.fields("memory.stat")
        return {"charged": charged, "working_set": charged - stat["inactive_file"], "anon": stat["anon"]}

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join()

    def solvers(self):
        return [pid for pid, (name, *_) in self.processes().items() if name in ("python3", "cbc")]


def record(kind, **values):
    row = {"kind": kind, "size": SIZE, **values}
    with open(OUT, "a") as handle:
        handle.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)
    return row


def spread(samples):
    values = sorted(samples)
    if not values:
        return None
    return {"n": len(values), "median": round(statistics.median(values), 3), "max": round(values[-1], 3),
            "p95": round(values[max(0, -(-95 * len(values) // 100) - 1)], 3)}


def traffic(samples):
    return {path: {**spread([taken for taken, _ in rows]), "over_1s": sum(taken > 1 for taken, _ in rows),
                   "over_5s": sum(taken > 5 for taken, _ in rows), "failed": sum(status != 200 for _, status in rows)}
            for path, rows in samples.items() if rows}


def calibrate():
    """CPU seconds for fixed work. Laptop cores differ several times in speed, so every result needs this."""
    started = time.process_time()
    total = 0
    for i in range(3_000_000):
        total += i * i % 7
    return round(time.process_time() - started, 3)


def throttled_speed():
    """The same work under the app's kind of quota, measured by the idle container the script starts."""
    with open("/out/speed") as handle:
        return float(handle.read())


def ready(since):
    while time.time() - since < 300:
        taken, status = timed(READY)
        if status == 200:
            return round(time.time() - since, 2)
        time.sleep(0.1)
    raise SystemExit("The app did not become ready")


def cold(identifier, since, label):
    seconds = ready(float(since))
    time.sleep(3)
    app = Container(identifier)
    record("cold", label=label, seconds=seconds, cpu=round(app.fields("cpu.stat")["usage_usec"] / 1e6, 2), idle=app.memory())


def request(context, **settings):
    return {"mode": "LINEUP", "formation": "AUTO", **settings,
            **{key: context[key] for key in ("season", "gameweek", "predictionVersion", "squadRevision")}}


def submit(context, **settings):
    status, job = call("POST", JOBS, request(context, **settings), timeout=60)
    if status != 202:
        raise SystemExit(f"Submission failed: {status} {job}")
    return job


def follow(job, limit=300, until=("completed", "failed", "cancelled", "expired")):
    deadline = time.monotonic() + limit
    polls = []
    while time.monotonic() < deadline:
        time.sleep(1)
        started = time.monotonic()
        try:
            status, latest = call("GET", f"{JOBS}/{job['jobId']}")
        except (OSError, http.client.HTTPException):
            status, latest = 0, None
        polls.append((time.monotonic() - started, status))
        if status == 200 and latest["status"] in until:
            return latest, polls
    raise SystemExit("The job did not finish")


def moment(text):
    # PostgreSQL trims trailing zeros, which older Python versions cannot parse.
    whole, _, rest = text.partition("+")
    whole, _, fraction = whole.partition(".")
    return calendar.timegm(time.strptime(whole, "%Y-%m-%dT%H:%M:%S")) + float("0." + (fraction or "0"))


def check(job):
    """Legality from first principles, then the same model solved again without any CPU limit."""
    asked, result = job["request"], job["result"]
    settings = {"mode": asked["mode"], "size": SIZE, "seed": SEED, "formation": asked["formation"]}
    if asked["mode"] == "TRANSFERS":
        settings.update(transfers=asked["maxTransfers"], bank=asked["bankTenths"])
    if asked["mode"] == "NEW_SQUAD":
        settings.update(budget=asked["budgetTenths"])
    data = fixtures.request(**settings)
    players = {p["id"]: p for p in data["players"]}
    xi, everyone = [p["id"] for p in result["startingXi"]], [p["id"] for p in result["startingXi"] + result["bench"]]
    roles = [sum(players[i]["position"] == role for i in xi) for role in ("GK", "DEF", "MID", "FWD")]
    clubs = [players[i]["club"] for i in everyone]
    legal = (len(set(xi)) == 11 and len(set(everyone)) == 15 and "-".join(map(str, roles[1:])) == result["formation"]
             and roles[0] == 1 and asked["formation"] in ("AUTO", result["formation"])
             and max(map(clubs.count, clubs)) <= 3
             and all(sum(players[i]["position"] == role for i in everyone) == count for role, count in fixtures.SQUAD.items())
             and len(set(everyone) - set(data["squad"])) <= data.get("maxTransfers", 15)
             and sum(players[i]["price"] for i in everyone) <= data.get("budget", 10 ** 6))
    points = sum(players[i]["points"] for i in xi) + players[result["captainId"]]["points"]
    os.chdir("/tmp")
    answer = fpl_solver.solve(fpl_solver.read_request(data))
    best = sum(players[i]["points"] for i in answer["startingXi"]) + players[answer["captain"]]["points"]
    return bool(legal and abs(points - best) < 0.01 and abs(points - result["predictedPoints"]) < 0.01)


CASES = [
    {"mode": "LINEUP"},
    {"mode": "TRANSFERS", "maxTransfers": 1, "bankTenths": 15},
    {"mode": "TRANSFERS", "maxTransfers": 2, "bankTenths": 0},
    {"mode": "NEW_SQUAD", "budgetTenths": 1000},
    {"mode": "TRANSFERS", "maxTransfers": 5, "bankTenths": 30},
    {"mode": "NEW_SQUAD", "budgetTenths": 850},
    {"mode": "TRANSFERS", "maxTransfers": 15, "bankTenths": 15},
    {"mode": "NEW_SQUAD", "budgetTenths": 1000, "formation": "5-4-1"},
    {"mode": "TRANSFERS", "maxTransfers": 3, "bankTenths": 5, "formation": "4-4-2"},
    {"mode": "NEW_SQUAD", "budgetTenths": 760},
    {"mode": "TRANSFERS", "maxTransfers": 1, "bankTenths": 100},
    {"mode": "NEW_SQUAD", "budgetTenths": 925, "formation": "3-4-3"},
    {"mode": "TRANSFERS", "maxTransfers": 2, "bankTenths": 45},
]


def warm(identifier):
    first, status = timed("/api/v1/me/squad")
    record("first_read", seconds=round(first, 3), status=status)
    _, context = call("GET", JOBS)
    with Traffic(LIVE, READY, JOBS) as idle:
        time.sleep(10)
    record("idle", traffic=traffic(idle.samples))
    everything, solves, waits, right = {LIVE: [], READY: [], "poll": []}, [], [], 0
    with Container(identifier) as app:
        for case in CASES:
            job_speed = throttled_speed()
            before, started = app.fields("cpu.stat"), time.monotonic()
            with Traffic(LIVE, READY) as load:
                job, polls = follow(submit(context, **case))
                waited = time.monotonic() - started
            used = app.fields("cpu.stat")["usage_usec"] - before["usage_usec"]
            if job["status"] != "completed":
                raise SystemExit(f"Job {job['status']}: {job['errorCode']}")
            solved, correct = moment(job["finishedAt"]) - moment(job["startedAt"]), check(job)
            for path, rows in {**load.samples, "poll": polls}.items():
                everything[path] += rows
            right += correct
            if case["mode"] != "LINEUP":
                solves.append(solved)
                waits.append(waited)
            record("run", case=case, solve=round(solved, 2), end_to_end=round(waited, 2), cpu=round(used / 1e6, 2),
                   correct=correct,
                   points=job["result"]["predictedPoints"], calibration=job_speed)
    record("warm", runs=len(waits), calibration=throttled_speed(), solve=spread(solves), end_to_end=spread(waits), correct=f"{right}/{len(CASES)}",
           traffic=traffic(everything), peak=app.peak, peak_rss_sum=app.rss,
           memory_events=app.fields("memory.events"), memory_max=app.read("memory.max").strip(), cpu_max=app.read("cpu.max").strip())


HARD = {"mode": "TRANSFERS", "maxTransfers": 5, "bankTenths": 30}


def solving(app):
    """Return once a solver process is really running."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if app.solvers():
            time.sleep(0.5)
            if app.solvers():
                return
        time.sleep(0.05)
    raise SystemExit("No solver process appeared")


def cancel(identifier):
    app = Container(identifier)
    _, context = call("GET", JOBS)
    job = submit(context, **HARD)
    solving(app)
    started = time.monotonic()
    status, latest = call("POST", f"{JOBS}/{job['jobId']}/cancel")
    answered = time.monotonic() - started
    while app.solvers():
        time.sleep(0.02)
        if time.monotonic() - started > 30:
            raise SystemExit("The solver survived cancellation")
    record("cancel", status=latest["status"], answered=round(answered, 2), solver_gone=round(time.monotonic() - started, 2))
    job = submit(context, **HARD)
    solving(app)
    for pid in app.solvers():
        os.kill(pid, signal.SIGKILL)
    latest, _ = follow(job)
    record("solver_killed", status=latest["status"], attempts=latest["attempts"], correct=check(latest),
           zombies=len(app.solvers()))


def begin(identifier):
    _, context = call("GET", JOBS)
    job = submit(context, **HARD)
    solving(Container(identifier))
    with open("/out/job.json", "w") as handle:
        json.dump(job, handle)


def recover(label, killed, since):
    """After an interruption: readiness, then the same job without a new submission."""
    with open("/out/job.json") as handle:
        job = json.load(handle)
    seconds = ready(float(since))
    latest, _ = follow(job)
    record("recovery", label=label, ready=seconds, interrupted_to_result=round(time.time() - float(killed), 1),
           status=latest["status"], attempts=latest["attempts"], correct=check(latest))


if __name__ == "__main__":
    command, *arguments = sys.argv[1:]
    if command == "serve":
        serve()
    elif command == "speed":
        while True:
            speed = calibrate()
            with open("/out/speed.new", "w") as handle:
                handle.write(str(speed))
            os.replace("/out/speed.new", "/out/speed")
            time.sleep(1)
    elif command == "token":
        print(token())
    else:
        BEARER = token()
        {"cold": cold, "warm": warm, "cancel": cancel, "begin": begin, "recover": recover}[command](*arguments)
