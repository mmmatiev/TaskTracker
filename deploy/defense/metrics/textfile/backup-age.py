#!/usr/bin/env python3
"""Print axis_backup_age_seconds from a unix timestamp. Does not read a backup store."""

import sys
import time

if len(sys.argv) != 2:
    sys.exit("usage: backup-age.py UNIX_TIMESTAMP")
stamp = int(sys.argv[1])
age = max(0, int(time.time()) - stamp)
print("# HELP axis_backup_age_seconds Age of the newest backup marker, seconds.")
print("# TYPE axis_backup_age_seconds gauge")
print(f"axis_backup_age_seconds {age}")
