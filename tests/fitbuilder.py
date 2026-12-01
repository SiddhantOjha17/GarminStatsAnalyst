"""Minimal FIT *writer* for tests (fitdecode only reads). Field numbers/scales come from the FIT profile that fitdecode ships."""
import struct
from datetime import datetime, timedelta, timezone

import fitdecode.profile as P

FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
INVALID = {"enum": 0xFF, "u8": 0xFF, "u16": 0xFFFF, "u32": 0xFFFFFFFF, "s32": 0x7FFFFFFF}


def _ts(dt: datetime) -> int:
    return int((dt - FIT_EPOCH).total_seconds())


def _enum(type_name: str, name: str) -> int:
    for k, v in P.FIELD_TYPES[type_name].enum.items():
        if v == name:
            return k
        if k == name:
            return v
    raise KeyError(f"{type_name}.{name}")


def _defn(local: int, global_num: int, fields) -> bytes:
    b = bytes([0x40 | local, 0, 0]) + struct.pack("<H", global_num) + bytes([len(fields)])
    for num, size, base in fields:
        b += bytes([num, size, base])
    return b


def _wrap(messages: bytes) -> bytes:
    header = struct.pack("<BBHI4sH", 14, 0x20, 2132, len(messages), b".FIT", 0)
    return header + messages + struct.pack("<H", 0)


def make_fit(start_utc: datetime, file_type: str = "activity", sport: str = "running", sub_sport: str = "generic",
             duration_s: float = 1800, distance_m: float | None = 5000, avg_hr: int | None = 150, max_hr: int | None = 170,
             calories: int | None = 300, load: float | None = 60.0, te: float | None = 3.0, tae: float | None = 1.0,
             zones=(0, 60, 300, 900, 500, 40, 0), offset: timedelta = timedelta(hours=5, minutes=30)) -> bytes:
    msgs = _defn(0, 0, [(0, 1, 0x00), (4, 4, 0x86)])
    msgs += bytes([0]) + struct.pack("<BI", _enum("file", file_type), _ts(start_utc))
    if file_type != "activity":
        return _wrap(msgs)
    end = start_utc + timedelta(seconds=duration_s)
    u8 = lambda v, scale=1: INVALID["u8"] if v is None else int(round(v * scale))
    msgs += _defn(1, 18, [(2, 4, 0x86), (5, 1, 0x00), (6, 1, 0x00), (7, 4, 0x86), (8, 4, 0x86), (9, 4, 0x86), (11, 2, 0x84),
                          (16, 1, 0x02), (17, 1, 0x02), (24, 1, 0x02), (137, 1, 0x02), (168, 4, 0x85), (253, 4, 0x86), (254, 2, 0x84)])
    msgs += bytes([1]) + struct.pack(
        "<IBBIIIHBBBBiIH", _ts(start_utc), _enum("sport", sport), _enum("sub_sport", sub_sport),
        int(duration_s * 1000), int(duration_s * 1000),
        INVALID["u32"] if distance_m is None else int(distance_m * 100),
        INVALID["u16"] if calories is None else calories,
        u8(avg_hr), u8(max_hr), u8(te, 10), u8(tae, 10),
        INVALID["s32"] if load is None else int(load * 65536), _ts(end), 0)
    msgs += _defn(2, 216, [(0, 2, 0x84), (1, 2, 0x84), (2, 28, 0x86)])
    msgs += bytes([2]) + struct.pack("<HH7I", 18, 0, *[int(z * 1000) for z in zones])
    msgs += _defn(3, 34, [(253, 4, 0x86), (5, 4, 0x86), (0, 4, 0x86)])
    msgs += bytes([3]) + struct.pack("<III", _ts(end), _ts(end + offset), int(duration_s * 1000))
    return _wrap(msgs)
