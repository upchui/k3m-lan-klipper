"""What is set on the screen for good and Klipper has no place for without a restart: the
Z offset and the size of the nozzle. It goes where the ACE driver keeps its state.

Klipper has one Z offset in the config and one that it forgets when it starts again. The one
from the screen is the second kind, so it is set again after each start.
"""


class Kept:
    def __init__(self, klipper):
        self.klipper = klipper

    async def read(self):
        """What is kept, and what the config says about the same."""
        answer = (await self.klipper.call("objects/query", {"objects": {
            "save_variables": ["variables"], "configfile": ["settings"], "toolhead": ["homed_axes"],
            "gcode_move": ["homing_origin"]}}))["status"]
        settings = answer["configfile"]["settings"]
        config = {"screen_z_offset": next((fields["z_offset"] for fields in settings.values()
                                           if "z_offset" in fields), 0),
                  "screen_nozzle": settings["extruder"]["nozzle_diameter"]}
        return (answer.get("save_variables") or {}).get("variables") or {}, config, answer

    async def write(self, name, value):
        config = (await self.read())[1]
        # With the config's value: who has changed that since then means the config
        await self.klipper.run('SAVE_VARIABLE VARIABLE=%s VALUE="[%s, %s]"' % (name, value, config[name]))

    async def save_offset(self):
        origin = (await self.read())[2]["gcode_move"]["homing_origin"]
        await self.write("screen_z_offset", round(origin[2], 3))

    async def save_nozzle(self, diameter):
        await self.write("screen_nozzle", float(diameter))
        self.klipper.nozzle = float(diameter)

    async def restore(self):
        """After Klipper's start. This program may also have started alone: then an offset is
        active already, or the printer is at work."""
        variables, config, now = await self.read()
        valid = {name: variables[name][0] for name in config
                 if name in variables and variables[name][1] == config[name]}
        self.klipper.nozzle = valid.get("screen_nozzle", config["screen_nozzle"])
        offset = valid.get("screen_z_offset")
        if offset and not now["toolhead"]["homed_axes"] and not now["gcode_move"]["homing_origin"][2]:
            await self.klipper.run("SET_GCODE_OFFSET Z=%.3f" % offset)
