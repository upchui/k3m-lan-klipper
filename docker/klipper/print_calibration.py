"""[print_calibration]: whether a print starts with measuring the bed and the resonances.

Two switches in Mainsail say what is usual. Klipper forgets such a switch when it starts
again, and it does that whenever the printer comes back. So they are kept in a file, and
with them what the last calibration has found: that is used by the prints without one. If there
is nothing yet, the first print measures it, also with the switch off. The kept
mesh is also active as soon as Klipper is ready, so it does not look as if it was gone.

The switches are [output_pin] sections with the pins print_calibration:bed_mesh and
print_calibration:resonance. In G9111:
  PRINT_BED_MESH BEDTEMP=60         the mesh for this print, measured or kept
  PRINT_RESONANCE_TEST AXIS=X       the same for the resonances
For the next print only, whatever the switches say, as the printer's screen wants it:
  NEXT_PRINT_CALIBRATION [BED_MESH=0|1] [RESONANCE=0|1]
"""
import json
import logging
import os

KEPT = "whole-bed"      # the name of the kept mesh in Mainsail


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
        self.next, self.now = {}, {}
        self.printer.lookup_object("pins").register_chip("print_calibration", self)
        # Everybody's calibration counts, also the one from Mainsail or from the screen
        self.originals = {}
        for name, method in (("BED_MESH_CALIBRATE", self.cmd_BED_MESH_CALIBRATE),
                             ("SHAPER_CALIBRATE", self.cmd_SHAPER_CALIBRATE)):
            text = self.gcode.gcode_help.get(name)
            self.originals[name] = self.gcode.register_command(name, None)
            self.gcode.register_command(name, method, desc=text)
        for name in "PRINT_BED_MESH", "PRINT_RESONANCE_TEST", "NEXT_PRINT_CALIBRATION":
            self.gcode.register_command(name, getattr(self, "cmd_" + name))
        self.printer.register_event_handler("klippy:connect", self.connect)
        self.printer.register_event_handler("klippy:ready", self.ready)
        self.printer.register_event_handler("virtual_sdcard:reset_file", self.new_file)

    def setup_pin(self, pin_type, pin_params):
        name = pin_params["pin"]
        if pin_type != "digital_out" or name not in ("bed_mesh", "resonance"):
            raise self.printer.lookup_object("pins").error(
                "print_calibration has the digital pins bed_mesh and resonance")
        return Switch(self, name)

    def shapers(self):
        found = {}
        for shaper in self.shaper.get_shapers()[:2]:
            values = shaper.params.get_status()
            found[shaper.axis] = [values["shaper_type"], values["shaper_freq"]]
        return found

    def connect(self):
        self.config_shapers = self.shapers()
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
        if self.mesh:
            try:
                self.bed_mesh.pmgr.load_profile(KEPT)
            except (self.gcode.error, ArithmeticError, LookupError, TypeError, ValueError):
                logging.exception("print_calibration: the kept mesh does not fit")

    def save(self):
        kept = {"switches": self.usual, "mesh": self.mesh, "resonance": self.resonance}
        with open(self.path + ".new", "w") as f:
            json.dump(kept, f, indent=1)
            # Else a server that loses its power now may have an empty file afterwards
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.path + ".new", self.path)

    def offer_mesh(self):
        if self.mesh:
            profiles = self.bed_mesh.pmgr
            profiles.profiles = dict(profiles.profiles, **{KEPT: self.mesh})
            self.bed_mesh.update_status()

    def get_status(self, eventtime):
        return dict(self.usual, mesh=bool(self.mesh))

    # For one print

    def new_file(self):
        self.now, self.next = self.next, {}

    def wanted(self, name):
        return self.now.get(name, self.usual.get(name, False))

    def cmd_NEXT_PRINT_CALIBRATION(self, gcmd):
        wishes = {"bed_mesh": gcmd.get_int("BED_MESH", None, minval=0, maxval=1),
                  "resonance": gcmd.get_int("RESONANCE", None, minval=0, maxval=1)}
        self.next = {name: bool(wish) for name, wish in wishes.items() if wish is not None}

    def cmd_PRINT_BED_MESH(self, gcmd):
        saved = "BED_%d" % gcmd.get_float("BEDTEMP")
        if self.wanted("bed_mesh"):
            gcmd.respond_info("Measuring the bed")
        elif self.mesh or saved in self.bed_mesh.pmgr.profiles:
            # One with the name of this temperature is from ACEPRO's G9111, or saved by hand
            name = KEPT if self.mesh else saved
            gcmd.respond_info("The bed is not measured, using the mesh '%s'" % name)
            self.bed_mesh.pmgr.load_profile(name)
            return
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

    def cmd_SHAPER_CALIBRATE(self, gcmd):
        self.originals["SHAPER_CALIBRATE"](gcmd)
        axes = set(self.measured_axes()) | set(gcmd.get("AXIS", "xy").lower()) & set("xy")
        self.resonance = {"config": self.config_shapers, "result": self.shapers(),
                          "axes": "".join(sorted(axes))}
        self.save()


def load_config(config):
    return PrintCalibration(config)
