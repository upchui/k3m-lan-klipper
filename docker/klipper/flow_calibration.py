"""FLOW_CALIBRATE: finds the pressure advance of the filament in the nozzle.

Filament is pressed together in the nozzle before it flows. Pressure advance makes up for
that: when the head gets faster, the extruder goes ahead a little. With too little of it the
flow comes late, with too much there is too much of it at first.

The strain gauge in the head, which else finds the bed, feels how strong the extruder presses.
So the extruder changes between slow and fast with several values, and this compares the
pressure shortly after each change with the one a moment later. If both are the same, the value
is right. That does not depend on when exactly a measurement arrives, nor on what a force
means in numbers.

  FLOW_CALIBRATE [SPEED=3]     SPEED in mm of filament per second

The nozzle has to be hot and at a place where filament may fall down. The result is active
afterwards, and status "value" has it.
"""
import logging

SLOW = 0.5              # mm/s
SLOW_TIME, FAST_TIME = 0.4, 0.6     # s
SMOOTH_TIME = 0.02      # Klipper's own smoothing would hide the change
EARLY = 0.03, 0.10      # s after a change: the smoothing is over, the pressure not yet settled
SETTLED = 0.20          # s before the next change
PERIOD = 0.005          # s between measurements
COARSE = 0.0, 0.02, 0.04, 0.06, 0.08
FINE = -0.010, -0.005, 0.0, 0.005, 0.010
HIGHEST = 0.12
TRIES = 4               # for each value
WEAKEST = 1000          # counts of the gauge between slow and fast, its noise is about 100
# Klipper only uses pressure advance while the head moves too
WAY = 1. / 18           # mm per mm of filament


class NotFound(Exception):
    pass


class Gap(NotFound):
    """Measurements came late, or not at all. A moment without the network is enough."""


def mean(values):
    values = sorted(values)
    # A knock at the frame can be much stronger than the filament
    cut = len(values) // 5
    values = values[cut:len(values) - cut]
    return sum(values) / len(values)


def lead(samples, start, end):
    """How far the pressure is ahead after both changes, as a share of the step. 0 is right,
    below it comes too late. samples: [(time, counts)], fast from start to end."""
    def level(first, last):
        values = [value for time, value in samples if first <= time <= last]
        if len(values) < 5:
            raise Gap("measurements are missing")
        return mean(values)
    before = level(start - SETTLED, start - 0.02)
    fast = level(end - SETTLED, end - 0.02)
    after = level(end + SLOW_TIME - SETTLED, end + SLOW_TIME - 0.02)
    up, down = fast - before, fast - after
    if min(abs(up), abs(down)) < WEAKEST or up * down < 0:
        raise NotFound("the nozzle's sensor feels no filament")
    return ((level(start + EARLY[0], start + EARLY[1]) - fast) / up
            + (after - level(end + EARLY[0], end + EARLY[1])) / down) / 2


def crossing(points):
    """The value at which a line through [(value, lead)] is 0."""
    count = len(points)
    middle_x, middle_y = (sum(axis) / count for axis in zip(*points))
    xx = sum((x - middle_x) ** 2 for x, _ in points)
    yy = sum((y - middle_y) ** 2 for _, y in points)
    slope = sum((x - middle_x) * (y - middle_y) for x, y in points) / xx
    if slope <= 0 or slope ** 2 * xx < 0.7 * yy:
        raise NotFound("the measurements contradict each other")
    return middle_x - middle_y / slope


class FlowCalibration:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.gauge = self.printer.load_object(config, "cs1237")
        self.samples, self.value = [], None
        self.gcode.register_command("FLOW_CALIBRATE", self.cmd_FLOW_CALIBRATE,
                                    desc="Find the pressure advance of the filament in the nozzle")

    def get_status(self, eventtime):
        return {"value": self.value}

    def note(self, params):
        # Not through the module cs1237: it writes every single one to the log
        time = self.gauge.mcu.estimated_print_time(params["#receive_time"])
        raw = params["raw"]
        self.samples.append((time, raw - (1 << 32) if raw >= 1 << 31 else raw))

    def report(self, on):
        gauge = self.gauge
        gauge.mcu.register_serial_response(
            self.note if on else gauge._handle_cs1237_report,
            "cs1237_state oid=%c adc=%i raw=%i state=%c", gauge._oid)
        if on:
            gauge._cmd_reset.send([gauge._oid, 3])
            gauge._enable_cs1237(1)
        gauge.cmd_start_report.send([gauge._oid, int(on),
                                     gauge.mcu.seconds_to_clock(PERIOD) if on else 0, 0, gauge.sensitivity])
        if not on:
            gauge._enable_cs1237(0)

    def measure(self, value, speed):
        """Returns the lead with this pressure advance."""
        for left in reversed(range(TRIES)):
            try:
                return self.measure_once(value, speed)
            except Gap as error:
                logging.info("flow_calibration: %.4f: %s", value, error)
                if not left:
                    raise

    def measure_once(self, value, speed):
        self.extruder._set_pressure_advance(value, SMOOTH_TIME)
        self.samples, times = [], []
        for pace, seconds in (SLOW, SLOW_TIME), (speed, FAST_TIME), (SLOW, SLOW_TIME):
            position = self.toolhead.get_position()
            position[0] += pace * seconds * WAY
            position[3] += pace * seconds
            self.toolhead.manual_move(position, pace * WAY)
            self.toolhead.register_lookahead_callback(times.append)
        self.toolhead.wait_moves()
        reactor = self.printer.get_reactor()
        reactor.pause(reactor.monotonic() + 0.1)
        samples = self.samples
        # The callbacks have the end of each move
        found = lead(samples, times[0], times[1])
        logging.info("flow_calibration: %.4f: %+.3f, %d measurements", value, found, len(samples))
        return found

    def search(self, speed):
        coarse = [(value, self.measure(value, speed)) for value in COARSE]
        guess = crossing(coarse)
        if not 0 < guess < HIGHEST - max(FINE):
            raise NotFound("%.3f is not a sensible value" % guess)
        fine = [max(0., guess + step) for step in FINE]
        return crossing([(value, self.measure(value, speed)) for value in fine])

    def cmd_FLOW_CALIBRATE(self, gcmd):
        speed = gcmd.get_float("SPEED", 3., above=2 * SLOW, maxval=5.)
        self.toolhead = self.printer.lookup_object("toolhead")
        heater = self.toolhead.get_extruder().get_heater()
        if not heater.can_extrude:
            raise gcmd.error("FLOW_CALIBRATE: the nozzle is not hot enough")
        self.extruder = self.toolhead.get_extruder().extruder_stepper
        before = self.extruder.pressure_advance, self.extruder.pressure_advance_smooth_time
        self.toolhead.wait_moves()
        start = self.toolhead.get_position()
        self.report(True)
        found = None
        try:
            found = self.search(speed)
        except NotFound as error:
            raise gcmd.error("FLOW_CALIBRATE: %s" % error)
        finally:
            self.report(False)
            self.extruder._set_pressure_advance(before[0] if found is None else found, before[1])
            position = self.toolhead.get_position()
            self.toolhead.manual_move(start[:3] + position[3:], 5.)
            # What was extruded here is not part of the print
            self.printer.lookup_object("gcode_move").base_position[3] += position[3] - start[3]
        self.value = found
        gcmd.respond_info("Pressure advance of this filament: %.4f" % found)


def load_config(config):
    return FlowCalibration(config)
