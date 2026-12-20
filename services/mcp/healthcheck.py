import ssl
import urllib.request

context = ssl.create_default_context(cafile="/run/axis/ca.crt")
with urllib.request.urlopen("https://mcp:8444/live", context=context, timeout=3) as response:
    if response.status != 200:
        raise SystemExit(1)
