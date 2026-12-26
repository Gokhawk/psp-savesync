import random
import struct
import unittest

from savesync.sfo import MAX_SFO_SIZE, SfoError, parse_sfo

from .helpers import build_sfo


class SfoTest(unittest.TestCase):
    def test_all_value_types(self):
        values = {"TITLE": "Örnek ゲーム", "PARENTAL_LEVEL": 5, "SAVEDATA_PARAMS": b"\1\0\2"}
        self.assertEqual(parse_sfo(build_sfo(values)), values)

    def test_rejects_malformed(self):
        good = build_sfo({"TITLE": "Game"})
        cases = {
            "empty": b"",
            "magic": b"XPSF" + good[4:],
            "truncated": good[:-6],
            "count": good[:16] + struct.pack("<I", 0xFFFFFFFF) + good[20:],
            "key table": good[:8] + struct.pack("<I", 0xFFFFFFF0) + good[12:],
            "key offset": good[:20] + b"\xff\xff" + good[22:],
            "format": good[:22] + b"\x99\x99" + good[24:],
            "data offset": good[:32] + b"\xff\xff\xff\xff" + good[36:],
            "too large": good + b"\0" * MAX_SFO_SIZE,
        }
        for label, data in cases.items():
            with self.subTest(label), self.assertRaises(SfoError):
                parse_sfo(data)

    def test_random_damage_only_raises_sfo_error(self):
        rng = random.Random(1)
        good = build_sfo({"TITLE": "Game", "LEVEL": 1, "PARAMS": b"abcd"})
        for _ in range(5000):
            data = bytearray(good)
            for _ in range(rng.randint(1, 4)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            try:
                parse_sfo(bytes(data[: rng.randint(0, len(data))]))
            except SfoError:
                pass


if __name__ == "__main__":
    unittest.main()
