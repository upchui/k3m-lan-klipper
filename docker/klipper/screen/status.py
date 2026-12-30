"""Klipper's status as GoKlipper would report it."""
import words

# What gkapi may ask for and what this Klipper does not have
EMPTY = ("chamber_temp", "cs1237", "fan_generic air_filter_fan", "fan_generic box_fan",
         "foreign_object_detect", "led_pin", "pause_resume/cancel", "verify_heater extrude")
VERSION = '"v1.4.41"'       # of the MCUs, as GoKlipper reports it with this firmware
SENSOR = "filament_tracker filament_runout_nozzle"
FINISHED = "complete", "cancelled", "error"
SILENT = 5      # seconds. A box answers every second, and ace_watch.py waits as long


def heater(status):
    return {"power": round(status.get("power", 0), 2), "target": int(status.get("target", 0)),
            "temperature": round(status.get("temperature", 0))}


def slot(entry):
    return {"index": entry["index"],
            "status": "ready" if entry.get("status") == "ready" else "empty",
            "sku": entry.get("sku") or "", "type": entry.get("material") or "",
            "color": list(entry.get("color") or (0, 0, 0))[:3],
            "rfid": 2 if entry.get("rfid") else 0, "source": 1 if entry.get("rfid") else 2,
            "colors": None, "icon_type": entry.get("icon_type") or 0, "remain": 0}


def filament(status, instances):
    """The filament boxes. Without one, the screen offers the spool holder."""
    ace = status.get("ace") or {}
    boxes = []
    for number in instances:
        box = status.get("ace_instance_%d" % number) or {}
        # The driver says "connected" as soon as there is a line. Without a box behind it, it tries again
        # and again, which looks like a box that comes and goes
        silent = box.get("silent_for")
        if (not ace.get("ace_pro_enabled") or box.get("connection_state") != "connected"
                or silent is None or silent >= SILENT):
            continue
        dryer = box.get("dryer_status") or {}
        boxes.append({
            "id": number, "status": box.get("status") or "ready",
            "dryer_status": {"status": dryer.get("status") or "stop",
                             "target_temp": dryer.get("target_temp") or 0,
                             "duration": dryer.get("duration") or 0,
                             "remain_time": dryer.get("remain_time") or 0},
            "temp": round(box.get("temp") or 0), "slots": [slot(s) for s in box["slots"]],
            # Only an ACE 2 Pro measures it
            "humidity": round(box.get("humidity") or 0), "filament_model": box.get("model") or "Anycubic Color Engine Pro"})
    loaded = ace.get("current_index", -1)
    if loaded // 4 not in [box["id"] for box in boxes]:     # the driver remembers it without its box
        loaded = -1
    # The ACE driver only knows it while the ACE is switched on
    present = bool((status.get(SENSOR) or {}).get("filament_detected", ace.get("toolhead_sensor")))
    return {"auto_refill": int(bool(ace.get("endless_spool_enabled"))),
            "current_filament": "%d-%d" % divmod(loaded, 4) if loaded >= 0 else "",
            "cutter_state": 0, "ext_spool": 0 if boxes else 1,
            "ext_spool_status": "ready" if boxes or present else "runout",
            "filament_hubs": boxes or None, "filament_present": int(present)}


def same_boxes(hub, last):
    """hub, with the boxes of last. Six seconds after the program on the screen has seen a box come
    back, it continues a paused print, also one that a person has paused, who may have a hand in the
    printer. So during a print it does not see that a box goes or comes. The only exception is a pause
    because of a box: then the print may go on by itself."""
    here = {box["id"]: box for box in hub["filament_hubs"] or ()}
    before = {box["id"]: box for box in last["filament_hubs"] or ()}
    if here.keys() == before.keys():
        return hub
    loaded = hub["current_filament"] or last["current_filament"]
    return dict(hub, filament_hubs=[here.get(number, box) for number, box in before.items()] or None,
                ext_spool=0 if before else 1,
                ext_spool_status="ready" if before or hub["filament_present"] else "runout",
                current_filament=loaded if loaded and int(loaded.split("-")[0]) in before else "")


def preparing(status):
    """The part of a print before anything is extruded."""
    for name in "extruder", "heater_bed":
        heat = status.get(name) or {}
        if heat.get("target", 0) - heat.get("temperature", 0) > 3:
            return "heating"
    return "leveling"


def translate(status, print_file=None, path="", instances=(), nozzle=0.4):
    """status: what Klipper reports. print_file: the PrintFile, path: where the
    screen finds the same print on the printer."""
    stats = status.get("print_stats") or {}
    sdcard = status.get("virtual_sdcard") or {}
    move = status.get("gcode_move") or {}
    extruder = status.get("extruder") or {}
    toolhead, webhooks = status.get("toolhead") or {}, status.get("webhooks") or {}
    state = stats.get("state", "standby")
    active = state in ("printing", "paused")
    position = sdcard.get("file_position", 0)
    speed = move.get("speed_factor", 1)     # quiet, standard and sport. The screen sets 130 % for sport
    speed_mode = 0 if speed < .85 else 2 if speed > 1.15 else 1
    layer = layers = done = left = total = size = 0
    if print_file and (active or state in FINISHED):
        layers, total, size = len(print_file.layers), print_file.total_time, print_file.size
        layer = print_file.layer(position) if active else layers if state == "complete" else 0
        done, left = print_file.progress(position, speed_mode) if active else (state == "complete", 0)
        if state == "printing" and not layer and layers and not stats.get("print_duration"):
            state = preparing(status)
    objects, names = status.get("exclude_object") or {}, print_file.objects if print_file else {}
    name = path if stats.get("filename") else ""
    result = {name: {} for name in EMPTY}
    result.update({
        "extruder": dict(heater(extruder), Nozzle_diameter=nozzle,
                         can_extrude=bool(extruder.get("can_extrude")),
                         pressure_advance=extruder.get("pressure_advance", 0),
                         smooth_time=extruder.get("smooth_time", 0)),
        "heater_bed": heater(status.get("heater_bed") or {}),
        "fan": {"rpm": 0, "speed": round((status.get("fan") or {}).get("speed", 0), 2)},
        "filament_hub": filament(status, instances),
        "gcode_move": {
            "absolute_coordinates": move.get("absolute_coordinates", True),
            "absolute_extrude": move.get("absolute_extrude", True),
            "extrude_factor": move.get("extrude_factor", 1),
            "gcode_position": [round(v, 3) for v in move.get("gcode_position") or (0,) * 4],
            "homing_origin": [round(v, 3) for v in move.get("homing_origin") or (0,) * 4],
            "position": [round(v, 3) for v in move.get("position") or (0,) * 4],
            "speed": move.get("speed", 1500), "speed_factor": speed,
            "speed_mode": speed_mode},
        "print_stats": {
            "filament_used": round(stats.get("filament_used", 0), 1), "filename": name,
            "info": {"current_layer": layer, "total_layer": layers},
            "message": words.message(stats.get("message") or ""), "state": state,
            "print_duration": int(stats.get("print_duration", 0)),
            "total_duration": int(stats.get("total_duration", 0))},
        "virtual_sdcard": {
            "bed_temp_cfg": 60, "current_layer": layer, "total_layer": layers,
            "file_path": name or "/useremain/app/gk/gcodes/", "file_position": position,
            "file_size": size, "is_active": active and bool(sdcard.get("is_active")),
            "is_homing": 0, "progress": round(float(done), 3),
            "remain_time": int(left), "time_left": int(left), "total_time": int(total)},
        "exclude_object": {
            "current_object": names.get(objects.get("current_object"), objects.get("current_object")) or "",
            "excluded_objects": [names.get(name, name) for name in objects.get("excluded_objects") or []],
            "set_time": 0},
        "toolhead": {
            "axis_maximum": toolhead.get("axis_maximum") or [0] * 4,
            "axis_minimum": toolhead.get("axis_minimum") or [0] * 4,
            "extruder": "extruder", "homed_axes": toolhead.get("homed_axes", ""),
            "max_accel": toolhead.get("max_accel", 0),
            "max_accel_to_decel": toolhead.get("max_accel", 0),
            "max_velocity": toolhead.get("max_velocity", 0),
            "position": [round(v, 3) for v in toolhead.get("position") or (0,) * 4],
            "square_corner_velocity": toolhead.get("square_corner_velocity", 0)},
        "mcu": {"mcu_version": VERSION}, "mcu nozzle_mcu": {"mcu_version": VERSION},
        "ota_filament_hub": {"progress": 0, "state": "standby", "version": ""},
        "verify_heater heater_bed": {"err_status": 0, "name": "heater_bed"},
        "webhooks": {"state": webhooks.get("state", ""),
                     "state_message": words.message(webhooks.get("state_message") or "")}})
    return result


def changes(old, new):
    """The fields that differ, object by object."""
    result = {}
    for name, fields in new.items():
        before = old.get(name)
        if before is None:
            result[name] = fields
        else:
            different = {k: v for k, v in fields.items() if k not in before or before[k] != v}
            if different:
                result[name] = different
    return result
