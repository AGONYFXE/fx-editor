"""Other people's PCs: which graphics card is used, and the encoders of NVIDIA and AMD."""
import subprocess
import unittest
import winreg
from unittest import mock

from tests.editor import FFMPEG, clean_up

from app.common import graphics
from app.common.graphics import Card, best, built_in, prefer_fast_card
from app.export import encoders
from app.export.encoders import Encoders, describe, old_driver, order
from app.export.formats import HARDWARE, video_args
from app.export.render import _MIDDLE
from app.interpolation.gpus import Gpus
from app.interpolation.preview import _ENCODERS

GB = 1024 ** 3
OLD = ("[h264_nvenc @ 0] Driver does not support the required nvenc API version. Required: 13.0 Found: 12.1\n"
       "[h264_nvenc @ 0] The minimum required Nvidia driver for nvenc is 570.0 or newer\n")


class Cards(unittest.TestCase):
    def test_built_in_or_not(self):
        for name in ("AMD Radeon(TM) Graphics", "AMD Radeon Graphics", "AMD Radeon 780M Graphics", "AMD Radeon(TM) 890M",
                     "AMD Radeon(TM) Vega 8 Graphics", "AMD Radeon RX Vega 10 Graphics", "Intel(R) UHD Graphics 770",
                     "Intel(R) Iris(R) Xe Graphics", "Intel(R) Arc(TM) Graphics"):
            self.assertTrue(built_in(name), name)
        for name in ("NVIDIA GeForce RTX 4060 Laptop GPU", "NVIDIA GeForce GTX 1060 6GB", "AMD Radeon RX 9070 XT", "AMD Radeon RX 580",
                     "AMD Radeon RX 7600M XT", "Radeon RX Vega", "AMD Radeon Pro W6600", "Intel(R) Arc(TM) A770 Graphics", "Intel(R) Arc(TM) B580 Graphics"):
            self.assertFalse(built_in(name), name)

    def test_the_best_one(self):
        laptop = (Card(0, "Intel(R) Iris(R) Xe Graphics", "Intel", GB // 8), Card(1, "NVIDIA GeForce RTX 4060 Laptop GPU", "NVIDIA", 8 * GB))
        generous = (Card(0, "AMD Radeon 780M Graphics", "AMD", 16 * GB), Card(1, "NVIDIA GeForce RTX 3050 Laptop GPU", "NVIDIA", 4 * GB))
        two = (Card(0, "NVIDIA GeForce GTX 1060 6GB", "NVIDIA", 6 * GB), Card(1, "NVIDIA GeForce RTX 4090", "NVIDIA", 24 * GB))
        for cards, number in ((laptop, 1), (generous, 1), (two, 1), (two[::-1], 1), (laptop[:1], 0)):
            with mock.patch.object(graphics, "cards", return_value=cards):
                self.assertEqual(best().number, number)
                gpus = Gpus()  # Vulkan counts them in another order
                gpus.names = {9 - card.number: card.name for card in cards}
                self.assertEqual(gpus.automatic(), 9 - number)
        with mock.patch.object(graphics, "cards", return_value=()):
            self.assertIsNone(best())

    def test_windows_answers(self):
        self.assertTrue(all(card.name for card in graphics.cards()))

    def test_fast_card_is_asked_for_once(self):
        program = r"C:\Nowhere\FXEditorTest.exe"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, graphics._PREFERENCES) as key:
            try:
                prefer_fast_card(program)
                self.assertEqual(winreg.QueryValueEx(key, program)[0], "GpuPreference=2;")
                winreg.SetValueEx(key, program, 0, winreg.REG_SZ, "GpuPreference=1;")
                prefer_fast_card(program)
                self.assertEqual(winreg.QueryValueEx(key, program)[0], "GpuPreference=1;", "the user's choice stays")
            finally:
                winreg.DeleteValue(key, program)


class Encoding(unittest.TestCase):
    def tearDown(self):
        encoders._known = None

    def check(self, *working, problem: str = "") -> Encoders:
        def works(encoder, problems):
            if encoder.endswith("_nvenc") and problem:
                problems.append(problem)
            return encoder in working
        result = Encoders()
        with mock.patch.object(encoders, "_works", works):
            result._check()
        return result

    def test_order(self):
        self.assertEqual(order("h264"), ["h264_nvenc", "h264_amf", "libx264"])
        nvidia = self.check("h264_nvenc", "hevc_nvenc")  # a card before RTX 40 has no AV1
        self.assertEqual([nvidia.choices(codec) for codec in ("h264", "av1", "vp9")], [["h264_nvenc", "libx264"], ["libsvtav1"], ["libvpx-vp9"]])
        self.assertEqual(order("h264"), ["h264_nvenc", "libx264"])
        self.assertEqual(self.check("h264_amf").choices("h264"), ["h264_amf", "libx264"])
        self.assertEqual(self.check("h264_amf", "h264_nvenc").choices("h264")[0], "h264_nvenc")
        self.assertIn("NVIDIA", describe("av1_nvenc"))

    def test_old_driver(self):
        self.assertEqual(old_driver(OLD), "570.0")
        self.assertEqual(self.check(problem=OLD).driver_needed, "570.0")
        self.assertEqual(self.check(problem="Cannot load nvcuda.dll").driver_needed, "")

    def test_ffmpeg_knows_every_option(self):
        """Also without such a card: then only the driver is missing."""
        tries = [video_args(encoder, quality, ten) for pair in HARDWARE.values() for encoder in pair for quality in (0, 2) for ten in (False, True)]
        tries += [["-c:v", name, *options] for name, options in _MIDDLE.items()] + list(_ENCODERS.values())
        for args in tries:
            result = subprocess.run([FFMPEG, "-nostdin", "-loglevel", "warning", "-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=0.2", *args, "-f", "null", "-"],
                                    capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
            with self.subTest(args=args):
                for bad in ("Unrecognized", "Option not found", "not found for", "Undefined constant", "Unable to parse", "has not been used", "out of range"):
                    self.assertNotIn(bad, result.stderr)
                if result.returncode:
                    self.assertRegex(result.stderr, r"Cannot load (nvcuda|nvEncodeAPI64|amfrt64)|No capable devices|DLL amfrt64|minimum required Nvidia|not support|unsupported")


def tearDownModule():
    clean_up()


if __name__ == "__main__":
    unittest.main()
