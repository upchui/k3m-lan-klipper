"""The login of the printer, if its owner has saved it on the page "Setup".

It is in plain text, as its owner has decided, next to the key of the tunnel: in the volume "run", which
Mainsail does not show. It leaves this container only to log in, and never goes to a browser or into a log.
"""
import json
import pathlib

LOGIN = pathlib.Path("/opt/printer_data/run/printer-login.json")
NAMES = "host", "port", "user", "password"


def replace(path, text, mode=0o644):
    """Nobody ever reads half of it, or before it has its rights."""
    new = path.with_name(path.name + ".new")
    new.unlink(missing_ok=True)
    new.touch(mode)
    new.write_text(text)
    new.replace(path)


def load():
    try:
        login = json.loads(LOGIN.read_text())
        return {name: login[name] for name in NAMES}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def store(host, port, user, password):
    replace(LOGIN, json.dumps(dict(zip(NAMES, (host, port, user, password)))), 0o600)


def forget():
    LOGIN.unlink(missing_ok=True)


def show():
    """What a browser may know."""
    login = load()
    return login and {name: login[name] for name in ("host", "port", "user")}


def password_for(host, port, user):
    """Only for the same printer. Another address must not get the password of this one."""
    login = load()
    return login["password"] if login and (login["host"], login["port"], login["user"]) == (host, port, user) else ""
