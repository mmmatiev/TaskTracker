"""Assemble the dependency-free local preview. Run with python3 prototype/build.py."""
from pathlib import Path
base = Path(__file__).parent
def read(name):
    return (base / name).read_text(encoding="utf-8")
css = "\n".join(read(n + ".css") for n in ("tokens", "shell", "calendar", "agents", "editor", "design", "projects", "workspace"))
js = "\n;\n".join(read(n + ".js") for n in ("icons", "appearance", "shell", "workspace", "lists", "calendar", "agents", "editor")) + "\nstartWorkspace();"
assert "</script" not in js.lower()
html = read("shell.html").replace("/*CSS*/", css).replace("/*JS*/", js)
(base / "index.html").write_text(html, encoding="utf-8")
(base / "catalog.html").write_text(html.replace("<body>", "<body data-catalog>"), encoding="utf-8")
