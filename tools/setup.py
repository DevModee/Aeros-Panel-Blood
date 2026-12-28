"""Provision a private operator directory once. Only the verifier is stored."""
import getpass
import hashlib
import os
import pathlib
import secrets
import sys

if len(sys.argv) != 2:
    sys.exit("Usage: python3 tools/setup.py /absolute/path")
root = pathlib.Path(sys.argv[1])
if not root.is_absolute() or root.exists():
    sys.exit("Choose a new absolute directory")
password = getpass.getpass("New admin password: ")
if not 12 <= len(password.encode()) <= 512 or password != getpass.getpass("Repeat: "):
    sys.exit("Passwords must match and be 12 to 512 bytes")
os.umask(0o077)
root.mkdir(mode=0o700)
for sub in ("apps", "archives", "units", "config/rc/init.d", "config/rc/runlevels/default", "domains", "runtime", "fallback"):
    (root / sub).mkdir(parents=True)
salt = secrets.token_hex(16)
key = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1, dklen=64)
(root / "admin").write_text(f"admin:{salt}:{key.hex()}\n")
