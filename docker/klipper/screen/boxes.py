"""What the screen asks about the filament boxes, answered from the ACE driver."""
import re

# Degrees of the nozzle if the spool says nothing, as the screen offers them
TEMPERATURES = {"PLA": 210, "PETG": 240, "TPU": 220, "ABS": 250, "ASA": 250, "PA": 260, "PC": 260}
SENSOR = "filament_tracker filament_runout_nozzle"


def temperature(material):
    return TEMPERATURES.get(re.match(r"[A-Z]*", material.upper())[0], 210)


class Boxes:
    def __init__(self, klipper):
        self.klipper = klipper
        self.methods = {"filament_hub/" + name: method for name, method in (
            ("info", self.info), ("filament_info", self.spool), ("set_filament_info", self.set_spool),
            ("get_config", self.settings), ("set_config", self.set_settings),
            ("start_drying", self.start_drying), ("stop_drying", self.stop_drying),
            ("query_version", self.version), ("filament_recognition", self.nothing),
            ("popup", self.eject))}

    def box(self, number):
        return self.klipper.status.get("ace_instance_%d" % number) or {}

    async def nothing(self, params):
        return {}

    async def info(self, params):
        return {"infos": [{
            "id": number, "slots": len(self.box(number).get("slots") or ()), "SN": "", "date": "",
            "model": self.box(number).get("model") or "Anycubic Color Engine Pro",
            "firmware": self.box(number).get("firmware") or "", "structure_version": ""}
            for number in self.klipper.instances]}

    async def version(self, params):
        return {"version": self.box(params.get("id", 0)).get("firmware") or ""}

    async def spool(self, params):
        slot = self.box(params["id"])["slots"][params["index"]]
        color = list(slot.get("color") or (0, 0, 0))[:3]
        degrees = slot.get("temp") or 0
        return {"index": params["index"], "sku": slot.get("sku") or "", "brand": slot.get("brand") or "",
                "type": slot.get("material") or "", "color": color, "colors": [color + [255]],
                "extruder_temp": slot.get("extruder_temp") or {"min": degrees, "max": degrees},
                "hotbed_temp": slot.get("hotbed_temp") or {"min": 0, "max": 0},
                "diameter": slot.get("diameter") or 1.75, "rfid": 2 if slot.get("rfid") else 0,
                "source": 1 if slot.get("rfid") else 2, "icon_type": slot.get("icon_type") or 0, "remain": 0}

    async def set_spool(self, params):
        material = params["type"]
        slot = self.box(params["id"])["slots"][params["index"]]
        # The ACE driver wants one temperature. The slicer's one is used for printing
        degrees = slot.get("temp") if slot.get("material") == material else None
        await self.klipper.run('ACE_SET_SLOT INSTANCE=%d INDEX=%d COLOR=%s MATERIAL="%s" TEMP=%d' % (
            params["id"], params["index"], ",".join(str(params["color"][c]) for c in "RGB"),
            material, degrees or temperature(material)))
        return {}

    async def eject(self, params):
        """Pulls a spool's filament out of the box, so that it can be taken away."""
        await self.klipper.run("ACE_FULL_UNLOAD TOOL=%d" % (params["id"] * 4 + params["index"]))
        return {}

    async def settings(self, params):
        """Asked anew: the screen wants to know right after it has changed something."""
        answer = await self.klipper.call("objects/query", {"objects": {
            "ace": ["endless_spool_enabled", "ace_pro_enabled"], "color_purge": ["multiplier"],
            SENSOR: ["enabled"]}})
        ace, purge, sensor = (answer["status"].get(name) or {} for name in ("ace", "color_purge", SENSOR))
        return {"auto_refill": int(bool(ace.get("endless_spool_enabled"))),
                # With a box it is always on, and the screen says so
                "runout_detect": int(bool(ace.get("ace_pro_enabled") or sensor.get("enabled", True))),
                "flush_multiplier": purge.get("multiplier", 1.0),
                "flush_multiplier_editable": int("multiplier" in purge),
                "flush_volume_max": 800, "flush_volume_min": 107}

    async def set_settings(self, params):
        now = await self.settings({})
        if "auto_refill" in params and int(bool(params["auto_refill"])) != now["auto_refill"]:
            await self.klipper.run(
                "ACE_%s_ENDLESS_SPOOL" % ("ENABLE" if params["auto_refill"] else "DISABLE"))
        if "runout_detect" in params and int(bool(params["runout_detect"])) != now["runout_detect"]:
            await self.klipper.run("SET_FILAMENT_SENSOR SENSOR=%s ENABLE=%d" % (
                SENSOR.split()[1], bool(params["runout_detect"])))
        multiplier = round(params.get("flush_multiplier") or now["flush_multiplier"], 1)
        # The screen shows one digit and sends it with every change on this page
        if now["flush_multiplier_editable"] and multiplier != round(now["flush_multiplier"], 1):
            await self.klipper.run("SET_COLOR_PURGE MULTIPLIER=%.1f" % multiplier)
        return {}

    async def start_drying(self, params):
        await self.klipper.run("ACE_START_DRYING INSTANCE=%d TEMP=%d DURATION=%d" % (
            params.get("id", 0), params["temp"], params["duration"]))
        return {}

    async def stop_drying(self, params):
        await self.klipper.run("ACE_STOP_DRYING INSTANCE=%d" % params.get("id", 0))
        return {}
