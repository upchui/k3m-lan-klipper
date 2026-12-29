"""The updates that somebody has started with a click, in Mainsail or on the page "Setup".

Uses the saved login, and the steps of a Job, see __main__.py. At its beginning nothing may print and no heater
may be on. Until its end no print starts, see ../no-print-during-update.patch, and no other job.
"""
import asyncio
import contextlib
import pathlib

import access
import reconnect
from ssh import SetupError

LOCK = pathlib.Path("/run/k3m/updating")
PARTS = "app",      # what can be updated, in this order


@contextlib.contextmanager
def no_print():
    LOCK.touch()
    try:
        yield
    finally:
        LOCK.unlink(missing_ok=True)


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
    if state["printing"] or job.info.get("print_state", "") not in ("", "standby", "complete", "cancelled", "error"):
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


async def app(job):
    """As the button "Install again", with everything as it is now."""
    settings = job.settings()
    # Without it, the app takes the only cable there is
    address = job.info.get("bind_address", "")
    address = address if address in job.info["wired"] else ""
    job.options = {"start": job.info["tunnel"] == "started", "autostart": job.info.get("enabled") == "1",
                   "screen": settings["SCREEN"] != "0", "ace": settings["ACE_TUNNEL"] != "0",
                   "address": address, "bind": bool(address), "keep_address": job.info["ours"]}
    await job.put_app()


async def run(job, klipper_state):
    if not access.load():
        raise SetupError("no_login")
    parts = [part for part in PARTS if part in job.options.get("parts", ())]
    if not parts:
        raise SetupError("internal", "parts")
    with no_print():
        job.step("connect")
        await job.look()
        if job.info["problems"]:
            raise SetupError(*job.info["problems"][0])
        if not job.info.get("app"):
            raise SetupError("no_app")
        await idle(job, klipper_state)
        await app(job)
