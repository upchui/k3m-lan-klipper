"""The size of the nozzle that was set on the screen. Klipper would only take it from its
config, but its moves do not depend on it. So it goes where the ACE driver keeps its state.
"""


class Kept:
    def __init__(self, klipper):
        self.klipper = klipper

    async def read(self):
        """What is kept, and the config's size."""
        answer = (await self.klipper.call("objects/query", {"objects": {
            "save_variables": ["variables"], "configfile": ["settings"]}}))["status"]
        kept = ((answer.get("save_variables") or {}).get("variables") or {}).get("screen_nozzle")
        return kept, answer["configfile"]["settings"]["extruder"]["nozzle_diameter"]

    async def save(self, diameter):
        config = (await self.read())[1]
        await self.klipper.run('SAVE_VARIABLE VARIABLE=screen_nozzle VALUE="[%s, %s]"' % (diameter, config))
        self.klipper.nozzle = diameter

    async def restore(self):
        """Who has changed the config since then means the config."""
        kept, config = await self.read()
        self.klipper.nozzle = kept[0] if kept and kept[1] == config else config
