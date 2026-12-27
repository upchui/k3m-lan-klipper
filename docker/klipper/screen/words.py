"""Klipper's errors in words that the screen knows.

The screen looks for certain words of GoKlipper in each error. It opens a window if it finds
them, and else shows nothing, or waits forever. So the known words go in front.
"""
import re

# Each: what the command or Klipper's message contains, and the known words
COMMANDS = (
    (r"LEVIQ_", "automatic leveling failed"),
    (r"HEATER=extruder", "pid_calibrate extruder interrupted"),
    (r"HEATER=heater_bed", "pid_calibrate heater_bed interrupted"),
    (r"AXIS=x\b", "cali_x:Invalid lis2dw12 id"), (r"AXIS=y\b", "cali_y:Invalid lis2dw12 id"),
    (r"\bG28 X", "No trigger on x after full movement"),
    (r"\b(?:G28 Y|HOME_Y|HOME_XY)", "No trigger on y after full movement"),
    (r"\bG28", "No trigger on z after full movement"))
MESSAGES = (
    # The second motor of an axis is y1 for Klipper
    (r"No trigger on ([xyz])1 after", r"No trigger on \1 after full movement"),
    (r"Error during homing ([xyz])", r"No trigger on \1 after full movement"),
    (r"Extrude below minimum temp", "Extruder must heat up first"),
    (r"Heater (extruder|heater_bed) not heating", r"\1 heating error"),
    (r"Sensor '(extruder|heater_bed)' temperature", r"\1 ADC out of range"))
KNOWN = re.compile(r"No trigger on ([xyz]|probe) after|Move out of range|Must home axis first|"
                   r"Homing failed due to|Probe samples exceed samples_tolerance")


def message(text):
    """For the state of Klipper and of a print."""
    for pattern, words in MESSAGES:
        found = re.search(pattern, text)
        if found:
            return "%s: %s" % (found.expand(words), text)
    return text


def answer(command, text):
    """For a command that has failed."""
    known = message(text)
    # Leveling and PID only know the words for their own end
    if (known != text or KNOWN.search(text)) and not re.search(r"LEVIQ_|HEATER=", command):
        return known
    return next((words + ": " for pattern, words in COMMANDS
                 if re.search(pattern, command, re.I)), "") + known
