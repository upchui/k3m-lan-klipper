"""Brings the owner's config up to date when the image has a newer default: config_update.py

The files in the config folder belong to the owner: their changes, and what SAVE_CONFIG writes.
So nothing is replaced. What is different between the old default and the new one is put into the
owner's file, as "git merge" would do it. For that the default that a file comes from is kept in
.default-config in the config folder. Servers from before there was that folder have one of those in
/opt/earlier-config, the one that is most like their file.

If the owner has changed the same lines as the update, all files stay as they are: one of them
alone may need something from another. The banner in Mainsail then says which lines it is about.
The old files are kept in config-before-update-<time>.

Called by model.py before Klipper starts, for the config of the printer's model.
"""
import difflib
import json
import os
import pathlib
import re
import shutil
import sys
import time

CONFIG = pathlib.Path("/opt/printer_data/config")
DEFAULT = pathlib.Path("/opt/default-config")
EARLIER = pathlib.Path("/opt/earlier-config")
PROBLEM = pathlib.Path("/opt/printer_data/run/config-update.json")     # for k3m_updates.py
SAVED = "#*# <---------------------- SAVE_CONFIG ---------------------->"


def split(text):
    """Lines of the config, and what SAVE_CONFIG has written below it: that is the owner's alone."""
    text = text.replace("\r\n", "\n")
    at = text.find("\n" + SAVED)
    head, saved = (text, "") if at < 0 else (text[:at + 1], text[at + 1:])
    return head.rstrip("\n").split("\n"), saved


def changes(old, new):
    return [(start, end, new[a:b]) for kind, start, end, a, b
            in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if kind != "equal"]


def distance(old, new):
    return sum(end - start + len(lines) for start, end, lines in changes(old, new))


def merge(base, mine, new):
    """The lines with both changes, and the lines of the new default that do not go together
    with the owner's."""
    own, conflicts = changes(base, mine), []
    todo = list(own)
    for change in changes(base, new):
        start, end, lines = change
        if change in own:
            continue
        for a, b, _ in own:
            # Two that put something at the same place do not go together either: which is first?
            if (start < b and a < end) or start == a:
                conflicts += lines or base[start:end]
                break
        else:
            todo.append(change)
    merged, at = [], 0
    for start, end, lines in sorted(todo, key=lambda change: change[:2]):
        merged += base[at:start] + lines
        at = end
    return merged + base[at:], conflicts


def twice(lines):
    names = [m[1].strip() for m in (re.match(r"\[([^\]]+)\]", line) for line in lines) if m]
    return {name for name in names if names.count(name) > 1}


def replace(path, text):
    path = path.resolve()
    new = path.with_name(path.name + ".new")
    with open(new, "w", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    shutil.copymode(path, new)
    os.replace(new, path)


def read(path):
    with open(path, newline="") as f:
        return f.read()


def update(config=CONFIG, default=DEFAULT, earlier=EARLIER):
    """{file: its new text}, {file: lines that do not fit}"""
    texts, conflicts, origin = {}, {}, config / ".default-config"
    for path in sorted(default.glob("*.cfg")):
        name, new_text = path.name, read(path)
        known = [origin / name] if (origin / name).exists() else sorted(earlier.glob("*/" + name))
        if (origin / name).exists() and read(origin / name) == new_text:
            continue
        text = read(config / name)
        (mine, saved), new = split(text), split(new_text)[0]
        # The new default is among them: the owner may have put the new parts in by hand
        bases = [new] + [split(read(old))[0] for old in known]
        base = min(bases, key=lambda lines: distance(lines, mine))
        merged, wrong = merge(base, mine, new)
        wrong += ["[%s]" % section for section in sorted(twice(merged) - twice(mine))]
        if wrong:
            conflicts[name] = [line.strip() for line in wrong if line.strip()][:5]
        elif merged != mine:
            result = "\n".join(merged) + "\n" + ("\n" + saved if saved else "")
            texts[name] = result.replace("\n", "\r\n") if "\r\n" in text else result
    return texts, conflicts


def main(config=CONFIG, default=DEFAULT, earlier=EARLIER):
    texts, conflicts = update(config, default, earlier)
    place = "" if config == CONFIG else config.name + "/"     # as Mainsail shows it
    if conflicts:
        print("config: the new default does not fit to your changes, nothing changed:", conflicts, file=sys.stderr)
        PROBLEM.write_text(json.dumps({place + name: lines for name, lines in conflicts.items()}))
        return
    if texts:
        kept = config / time.strftime("config-before-update-%Y%m%d_%H%M%S")
        kept.mkdir()
        for name in texts:
            shutil.copy2(config / name, kept / name)
        for name, text in texts.items():
            replace(config / name, text)
        print("config: updated %s, the old files are in %s" % (", ".join(texts), kept.name))
    origin = config / ".default-config"
    origin.mkdir(exist_ok=True)
    for path in default.glob("*.cfg"):
        if not (origin / path.name).exists() or read(origin / path.name) != read(path):
            shutil.copyfile(path, origin / (path.name + ".new"))
            os.replace(origin / (path.name + ".new"), origin / path.name)
    PROBLEM.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
