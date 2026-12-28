"""Share the live console and vendored terminal with the Linux 386 port."""
import base64
from pathlib import Path
import re

assets = Path("compat/assets")
assets.mkdir(exist_ok=True)
live = Path("src/live.blood").read_text(encoding="utf8")
vendor = Path("src/xterm.blood").read_text(encoding="utf8")
for name, filename in (("LIVE_JS", "live.js"), ("TERMINAL_HTML", "shell.html")):
    value = re.search(name + r': str = r##"(.*?)"##', live, re.S)[1]
    (assets / filename).write_bytes(value.encode())
for ext in ("js", "css"):
    value = re.search("XTERM_" + ext.upper() + r': str = "([^"]+)"', vendor)[1]
    (assets / ("xterm." + ext)).write_bytes(base64.b64decode(value, validate=True))
