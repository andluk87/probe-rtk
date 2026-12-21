import unittest, struct
from probe.analyzer import Analyzer, crc


def packet(cc=0, size=188):
    return bytes([71, 1, 1, 16 + cc]) + bytes(size - 4)


class TestTS(unittest.TestCase):
    def setUp(self):
        self.a = Analyzer(dict(id="test", protocol="udp"))
        self.t = self.a.start

    def send(self, b):
        self.t += 0.01
        self.a.packet(b, "127.0.0.1", self.t)

    def test_204_cc_wrap(self):
        self.send(packet(15, 204) + packet(0, 204) + packet(2, 204))
        r = self.a.report(self.t)
        self.assertEqual((r["packets"], r["cc"], r["status"]), (3, 1, "Critical"))

    def test_crc(self):
        pat = bytes.fromhex("00 b0 0d 0001 c10000 0001 ef00")
        pat += crc(pat).to_bytes(4, "big")
        self.send((bytes.fromhex("47 40 00 10 00") + pat).ljust(188, b"\xff"))
        self.assertEqual(self.a.pat, {3840: 1})
        self.send(
            (bytes.fromhex("47 40 00 11 00") + pat[:-1] + bytes([pat[-1] ^ 1])).ljust(
                188, b"\xff"
            )
        )
        self.assertEqual(self.a.report(self.t)["CRC_error"], 1)

    def test_rtp(self):
        self.a.c["protocol"] = "rtp"
        for seq in [65535, 0, 2, 2, 1]:
            self.send(struct.pack("!BBHII", 128, 33, seq, 0, 1) + packet())
        r = self.a.report(self.t)
        self.assertEqual((r["loss"], r["duplicate"], r["reordered"]), (1, 1, 1))

    def test_sync(self):
        self.send(bytes(188))
        self.assertIn("Sync_byte_error", self.a.report(self.t)["errors"])

    def test_timeout(self):
        self.assertIn("No Signal", self.a.report(self.t + 4)["errors"])
