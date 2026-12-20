"""Owner session checks for an isolated rehearsal database."""

import secrets


def exercise(call, db, compose):
    first_password = secrets.token_urlsafe(24)
    next_password = secrets.token_urlsafe(24)
    reset_password = secrets.token_urlsafe(24)

    def cli(action, password, login=None):
        args = ["run", "--rm", "--no-deps", "-T", "core", "python", "-m", "axis_core.owner", action]
        if login:
            args.append(login)
        return compose(*args, stdin=f"{password}\n{password}\n")

    assert "Owner created" in cli("init", first_password, "owner")
    assert "Owner already exists" in cli("init", next_password, "owner")
    assert db("SELECT count(*) FROM app_user WHERE role='owner'") == "1"
    credentials = {"login": "owner", "password": first_password}
    call("POST", "/session", 403, body=credentials, origin="https://attacker.invalid")
    call("POST", "/session", 401, body={"login": "owner", "password": next_password})
    call("POST", "/session", 401, body={"login": "unknown", "password": first_password})
    data, headers = call("POST", "/session", body=credentials)
    header = headers["set-cookie"]
    assert all(v in header.lower() for v in ("secure", "httponly", "samesite=strict", "path=/"))
    assert "domain=" not in header.lower()
    cookie = header.split(";", 1)[0]
    csrf = data["csrf_token"]
    reread, _ = call("GET", "/session", cookie=cookie)
    assert reread["csrf_token"] == csrf
    call("DELETE", "/session", 403, cookie=cookie)
    call("DELETE", "/session", 403, cookie=cookie, csrf=csrf, origin="https://attacker.invalid")
    call(
        "POST",
        "/session/password",
        401,
        cookie=cookie,
        csrf=csrf,
        body={"current_password": "incorrect-password", "new_password": next_password},
    )
    data2, headers2 = call("POST", "/session", body=credentials)
    cookie2 = headers2["set-cookie"].split(";", 1)[0]
    assert data2["csrf_token"] != csrf
    call(
        "POST",
        "/session/password",
        cookie=cookie,
        csrf=csrf,
        body={"current_password": first_password, "new_password": next_password},
    )
    call("GET", "/session", 401, cookie=cookie)
    call("GET", "/session", 401, cookie=cookie2)
    call("POST", "/session", 401, body=credentials)
    data, headers = call("POST", "/session", body={"login": "owner", "password": next_password})
    cookie = headers["set-cookie"].split(";", 1)[0]
    assert "Password reset" in cli("reset", reset_password)
    call("GET", "/session", 401, cookie=cookie)
    call("POST", "/session", 401, body={"login": "owner", "password": next_password})
    data, headers = call("POST", "/session", body={"login": "owner", "password": reset_password})
    cookie = headers["set-cookie"].split(";", 1)[0]
    db("""UPDATE user_session SET created_at=now()-interval '3 hours',
          last_seen_at=now()-interval '3 hours', expires_at=now()+interval '20 hours'
          WHERE id=(SELECT id FROM user_session ORDER BY created_at DESC LIMIT 1)""")
    call("GET", "/session", 401, cookie=cookie)
    data, headers = call("POST", "/session", body={"login": "owner", "password": reset_password})
    cookie = headers["set-cookie"].split(";", 1)[0]
    csrf = data["csrf_token"]
    call("DELETE", "/session", cookie=cookie, csrf=csrf)
    call("DELETE", "/session", cookie=cookie)
    call("GET", "/session", 401, cookie=cookie)
    data, headers = call("POST", "/session", body={"login": "owner", "password": reset_password})
    cookie = headers["set-cookie"].split(";", 1)[0]
    db("""UPDATE user_session SET created_at=now()-interval '25 hours',
          last_seen_at=now()-interval '1 hour', expires_at=now()-interval '1 hour'
          WHERE id=(SELECT id FROM user_session ORDER BY created_at DESC LIMIT 1)""")
    call("GET", "/session", 401, cookie=cookie)
    data, headers = call("POST", "/session", body={"login": "owner", "password": reset_password})
    cookie = headers["set-cookie"].split(";", 1)[0]
    assert db("SELECT count(*) FROM audit_event WHERE action='owner_password_recovered'") == "1"
    for _ in range(10):
        call("POST", "/session", 401, body={"login": "limited", "password": first_password})
    call("POST", "/session", 429, body={"login": "limited", "password": first_password})
    print("Owner session and recovery checks OK")
    return cookie, data["csrf_token"], data
