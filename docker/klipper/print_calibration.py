"""[print_calibration]: what a print measures before it starts: the bed, the resonances, the
heaters (PID) and the filament in the nozzle (pressure advance, "flow calibration").

Four switches in Mainsail say what is usual. Klipper forgets such a switch when it starts
again, and it does that whenever the printer comes back. So they are kept in a file, and
with them what the last calibration has found: that is used by the prints without one. If there
is nothing yet, the first print measures it, also with the switch off. The kept
mesh is also active as soon as Klipper is ready, so it does not look as if it was gone.

The switches are [output_pin] sections with the pins print_calibration:bed_mesh, :resonance,
:pid and :flow. In G9111:
  PRINT_BED_MESH BEDTEMP=60         the mesh for this print, measured or kept
  PRINT_RESONANCE_TEST AXIS=X       the same for the resonances
  PRINT_PID_CALIBRATION BEDTEMP=60 EXTRUDERTEMP=220     for both heaters
  PRINT_FLOW_CALIBRATION            for the filament in the nozzle, one value for each material
By hand: FLOW_CALIBRATE [SPEED=3] [MATERIAL=PLA], PID_CALIBRATE as always.
For the next print only, whatever the switches say, as the printer's screen wants it:
  NEXT_PRINT_CALIBRATION [BED_MESH=0|1] [RESONANCE=0|1] [PID=0|1] [FLOW=0|1]

A file from the slicer sets a pressure advance too, from the profile of the filament. Where
this has measured one, the file's value is not used. By hand it can be changed at any time.
"""
import json
import logging
import os
import re
import threading

from . import heaters

KEPT = "whole-bed"      # the name of the kept mesh in Mainsail
SWITCHES = "bed_mesh", "resonance", "pid", "flow"
HEATERS = "heater_bed", "extruder"
PID = "pid_Kp", "pid_Ki", "pid_Kd"
SOFT = re.compile(r"TPU|TPE|PEBA", re.I)    # cannot be pushed as fast


class Switch:
    """What an [output_pin] needs of a pin."""
    def __init__(self, calibration, name):
        self.calibration, self.name = calibration, name

    def get_mcu(self):
        return self.calibration.printer.lookup_object("mcu")

    def setup_max_duration(self, max_duration):
        pass

    def setup_start_value(self, start_value, shutdown_value):
        self.calibration.usual.setdefault(self.name, bool(start_value))

    def set_digital(self, print_time, value):
        self.calibration.usual[self.name] = bool(value)
        self.calibration.save()


class PrintCalibration:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.path = os.path.expanduser(config.get("file"))
        self.bed_mesh = self.printer.load_object(config, "bed_mesh")
        self.shaper = self.printer.load_object(config, "input_shaper")
        self.printer.load_object(config, "resonance_tester")
        self.printer.load_object(config, "pid_calibrate")
        self.flow_calibration = self.printer.load_object(config, "flow_calibration")
        self.sdcard = self.printer.load_object(config, "virtual_sdcard")
        try:
            with open(self.path) as f:
                kept = json.load(f)
        except FileNotFoundError:
            kept = {}
        except ValueError:
            logging.exception("print_calibration: %s is damaged, starting anew", self.path)
            kept = {}
        self.usual = kept.get("switches", {})
        self.mesh, self.resonance = kept.get("mesh"), kept.get("resonance")
        self.pid, self.flow = kept.get("pid", {}), kept.get("flow", {})
        self.next, self.now = {}, {}
        self.used = None        # whose pressure advance is active, if it was measured
        self.unsaved, self.writer, self.writing = None, None, threading.Lock()
        self.printer.lookup_object("pins").register_chip("print_calibration", self)
        # Everybody's calibration counts, also the one from Mainsail or from the screen
        self.originals = {}
        for name, method in (("BED_MESH_CALIBRATE", self.cmd_BED_MESH_CALIBRATE),
                             ("SHAPER_CALIBRATE", self.cmd_SHAPER_CALIBRATE),
                             ("PID_CALIBRATE", self.cmd_PID_CALIBRATE),
                             ("FLOW_CALIBRATE", self.cmd_FLOW_CALIBRATE),
                             ("BED_MESH_PROFILE", self.cmd_BED_MESH_PROFILE)):
            text = self.gcode.gcode_help.get(name)
            self.originals[name] = self.gcode.register_command(name, None)
            self.gcode.register_command(name, method, desc=text)
        for name in ("PRINT_BED_MESH", "PRINT_RESONANCE_TEST", "PRINT_PID_CALIBRATION",
                     "PRINT_FLOW_CALIBRATION", "NEXT_PRINT_CALIBRATION", "_FOLLOW_FILAMENT"):
            self.gcode.register_command(name, getattr(self, "cmd_" + name))
        self.printer.register_event_handler("klippy:connect", self.connect)
        self.printer.register_event_handler("klippy:ready", self.ready)
        self.printer.register_event_handler("klippy:disconnect", self.finish_writing)
        self.printer.register_event_handler("virtual_sdcard:reset_file", self.new_file)

    def setup_pin(self, pin_type, pin_params):
        name = pin_params["pin"]
        if pin_type != "digital_out" or name not in SWITCHES:
            raise self.printer.lookup_object("pins").error(
                "print_calibration has the digital pins " + ", ".join(SWITCHES))
        return Switch(self, name)

    def shapers(self):
        found = {}
        for shaper in self.shaper.get_shapers()[:2]:
            values = shaper.params.get_status()
            found[shaper.axis] = [values["shaper_type"], values["shaper_freq"]]
        return found

    def heater(self, name):
        return self.printer.lookup_object("heaters").heaters.get(name)

    def pid_of(self, name):
        """None if the heater does not work with PID."""
        control = getattr(self.heater(name), "control", None)
        if not all(hasattr(control, part) for part in ("Kp", "Ki", "Kd")):
            return None
        return ["%.3f" % (value * heaters.PID_PARAM_BASE)
                for value in (control.Kp, control.Ki, control.Kd)]

    def use_pid(self, name, values):
        control = self.heater(name).control
        kp, ki, kd = (float(value) / heaters.PID_PARAM_BASE for value in values)
        with self.heater(name).lock:
            control.Kp, control.Ki, control.Kd = kp, ki, kd
            control.temp_integ_max = control.heater_max_power / ki if ki else 0.
            control.prev_temp_integ = min(control.prev_temp_integ, control.temp_integ_max)

    def connect(self):
        self.config_shapers = self.shapers()
        self.config_pid = {name: self.pid_of(name) for name in HEATERS}
        for command in "SET_PRESSURE_ADVANCE", "M900":
            self.guard(command)
        reactor = self.printer.get_reactor()
        reactor.register_timer(self.follow_filament, reactor.monotonic() + 1.)
        for _, pin in self.printer.lookup_objects("output_pin"):
            if isinstance(pin.mcu_pin, Switch):
                pin.last_value = float(self.usual[pin.mcu_pin.name])
        self.offer_mesh()

    def ready(self):
        # Someone who has changed the config since then means the config
        if self.resonance and self.resonance["config"] == self.config_shapers:
            self.gcode.run_script("SET_INPUT_SHAPER " + " ".join(
                "SHAPER_TYPE_%s=%s SHAPER_FREQ_%s=%s" % (axis, kind, axis, frequency)
                for axis, (kind, frequency) in self.resonance["result"].items()))
        for name, kept in self.pid.items():
            if self.config_pid.get(name) and kept["config"] == self.config_pid[name]:
                self.use_pid(name, kept["result"])
        if self.mesh:
            try:
                self.bed_mesh.pmgr.load_profile(KEPT)
            except (self.gcode.error, ArithmeticError, LookupError, TypeError, ValueError):
                logging.exception("print_calibration: the kept mesh does not fit")

    def save(self):
        kept = {"switches": self.usual, "mesh": self.mesh, "resonance": self.resonance,
                "pid": self.pid, "flow": self.flow}
        self.unsaved = json.dumps(kept, indent=1)
        # A busy disk may need seconds for it. Klipper must not wait for that while it prints
        self.writer = threading.Thread(target=self.write)
        self.writer.start()

    def write(self):
        with self.writing:
            text, self.unsaved = self.unsaved, None
            if text is None:    # an earlier one has written this already
                return
            try:
                with open(self.path + ".new", "w") as f:
                    f.write(text)
                    # Else a server that loses its power now may have an empty file afterwards
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(self.path + ".new", self.path)
            except OSError:
                logging.exception("print_calibration: %s cannot be written", self.path)

    def finish_writing(self):
        """The next start reads the file."""
        if self.writer:
            self.writer.join()

    def offer_mesh(self):
        if self.mesh:
            profiles = self.bed_mesh.pmgr
            profiles.profiles = dict(profiles.profiles, **{KEPT: self.mesh})
            self.bed_mesh.update_status()

    def get_status(self, eventtime):
        return dict(self.usual, mesh=bool(self.mesh), pressure_advance=dict(self.flow))

    # For one print

    def new_file(self):
        self.now, self.next = self.next, {}

    def wanted(self, name):
        return self.now.get(name, self.usual.get(name, False))

    def cmd_NEXT_PRINT_CALIBRATION(self, gcmd):
        wishes = {name: gcmd.get_int(name.upper(), None, minval=0, maxval=1) for name in SWITCHES}
        self.next = {name: bool(wish) for name, wish in wishes.items() if wish is not None}

    def cmd_PRINT_BED_MESH(self, gcmd):
        saved = "BED_%d" % gcmd.get_float("BEDTEMP")
        if self.wanted("bed_mesh"):
            gcmd.respond_info("Measuring the bed")
        elif self.mesh or saved in self.bed_mesh.pmgr.profiles:
            # One with the name of this temperature is from ACEPRO's G9111, or saved by hand
            name = KEPT if self.mesh else saved
            try:
                self.bed_mesh.pmgr.load_profile(name)
                gcmd.respond_info("The bed is not measured, using the mesh '%s'" % name)
                return
            except self.gcode.error as error:
                gcmd.respond_info("The mesh '%s' cannot be used, measuring the bed: %s" % (name, error))
        else:
            gcmd.respond_info("There is no mesh of the bed yet. Measuring it this one time")
        # Always the whole bed, so that the next print can use it wherever it is
        self.gcode.run_script_from_command("BED_MESH_CALIBRATE")

    def cmd_PRINT_RESONANCE_TEST(self, gcmd):
        axis = gcmd.get("AXIS").lower()
        measure = "SHAPER_CALIBRATE AXIS=%s" % axis.upper()
        if self.wanted("resonance"):
            gcmd.respond_info("Measuring the resonances, axis %s" % axis)
            self.gcode.run_script_from_command(measure)
        elif axis not in self.measured_axes():
            gcmd.respond_info("There is no resonance test of axis %s yet. Doing it this one time" % axis)
            try:
                self.gcode.run_script_from_command(measure)
            except self.gcode.error as error:
                # Nobody has asked for it, so the print goes on with the values of the config
                if self.printer.is_shutdown():
                    raise
                gcmd.respond_info("The resonance test of axis %s did not work, using the"
                                  " values of the config: %s" % (axis, error))

    def cmd_PRINT_PID_CALIBRATION(self, gcmd):
        # The bed first: while it takes its time, the nozzle does not drip
        for name, parameter in zip(HEATERS, ("BEDTEMP", "EXTRUDERTEMP")):
            target = gcmd.get_float(parameter, 0.)
            text = {"heater_bed": "bed", "extruder": "nozzle"}[name]
            if not self.config_pid[name] or target < 40:
                continue
            if self.wanted("pid"):
                gcmd.respond_info("PID calibration of the %s" % text)
            elif name not in self.pid:
                gcmd.respond_info("There is no PID calibration of the %s yet."
                                  " Doing it this one time" % text)
            else:
                continue
            before = self.heater(name).target_temp
            try:
                self.gcode.run_script_from_command("PID_CALIBRATE HEATER=%s TARGET=%.1f" % (name, target))
            except self.gcode.error:
                # See cancel-while-preparing.patch
                if not self.printer.lookup_object("pause_resume").cancel_requested:
                    raise
                gcmd.respond_info("The print is cancelled, and with it the PID calibration")
                return
            self.printer.lookup_object("heaters").set_temperature(self.heater(name), before)

    def material(self):
        """Of the filament in the nozzle, as the ACE or the file knows it."""
        ace = self.printer.lookup_object("ace", None)
        now = ace.get_status(self.printer.get_reactor().monotonic()) if ace else {}
        tool = now.get("current_index", -1)
        if now.get("ace_pro_enabled") and tool >= 0:
            box = self.printer.lookup_object("ace_instance_%d" % (tool // 4), None)
            slots = box.get_status(0.)["slots"] if box else []
            found = slots[tool % 4].get("material") if tool % 4 < len(slots) else None
        else:
            first = self.printer.lookup_object("print_first_tool", None)
            found = first.material() if first else None
        return found or "Unknown"

    def cmd_PRINT_FLOW_CALIBRATION(self, gcmd):
        material = self.material()
        if self.wanted("flow"):
            gcmd.respond_info("Flow calibration of %s" % material)
        elif material in self.flow:
            self.use_flow(gcmd)
            return
        else:
            gcmd.respond_info("There is no flow calibration of %s yet. Doing it this one time" % material)
        try:
            # To where filament may fall down, and nothing of it stays at the nozzle
            self.gcode.run_script_from_command("MOVE_FLUSH_POS")
            try:
                self.gcode.run_script_from_command("FLOW_CALIBRATE")
            finally:
                if not self.printer.is_shutdown():
                    self.gcode.run_script_from_command("FLUSH_POOP")
        except self.gcode.error as error:
            # A print is possible without it: then with the last one, or with the file's value
            if self.printer.is_shutdown():
                raise
            gcmd.respond_info("The flow calibration of %s did not work: %s" % (material, error))
            self.use_flow(gcmd)

    def use_flow(self, gcmd):
        """Returns whether there is a value for the filament in the nozzle."""
        material = self.material()
        if material not in self.flow:
            return False
        stepper = self.printer.lookup_object("toolhead").get_extruder().extruder_stepper
        if stepper.pressure_advance != self.flow[material]:
            gcmd.respond_info("Pressure advance %.4f, measured with %s" % (self.flow[material], material))
            stepper._set_pressure_advance(self.flow[material], stepper.pressure_advance_smooth_time)
        self.used = material
        return True

    def follow_filament(self, eventtime):
        """After a change of the tool the file may say nothing about the new filament."""
        ace = self.printer.lookup_object("ace", None)
        if self.used and ace and self.sdcard.is_active():
            now = ace.get_status(eventtime)
            if (not now.get("toolchange_in_progress") and now.get("current_index", -1) >= 0
                    and self.material() != self.used):
                self.printer.get_reactor().register_callback(
                    lambda _: self.gcode.run_script("_FOLLOW_FILAMENT"))
        return eventtime + 1.

    def cmd__FOLLOW_FILAMENT(self, gcmd):
        if self.used and self.material() != self.used and not self.use_flow(gcmd):
            stepper = self.printer.lookup_object("toolhead").get_extruder().extruder_stepper
            stepper._set_pressure_advance(stepper.config_pa, stepper.pressure_advance_smooth_time)
            self.used = None

    def guard(self, command):
        """While a file is printed, its own values only count for filament that was never measured."""
        original = self.gcode.register_command(command, None)
        if original is None:
            return

        def guarded(gcmd):
            if not (self.sdcard.is_cmd_from_sd() and self.use_flow(gcmd)):
                original(gcmd)
                self.used = None
        self.gcode.register_command(command, guarded, desc=self.gcode.gcode_help.get(command))

    def measured_axes(self):
        return self.resonance.get("axes", "xy") if self.resonance else ""

    # What is found is kept

    def cmd_BED_MESH_CALIBRATE(self, gcmd):
        self.originals["BED_MESH_CALIBRATE"](gcmd)
        mesh = self.bed_mesh.get_mesh()
        if mesh is not None and not any(
                name in gcmd.get_command_parameters() for name in ("ADAPTIVE", "MESH_MIN", "MESH_MAX")):
            self.mesh = {"points": [list(line) for line in mesh.get_probed_matrix()],
                         "mesh_params": dict(mesh.get_mesh_params())}
            self.offer_mesh()
            self.save()

    def cmd_BED_MESH_PROFILE(self, gcmd):
        """Who deletes the kept mesh in Mainsail wants the next print to measure a new one."""
        self.originals["BED_MESH_PROFILE"](gcmd)
        if self.mesh and KEPT not in self.bed_mesh.pmgr.profiles:
            self.mesh = None
            self.save()

    def cmd_SHAPER_CALIBRATE(self, gcmd):
        self.originals["SHAPER_CALIBRATE"](gcmd)
        axes = set(self.measured_axes()) | set(gcmd.get("AXIS", "xy").lower()) & set("xy")
        self.resonance = {"config": self.config_shapers, "result": self.shapers(),
                          "axes": "".join(sorted(axes))}
        self.save()

    def cmd_PID_CALIBRATE(self, gcmd):
        name = gcmd.get("HEATER")
        self.originals["PID_CALIBRATE"](gcmd)
        if not self.config_pid.get(name):
            return
        pending = self.printer.lookup_object("configfile").get_status(0.)["save_config_pending_items"]
        self.pid[name] = {"config": self.config_pid[name],
                          "result": [pending[name][part] for part in PID]}
        self.use_pid(name, self.pid[name]["result"])
        self.save()
        gcmd.respond_info("They are in use now and are kept, SAVE_CONFIG is not needed")

    def cmd_FLOW_CALIBRATE(self, gcmd):
        material = gcmd.get("MATERIAL", None) or self.material()
        speed = gcmd.get_float("SPEED", 1.5 if SOFT.search(material) else 3.)
        self.originals["FLOW_CALIBRATE"](self.gcode.create_gcode_command(
            "FLOW_CALIBRATE", "FLOW_CALIBRATE SPEED=%.2f" % speed, {"SPEED": "%.2f" % speed}))
        self.used = material
        self.flow[material] = round(self.flow_calibration.value, 4)
        self.save()


def load_config(config):
    return PrintCalibration(config)
