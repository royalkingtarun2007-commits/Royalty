"""
env_loader.py - loads keys from a .env file in this folder into os.environ.

Imported automatically by router.py and the tools. Values already set in the
terminal win over the file. Lines look like:  NAME=value  (# starts a comment).
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def load_env(filename=".env"):
    path = os.path.join(HERE, filename)
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            name, value = name.strip(), value.strip().strip('"').strip("'")
            if value and name not in os.environ:
                os.environ[name] = value


load_env()