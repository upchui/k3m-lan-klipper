"""Reads the emulated printer's shared memory, see mcu/world.h."""
import ctypes as c
import mmap

MAGIC = 0x4d334b05
PATH_POINTS = 1 << 19
AXES = "x", "y", "y1", "z", "e"


class Axis(c.Structure):
    _fields_ = [("pos", c.c_double), ("min", c.c_double), ("max", c.c_double),
                ("lost", c.c_double), ("steps", c.c_int64),
                ("enabled", c.c_int32), ("stalled", c.c_int32)]


class Heater(c.Structure):
    _fields_ = [("temp", c.c_double), ("duty", c.c_double), ("last_on", c.c_double),
                ("on", c.c_int32), ("pad", c.c_int32)]


class Mcu(c.Structure):
    _fields_ = [("time", c.c_double), ("lag", c.c_double), ("load", c.c_double),
                ("resets", c.c_uint32), ("running", c.c_uint32),
                ("rx_bytes", c.c_uint32), ("tx_bytes", c.c_uint32)]


class World(c.Structure):
    _fields_ = [("magic", c.c_uint32), ("size", c.c_uint32),
                ("axis", Axis * len(AXES)), ("bed", Heater), ("nozzle", Heater),
                ("part_fan", c.c_double), ("nozzle_fan", c.c_double),
                ("board_fan", c.c_double), ("strain", c.c_double),
                ("max_strain", c.c_double), ("pressure", c.c_double),
                ("softness", c.c_double), ("flow_force", c.c_double),
                ("probe_wire", c.c_int32),
                ("filament", c.c_int32), ("fed", c.c_double), ("mcu", Mcu * 2),
                ("path_head", c.c_uint32), ("color", c.c_uint32),
                ("path", c.c_float * 4 * PATH_POINTS)]


class WorldV2(World):
    """The Kobra 3 Max V2 has more, behind the same."""
    _fields_ = [("cuts", c.c_uint32), ("knife", c.c_int32)]


def attach(path):
    with open(path, "r+b") as f:
        size = f.seek(0, 2)
        kind = WorldV2 if size == c.sizeof(WorldV2) else World
        world = kind.from_buffer(mmap.mmap(f.fileno(), c.sizeof(kind)))
    if world.magic != MAGIC or world.size != size:
        raise RuntimeError("%s has another layout or is not ready" % path)
    return world


def plain(value):
    """Structures and arrays as what JSON can take."""
    if isinstance(value, c.Structure):
        fields = [name for kind in reversed(type(value).__mro__) for name, _ in vars(kind).get("_fields_", ())]
        return {name: plain(getattr(value, name)) for name in fields
                if name not in ("pad", "path", "magic", "size")}
    if isinstance(value, c.Array):
        return [plain(v) for v in value]
    return round(value, 4) if isinstance(value, float) else value
