"""Post-restore quarantine and explicit operator readmission. Requires revision 007."""

import argparse
import secrets
import sys

from axis_core import cache, owner
from axis_core.db import connection


def _count(conn, sql):
    return conn.execute(sql).fetchone()["n"]


def snapshot(conn):
    workspace = conn.execute(
        "SELECT id, agents_suspended, recovery_pending FROM workspace"
    ).fetchone()
    if not workspace:
        raise ValueError("Workspace does not exist")
    return {
        "workspace_id": workspace["id"],
        "pending": workspace["recovery_pending"],
        "agents_suspended": workspace["agents_suspended"],
        "live_tokens": _count(
            conn, "SELECT count(*) AS n FROM agent_token WHERE revoked_at IS NULL"
        ),
        "live_sessions": _count(
            conn, "SELECT count(*) AS n FROM user_session WHERE revoked_at IS NULL"
        ),
        "mcp_contexts": _count(conn, "SELECT count(*) AS n FROM mcp_auth_context"),
        "active_agents": _count(
            conn,
            """SELECT count(*) AS n FROM app_user
               WHERE role IN ('viewer','executor') AND state='active'""",
        ),
    }


def quarantine_db(conn, password):
    workspace = conn.execute("SELECT id FROM workspace FOR UPDATE").fetchone()
    if not workspace:
        raise ValueError("Workspace does not exist")
    wid = workspace["id"]
    conn.execute(
        """UPDATE workspace SET agents_suspended=true, recovery_pending=true, version=version+1,
           access_revision=access_revision+1 WHERE id=%s""",
        (wid,),
    )
    conn.execute(
        """UPDATE app_user SET state='suspended', version=version+1, updated_at=now()
           WHERE workspace_id=%s AND role IN ('viewer','executor') AND state='active'""",
        (wid,),
    )
    conn.execute(
        """UPDATE agent_token SET revoked_at=now(), secret_verifier=NULL
           WHERE workspace_id=%s AND revoked_at IS NULL""",
        (wid,),
    )
    conn.execute("DELETE FROM mcp_auth_context WHERE workspace_id=%s", (wid,))
    owner.reset_credentials(conn, password)
    conn.execute(
        """INSERT INTO audit_event (workspace_id, actor_id, actor_type, action)
           VALUES (%s, NULL, 'system', 'recovery_quarantine')""",
        (wid,),
    )
    return snapshot(conn)


def readmit_db(conn):
    conn.execute("SELECT id FROM workspace FOR UPDATE")
    state = snapshot(conn)
    if (
        not state["pending"]
        or not state["agents_suspended"]
        or state["live_tokens"]
        or state["live_sessions"]
        or state["mcp_contexts"]
        or state["active_agents"]
    ):
        raise ValueError("Quarantine is incomplete")
    conn.execute(
        "UPDATE workspace SET recovery_pending=false WHERE id=%s", (state["workspace_id"],)
    )
    conn.execute(
        """INSERT INTO audit_event (workspace_id, actor_id, actor_type, action)
           VALUES (%s, NULL, 'system', 'recovery_readmitted')""",
        (state["workspace_id"],),
    )
    return state


def quarantine(password):
    with connection(recovery=True) as conn:
        state = quarantine_db(conn, password)
    dropped = cache.drop()
    return state, dropped


def readmit():
    with connection(recovery=True) as conn:
        return readmit_db(conn)


def _print_generation():
    print("Set a new unique AXIS_CACHE_GENERATION for every Core replica and recreate Core.")
    print("suggested_generation=" + secrets.token_hex(8))
    print("Old sessions, tokens, MCP contexts and Axis cache keys must stay unusable.")
    print("Resume only selected agents after the owner signs in and confirms rights.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["quarantine", "readmit"])
    args = parser.parse_args()
    try:
        if args.action == "quarantine":
            password = owner.read_new_password()
            state, dropped = quarantine(password)
            print(
                "Quarantine complete;",
                f"tokens={state['live_tokens']}",
                f"sessions={state['live_sessions']}",
                f"contexts={state['mcp_contexts']}",
                f"cache_keys_dropped={dropped}",
            )
            _print_generation()
        else:
            readmit()
            print(
                "Readmission recorded; agents remain paused until the owner resumes selected ones"
            )
    except ValueError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
