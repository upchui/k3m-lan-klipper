"""The updates that somebody has started with a click, in Mainsail or on the page "Setup".

Uses the saved login, and the steps of a Job, see __main__.py. At its beginning nothing may print and no heater
may be on. Until its end no print starts, see ../no-print-during-update.patch, and no other job.

The order: the tunnel app, then Rinkhals, then Anycubic's firmware. The packages are loaded and checked on this server
first. On the printer, package.sh installs one without any help, so a lost connection does no harm. What this
program has to remember is in a file. After its own restart it goes on from there.
"""
import asyncio
import contextlib
import json
import pathlib
import time

import access
import packages
import reconnect
from ssh import SetupError

LOCK = pathlib.Path("/run/k3m/updating")
MEMORY = pathlib.Path("/opt/printer_data/run/update-job.json")
PARTS = "app", "rinkhals", "firmware"      # what can be updated, in this order
IDLE = "", "standby", "complete", "cancelled", "error"      # as in __main__.py
WORK = "/useremain/.k3m-update"
# Unpacked, both packages need three to five times their size on the way. The rest is what has to stay free
SPACE_KB, TIMES = 500000, 5
# While the printer restarts, or somebody has pulled its cable
NO_ANSWER = "unreachable", "refused", "ssh", "timeout", "script", "no_rinkhals"
PATIENCE = 1200     # seconds without any answer
RESTART = 900       # until SSH is back
# After an error the tunnel is opened again if it was open, but not after these: GoKlipper is at work, or
# nobody knows how the printer is
LEAVE = ("package_printing", "package_heating", "package_incomplete", "package_block", "package_power",
         "package_no_goklipper", "no_goklipper", "lost", "no_return", "hostkey", "password")


@contextlib.contextmanager
def no_print():
    LOCK.touch()
    try:
        yield
    finally:
        LOCK.unlink(missing_ok=True)


def keep(job):
    access.replace(MEMORY, json.dumps({"id": job.id, "options": job.options, "memory": job.memory, "steps": job.steps}))


def interrupted():
    """The job that this program did not finish before it was ended."""
    try:
        return json.loads(MEMORY.read_text())
    except (OSError, ValueError):
        return None


def klipper_heats():
    line = reconnect.Klipper()
    try:
        status = line.call("objects/query", objects={"extruder": ["target"], "heater_bed": ["target"]})["status"]
        return any(heater.get("target") for heater in status.values())
    finally:
        line.socket.close()


async def idle(job, klipper_state):
    """Asks whoever has the printer: Klipper through the tunnel, or GoKlipper."""
    state = await asyncio.to_thread(klipper_state)
    if state["printing"] or job.info.get("print_state", "") not in IDLE:
        raise SetupError("printing")
    if job.info["tunnel"] == "started":
        # Not ready: then it has switched the heaters off
        heats = state["state"] == "ready" and await asyncio.to_thread(klipper_heats)
    elif not job.info.get("print_state"):
        raise SetupError("no_goklipper")
    else:
        heats = job.info.get("heating") == "1"
    if heats:
        raise SetupError("heating")


def chosen(options, offers):
    """{part: what to install} for what was clicked. It has to be what is offered now."""
    parts = [part for part in PARTS if part in options.get("parts", ())]
    offer = offers["test" if options.get("test") else "stable"] or {}
    wanted = {part: offer.get(part) for part in ("rinkhals", "firmware")}
    if not parts or (parts != ["app"] and any(bool(what) != (part in parts) for part, what in wanted.items())):
        raise SetupError("changed_offer")
    if any(what and what["version"] != options.get("versions", {}).get(part) for part, what in wanted.items() if part in parts):
        raise SetupError("changed_offer")
    return {part: wanted.get(part) or {} for part in parts}


async def app(job, start):
    """As the button "Install again", with everything as it is now."""
    settings = job.settings()
    # Without it, the app takes the only cable there is
    address = job.info.get("bind_address", "")
    address = address if address in job.info["wired"] else ""
    options = job.options
    job.options = {"start": start, "autostart": job.info.get("enabled") == "1",
                   "screen": settings["SCREEN"] != "0", "ace": settings["ACE_TUNNEL"] != "0",
                   "address": address, "bind": bool(address), "keep_address": job.info["ours"]}
    try:
        await job.put_app()
    finally:
        job.options = options


async def state(job, patience=PATIENCE):
    """What package.sh says, and what is on the printer. Waits as long as the printer does not answer."""
    end = time.monotonic() + patience
    while True:
        try:
            return {name: values[-1] for name, values in (await job.remote("state.sh", quiet=True)).items()}
        except SetupError as error:
            if error.code not in NO_ANSWER:
                raise
            if time.monotonic() > end:
                raise SetupError("lost") from None
        await asyncio.sleep(5)


async def send(job, kind, what, token):
    """The package onto the printer. Nothing is changed there before all of it has arrived."""
    path = await asyncio.to_thread(packages.load, kind, what)
    job.step("send", kind)
    for left in 2, 1, 0:
        try:
            code = await job.printer.run("mkdir -p %s && cat > %s/package.swu" % (WORK, WORK), path, timeout=3600,
                                         progress=job.progress)
            if code:
                raise SetupError("copy")
            if await job.printer.run("cat > %s/package.sh" % WORK, job.script("package.sh")):
                raise SetupError("copy")
            break
        except SetupError as error:
            if error.code not in NO_ANSWER or not left:
                raise
        await asyncio.sleep(10)
    sums = await asyncio.to_thread(packages.sums, path)
    # As it is not sure that the answer arrives, state() decides whether it has begun
    with contextlib.suppress(SetupError):
        await job.remote("begin.sh", token, kind, what["version"], sums["md5"], str(SPACE_KB), quiet=True)


async def close_tunnel(job):
    """Also after each restart of the printer: Rinkhals may have opened it."""
    job.step("stop")
    job.memory["stopped"] = True
    keep(job)
    await job.remote("tunnel-stop.sh", quiet=True)


async def install(job, kind, what):
    version = what["version"]
    token = "%s-%s" % (job.id, kind)
    now = await state(job)
    for attempt in 1, 2:
        if now.get("token") != token:
            if now[kind] == version:
                return
            await send(job, kind, what, token)
        # package.sh works, and then the printer restarts
        phase, end = None, None
        while True:
            try:
                now = await state(job, RESTART if phase == "done" else PATIENCE)
            except SetupError as error:
                raise SetupError("no_return", kind) if (error.code, phase) == ("lost", "done") else error
            if now.get("token") != token:
                raise SetupError("not_begun")
            if now["boot"] != now["began"]:
                break
            if now["phase"] != phase:
                phase = now["phase"]
                job.step("restart" if phase == "done" else "package_" + phase, kind)
                end = time.monotonic() + RESTART
            # These two have changed nothing or do not restart
            if "failed" in now and "alive" not in now:
                break
            if time.monotonic() > end:
                raise SetupError("no_return", kind)
            await asyncio.sleep(3)
        if "failed" in now:
            code, _, detail = now["failed"].partition(" ")
            raise SetupError("package_" + code, detail)
        if now["phase"] == "done":
            break
        # The printer lost its power in the middle of it. It has started, so once more
        if attempt == 2:
            raise SetupError("package_power")
        job.step("again", kind)
        now = {**now, "token": ""}
        if now[kind] == version:
            now[kind] = ""      # its last part may be missing
        await close_tunnel(job)
    if now[kind] != version:
        raise SetupError("package_version", now[kind])


async def check_space(job, what):
    needed = SPACE_KB + sum(TIMES * package.stat().st_size // 1024 for package in what)
    free = int((await state(job)).get("free_kb") or 0)
    if free < needed:
        raise SetupError("package_space", "%d / %d MB" % (free // 1000, needed // 1000))


async def reopen(job):
    job.step("tunnel")
    await job.remote("tunnel-start.sh", quiet=True)
    job.step("klipper")
    await job.wait_for_klipper()


async def run(job, klipper_state, offers):
    with no_print():
        try:
            await steps(job, klipper_state, offers)
        except SetupError as error:
            if job.memory.get("stopped") and job.memory["tunnel"] and error.code not in LEAVE:
                with contextlib.suppress(SetupError):
                    await reopen(job)
            raise
        finally:
            MEMORY.unlink(missing_ok=True)
            await asyncio.to_thread(packages.forget)


async def steps(job, klipper_state, offers):
    memory = job.memory
    if not memory:
        what = chosen(job.options, offers)
        job.step("connect")
        await job.look()
        if job.info["problems"]:
            raise SetupError(*job.info["problems"][0])
        if not job.info.get("app"):
            raise SetupError("no_app")
        await idle(job, klipper_state)
        memory.update(what=what, tunnel=job.info["tunnel"] == "started", done=[])
    else:
        what = memory["what"]
        job.step("connect")
        await state(job)
    parts = {kind: what[kind] for kind in ("rinkhals", "firmware") if kind in what}
    if parts and not memory["done"]:
        files = []
        for kind, package in parts.items():
            job.step("load", kind)
            files.append(await asyncio.to_thread(packages.load, kind, package, job.progress))
        await check_space(job, files)
    keep(job)
    if "app" in what and "app" not in memory["done"]:
        if not job.info:
            await job.look()
        await app(job, memory["tunnel"] and not parts)
        memory["done"].append("app")
        keep(job)
    for kind, package in parts.items():
        if kind in memory["done"]:
            continue
        if (await state(job)).get("token") != "%s-%s" % (job.id, kind):
            await close_tunnel(job)
        await install(job, kind, package)
        memory["done"].append(kind)
        keep(job)
    if parts:
        job.step("verify")
        await job.versions()
        await job.printer.run("rm -rf " + WORK, b"")
        if memory["tunnel"]:
            await reopen(job)
