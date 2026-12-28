"""Full rehearsal on a fresh isolated Compose project. Never target the daily stack."""

import os
import access
import agent_flow
import review_flow
import projects
import planning
import recovery
import secrets
import subprocess
import tasks
from smoke import HTTPS_PORT, compose, execute, readiness, require, routes, smoke

PROJECT = "axis-test-" + secrets.token_hex(5)


def db(sql):
    return execute(
        "postgres",
        "psql",
        "-XAt",
        "-U",
        "axis_admin",
        "-d",
        "axis",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        sql,
    ).strip()


def migrate(*args):
    compose("run", "--rm", "--no-deps", "core", "alembic", *args, capture=False)


def exercise():
    subprocess.run(["./start.sh"], check=True)
    subprocess.run(
        ["../tests/schema.sh", "../services/core/migrations/001_initial.sql"], check=True
    )
    recovery.exercise()
    # This project has just been created for this test with a random name and new volumes.
    compose("stop", "core")
    migrate("downgrade", "base")
    require(db("SELECT to_regclass('public.workspace') IS NULL") == "t", "Downgrade failed")
    migrate("upgrade", "head")
    print("Alembic 009 → base → 009 OK")
    compose("up", "-d", "--wait", "--no-deps", "core")
    readiness()
    cookie, csrf, session = access.exercise(db)
    projects.exercise(db, cookie, csrf, session)
    planning.exercise(cookie, csrf, session)
    tasks.exercise(db, cookie, csrf, session)
    send = agent_flow.owner(cookie, csrf)
    agent_flow.handshake(send)
    agent_flow.personal_move(send)
    agent_flow.client(agent_flow.reads(send))
    agent_flow.assignments(send)
    agent_flow.project_work(send)
    agent_flow.delegation(send)
    agent_flow.lanes(send, session["user_id"])

    review_flow.exercise(send, session["user_id"])
    review_flow.calendar_flow(send, session["user_id"])
    review_flow.handoff(send, session["user_id"])
    review_flow.today_flow(send, session["user_id"])
    review_flow.overdue_flow(send, session["user_id"])
    for profile in ("daily", "defense", "local"):
        os.environ["AXIS_PROFILE"] = profile
        compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "60", "core")
        routes(profile)
        if profile == "daily":
            agent_flow.daily_limits(send)
        print("Profile OK", profile)

    agent_flow.reset_history(send, cookie)
    for name in ("postgres", "redis", "rabbitmq"):
        print("Stop / restore", name)
        try:
            compose("stop", name)
            readiness(failed=name)
        finally:
            compose("start", name)
        readiness()
    # Check the consumer has really reconnected, independently of Core's health.
    execute(
        "worker",
        "python",
        "-c",
        """
import socket, time
for _ in range(45):
    with socket.create_connection(('127.0.0.1',8765), 3) as sock:
        if sock.recv(2) == b'OK':
            break
    time.sleep(1)
else:
    raise RuntimeError('Worker did not reconnect')
""",
    )
    print("Worker reconnected")
    marker = secrets.token_hex(16)
    db(f"CREATE TABLE stage2_marker (value text); INSERT INTO stage2_marker VALUES ('{marker}')")
    compose("down")
    compose("up", "-d", "--wait", "--wait-timeout", "150")
    require(db("SELECT value FROM stage2_marker") == marker, "Volume persistence failed")
    db("DROP TABLE stage2_marker")
    print("Volume persistence OK")
    smoke()


if __name__ == "__main__":
    require(1 <= HTTPS_PORT <= 65535, "Invalid local rehearsal port")
    os.environ.update(
        COMPOSE_PROJECT_NAME=PROJECT,
        AXIS_PROFILE="local",
        AXIS_ORIGIN="https://localhost" + (f":{HTTPS_PORT}" if HTTPS_PORT != 443 else ""),
        COMPOSE_FILE=os.pathsep.join(("compose.yaml", "compose.rehearse.yaml")),
    )
    print("Synthetic project", PROJECT, flush=True)
    require(not compose("ps", "-aq").strip(), "Unexpected existing containers")
    for kind in ("volume", "network"):
        found = subprocess.check_output(
            ["docker", kind, "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"]
        )
        require(not found.strip(), f"Unexpected existing {kind}")
    try:
        exercise()
    finally:
        # Only the randomly named rehearsal project and its own temporary volumes.
        compose("down", "--volumes")
    print("Rehearsal OK", PROJECT)
