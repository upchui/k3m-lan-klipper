"""Before Moonraker starts, see entrypoint.sh: the data folder of the printer that is there. Prints it.

Each model has one of its own, see docker/klipper/model.py, with a database, a config folder, print files
and logs. So Mainsail has the name, the settings, the history and the files of this printer, and nothing
of another one. When a printer of the other model answers, k3m_printer.py ends Moonraker, Docker starts
it again, and then this gives it the other folder.

Two things belong to the server and not to a printer, and are the same for both: who may log in, with
the key for slicers, and the owner's settings for Moonraker. Otherwise a server with a login would be
open to everybody after a swap of the printer.
"""
import contextlib
import os
import pathlib
import sqlite3
import sys

DATA = pathlib.Path("/opt/printer_data")
MODEL = DATA / "run/printer-model"      # from docker/klipper/model.py
MODELS = {"K3M": DATA, "K3MV2": DATA / "K3MV2"}
USED = DATA / "database/in-use"         # the model that Moonraker has run for last
USERS = "authorized_users"
CUSTOM = "config/moonraker-custom.conf"


def read(path):
    """The model in this file. Without one it is the one that this project was made for."""
    with contextlib.suppress(OSError, IndexError):
        name = path.read_text().split()[0]
        if name in MODELS:
            return name
    return "K3M"


def replace(path, text):
    new = path.with_name(path.name + ".new")
    new.write_text(text)
    new.replace(path)


def copy_users(old, new):
    """Makes the logins of the database "new" those of "old". There is none yet if it is a new model."""
    first = not new.exists()
    target = new.with_name(new.name + ".new") if first else new
    if first:
        target.unlink(missing_ok=True)
    with contextlib.closing(sqlite3.connect(old)) as source, contextlib.closing(sqlite3.connect(target)) as here:
        if first:       # Moonraker knows its own database best, so all but the logins is taken out of a copy
            source.backup(here)
            tables = [name for name, in here.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            with here:
                for table in set(tables) - {USERS, "table_registry", "namespace_store"}:
                    here.execute('DELETE FROM "%s"' % table)
                here.execute("DELETE FROM namespace_store WHERE namespace != 'database'")
            here.execute("VACUUM")
            here.execute("PRAGMA journal_mode = DELETE")
        else:
            columns, others = ([row[1] for row in db.execute("PRAGMA table_info(%s)" % USERS)] for db in (source, here))
            if columns != others:   # not yet used since an update of Moonraker
                raise ValueError("the logins are stored in another way there")
            users = source.execute("SELECT * FROM " + USERS).fetchall()
            with here:
                here.execute("DELETE FROM " + USERS)
                here.executemany("INSERT INTO %s VALUES (%s)" % (USERS, ", ".join("?" * len(columns))), users)
    if first:
        os.replace(target, new)


def main():
    model, last = read(MODEL), read(USED)
    data = MODELS[model]
    for name in "config", "gcodes", "logs", "database":
        (data / name).mkdir(parents=True, exist_ok=True)
    if not (DATA / CUSTOM).exists():
        replace(DATA / CUSTOM, "# Your own Moonraker settings\n")
    if data != DATA and not os.path.lexists(data / CUSTOM):
        (data / CUSTOM).symlink_to(os.path.relpath(DATA / CUSTOM, (data / CUSTOM).parent))
    old, new = (MODELS[name] / "database/moonraker-sql.db" for name in (last, model))
    if last != model and old.exists():
        try:
            copy_users(old, new)
        except (OSError, ValueError, sqlite3.Error) as error:
            print("the logins stay as they were for this printer: %s" % error, file=sys.stderr)
    replace(USED, model + "\n")
    print(data)


if __name__ == "__main__":
    main()
