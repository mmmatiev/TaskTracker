"""Owner bootstrap and emergency reset. Passwords are read from the terminal."""

import argparse
import getpass
import hashlib
import hmac
import secrets
import threading
import uuid

from axis_core.db import audit, connection

SCRYPT_LIMIT = threading.BoundedSemaphore(2)


def scrypt(password, salt):
    with SCRYPT_LIMIT:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024 * 1024
        )


def password_hash(password):
    if len(password) < 12 or len(password) > 1024 or "\x00" in password:
        raise ValueError("Password must contain 12–1024 characters")
    salt = secrets.token_bytes(16)
    digest = scrypt(password, salt)
    return f"scrypt$32768$8$3${salt.hex()}${digest.hex()}"


def password_matches(password, verifier):
    try:
        algorithm, n, r, p, salt, digest = verifier.split("$")
        if algorithm != "scrypt" or (int(n), int(r), int(p)) != (32768, 8, 3):
            return False
        actual = scrypt(password, bytes.fromhex(salt))
        return hmac.compare_digest(actual.hex(), digest)
    except (ValueError, TypeError):
        return False


def initialize(login, password):
    login = login.strip().lower()
    if not login or len(login) > 256 or "\x00" in login:
        raise ValueError("Login is required")
    verifier = password_hash(password)
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM workspace LIMIT 1")
            if cur.fetchone():
                return False
            workspace, owner = uuid.uuid4(), uuid.uuid4()
            cur.execute("INSERT INTO workspace (id,owner_id) VALUES (%s,%s)", (workspace, owner))
            cur.execute(
                "INSERT INTO app_user (id,workspace_id,display_name,role,state) VALUES (%s,%s,%s,'owner','active')",
                (owner, workspace, login),
            )
            cur.execute(
                "INSERT INTO owner_credential (user_id,workspace_id,login,password_verifier) VALUES (%s,%s,%s,%s)",
                (owner, workspace, login, verifier),
            )
            cur.execute(
                "INSERT INTO user_settings (user_id,workspace_id,timezone,week_start) VALUES (%s,%s,'UTC',1)",
                (owner, workspace),
            )
            audit(conn, owner, "owner_initialized")
            return True


def read_new_password():
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise ValueError("Passwords do not match")
    return password


def reset_credentials(conn, password):
    verifier = password_hash(password)
    row = conn.execute("SELECT user_id FROM owner_credential FOR UPDATE").fetchone()
    if not row:
        raise ValueError("Owner does not exist")
    owner = row["user_id"]
    conn.execute(
        "UPDATE owner_credential SET password_verifier=%s, changed_at=now() WHERE user_id=%s",
        (verifier, owner),
    )
    conn.execute(
        "UPDATE user_session SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",
        (owner,),
    )
    audit(conn, owner, "owner_password_recovered")
    return owner


def reset(password):
    with connection() as conn:
        reset_credentials(conn, password)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "reset"])
    parser.add_argument("login", nargs="?")
    args = parser.parse_args()
    if args.action == "init" and not args.login:
        parser.error("init requires a login")
    try:
        password = read_new_password()
    except ValueError as error:
        parser.error(str(error))
    if args.action == "init":
        print(
            "Owner created"
            if initialize(args.login, password)
            else "Owner already exists; unchanged"
        )
    else:
        reset(password)
        print("Password reset; previous sessions revoked")


if __name__ == "__main__":
    main()
