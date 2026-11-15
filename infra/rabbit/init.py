#!/usr/bin/python3
"""Write boot definitions with salted password hashes and start RabbitMQ."""

import base64
import hashlib
import json
import os
import pwd
import tempfile
from pathlib import Path
from shutil import which
import sys

os.umask(0o077)
vhost = "tracker"
permissions = {
    "setup": (r"^task\.(completed|history\.ready)$",) * 3,
    "api": ("^$", r"^task\.completed$", r"^task\.history\.ready$"),
    "worker": ("^$", r"^task\.history\.ready$", r"^task\.completed$"),
}
definitions = {"vhosts": [{"name": vhost}], "users": [], "permissions": []}
for role, (configure, write, read) in permissions.items():
    username = f"tracker_{role}"
    salt = os.urandom(4)
    password = os.environ.pop(f"MQ_{role.upper()}_PASSWORD").encode()
    digest = hashlib.sha256(salt + password).digest()
    definitions["users"].append({
        "name": username,
        "password_hash": base64.b64encode(salt + digest).decode(),
        "hashing_algorithm": "rabbit_password_hashing_sha256",
        "tags": [],
    })
    definitions["permissions"].append({
        "user": username, "vhost": vhost, "configure": configure, "write": write, "read": read,
    })

config = Path("/tmp/tracker-definitions.json")
account = pwd.getpwnam("rabbitmq")
with tempfile.NamedTemporaryFile(dir=config.parent, mode="w", delete=False) as temporary:
    json.dump(definitions, temporary)
    os.fchown(temporary.fileno(), account.pw_uid, account.pw_gid)
os.replace(temporary.name, config)
cookie = Path("/var/lib/rabbitmq/.erlang.cookie")
secret = os.environ.pop("MQ_COOKIE")
if cookie.exists():
    if cookie.read_text().strip() != secret:
        sys.exit("RabbitMQ cookie differs from the stored value")
else:
    cookie.write_text(secret)
    cookie.chmod(0o400)
    os.chown(cookie, account.pw_uid, account.pw_gid)
entrypoint = which("docker-entrypoint.sh")
os.execv(entrypoint, [entrypoint, *sys.argv[1:]])
