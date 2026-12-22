"""Hard twitches, and presets that the user makes."""
import json
import unittest
from unittest import mock

from tests.editor import clean_up, counter, press, until, wait

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox

from app.common.paths import presets_file
from app.effects.draw import values_at
from app.effects.library import make
from app.effects.model import Key
from app.effects.placing import placed
from app.effects.presets import PRESETS, presets_of
from app.effects.twitch import kick
from app.project.custom_presets import CustomPresets
from app.settings.store import Settings
from app.ui.main_window import MainWindow
from app.ui.preset_dialog import PresetDialog
from tests import test_patterns as patterns
from tests.test_effects import VIDEO

FRAME = 1 / 30
HITS = [preset for preset in PRESETS if preset.group in ("Hard Twitch", "Wild Twitch")]


def tearDownModule():
    clean_up()


class Hits(unittest.TestCase):
    setUpClass = classmethod(lambda cls: patterns.Drawn.setUpClass.__func__(cls))
    tearDownClass = classmethod(lambda cls: patterns.Drawn.tearDownClass.__func__(cls))
    draw = patterns.Drawn.draw

    def test_they_hit_at_once_and_leave_no_trace(self):
        self.assertEqual(sum(one.group == "Hard Twitch" for one in HITS), 10)
        self.assertLessEqual({one.name for one in HITS if one.kind == "twitch"}, {one.name for one in presets_of("twitch")})
        plain = self.draw(seconds=1.0)
        for preset in HITS:
            effects = placed(preset, VIDEO, 1, 1.0)
            away = [abs(self.draw(*effects, seconds=1.0 + i * FRAME) - plain).mean() for i in (-1, 0, 1, 15, 16, 45)]
            with self.subTest(preset.name):
                self.assertEqual((away[0], away[-1]), (0, 0), "before and after it is the clip itself")
                self.assertGreater(max(away[3:5] if preset.name == "Build-Up Slam" else away[1:2]), 8)
                self.assertGreater(away[2], 1)


    def test_agony_style(self):
        """As measured: a flash of one frame, then in its place after three more."""
        plain = self.draw(seconds=1.0)
        presets = {one.name: one for one in PRESETS if one.group == "Agony Style"}
        self.assertEqual(len(presets), 8)
        for name, frames in {"Scan Flash": 4, "Scan Flash Inverted": 4, "Smear Snap": 4, "Pixel Tear": 4, "Scan Tear": 5}.items():
            effects = placed(presets[name], VIDEO, 1, 1.0)
            away = [abs(self.draw(*effects, seconds=1.0 + i * FRAME) - plain).mean() for i in range(-1, 7)]
            with self.subTest(name):
                self.assertEqual((away[0], *away[frames + 1:]), (0,) * (8 - frames))
                self.assertTrue(all(one > 0.5 for one in away[1:frames]), away)
        effects = placed(presets["Negative Stutter"], VIDEO, 1, 1.0)
        away = [abs(self.draw(*effects, seconds=1.0 + i * FRAME) - plain).mean() > 0 for i in range(4, 16)]
        self.assertEqual([i for i, on in enumerate(away, 4) if on], [5, 6, 13, 14])
        self.assertGreater(abs(self.draw(*placed(presets["Slow Float"], VIDEO, 1, 1.0), seconds=3.0) - plain).mean(), 0)


class Saved(unittest.TestCase):
    def setUp(self):
        presets_file().unlink(missing_ok=True)

    def test_looks_the_same_somewhere_else(self):
        """Also what is random, at another time and speed of the clip."""
        effects = placed(next(one for one in PRESETS if one.name == "Earthquake"), VIDEO, 1, 1.0)
        flicker = make("flicker", 9).with_value("style", "strobe")
        turning = make("shake", 8).with_value("evolution", (Key(1.0, 0.0), Key(2.0, 720.0)))
        one = VIDEO.change(effects=(*effects, flicker, turning))
        self.assertTrue(CustomPresets().save("Mine", one, list(one.effects), FRAME))
        preset, = CustomPresets().all()
        for layer, begin in ((VIDEO, 2.5), (VIDEO.change(start=3.0), 4.2), (VIDEO.change(speed=2.0), 1.4)):
            begin = round(begin / FRAME) * FRAME
            two = layer.change(effects=placed(preset, layer, 1, begin))
            for i in (0, 1, 5, 12, 30):
                old, new = dict(values_at(one, 1.0 + i * FRAME)), dict(values_at(two, begin + i * FRAME))
                self.assertEqual(old.keys(), new.keys())
                for kind in old:
                    for key in ("amount", "mix"):
                        self.assertAlmostEqual(old[kind][key], new[kind][key], 3)
                    turn = "phase" if kind == "flicker" else "evolution"
                    place = [time * v["speed"] + v[turn] / 360 for time, v in (
                        (1.0 + i * FRAME - one.time_of(0.0), old[kind]), (begin + i * FRAME - two.time_of(0.0), new[kind]))]
                    self.assertAlmostEqual(*place, 3)
                if "twitch" in old:
                    self.assertGreaterEqual(kick(old["twitch"], place[0], "slide"), 0)

    def test_damaged_and_unknown(self):
        presets_file().parent.mkdir(parents=True, exist_ok=True)
        presets_file().write_text("{nonsense", encoding="utf-8")
        presets = CustomPresets()
        self.assertEqual(presets.all(), [])
        self.assertTrue(presets_file().with_suffix(".damaged.json").exists())
        layer = VIDEO.change(effects=(make("blur", 1),))
        presets.save("Soft", layer, list(layer.effects), FRAME)
        data = json.loads(presets_file().read_text(encoding="utf-8"))
        data["presets"].append({"name": "Later", "effects": [{"kind": "not there yet", "values": []}]})
        presets_file().write_text(json.dumps(data), encoding="utf-8")
        presets = CustomPresets()
        self.assertEqual([one.name for one in presets.all()], ["Soft"])
        presets.rename("Soft", "Softer")
        self.assertIn("not there yet", presets_file().read_text(encoding="utf-8"), "what it can't read stays")


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        presets_file().unlink(missing_ok=True)
        cls.window = MainWindow(Settings())
        cls.window.controls.mute_button.setChecked(True)
        cls.window.show()
        cls.window.add_files([counter("a.mp4")], 0.0)
        until(lambda: cls.window.document.project.layers, "adding")
        wait(100)
        cls.doc, cls.effects = cls.window.document, cls.window.effect_controls

    @classmethod
    def tearDownClass(cls):
        cls.window.files.forget_copy()
        cls.doc.mark_saved()
        cls.window.close()

    def menu(self) -> QMenu:
        menu = self.effects.add_button.menu().actions()[0].menu()
        self.assertEqual(menu.title(), "Custom Presets")
        menu.aboutToShow.emit()
        return menu

    def save(self, name: str, leave_out=()):
        def fill(dialog):
            self.assertFalse(dialog.save_button.isEnabled(), "it needs a name")
            for i in leave_out:
                dialog.list.item(i).setCheckState(Qt.Unchecked)
            dialog.name_box.setText(name)
            self.button = dialog.save_button.text()
            self.assertTrue(dialog.save_button.isEnabled())
            return 1
        with mock.patch.object(PresetDialog, "exec", fill):
            self.effects.save_button.click()

    def test_save_use_rename_delete(self):
        w, doc, effects = self.window, self.doc, self.effects
        self.assertFalse(effects.save_button.isEnabled())
        self.assertEqual(self.menu().actions()[0].text(), "Nothing saved yet")
        w.player.show_frame(1.0)
        for kind in ("blur", "shake", "tint"):
            effects.add(kind)
        effects._document.change_layers("x", lambda layer: layer.change(effects=tuple(
            one.with_value("amount", (Key(1.0, 5.0), Key(2.0, 90.0))) if one.kind == "shake" else one for one in layer.effects)))
        self.save("Mine & Yours", leave_out=(0,))
        self.assertEqual(self.button, "Save")
        self.assertIn("Custom Presets", w.statusBar().currentMessage())
        doc.change_layers("x", lambda layer: layer.change(effects=()))
        w.player.show_frame(3.0)
        self.menu().actions()[0].trigger()
        self.assertEqual([one.kind for one in doc.layer.effects], ["shake", "tint"])
        self.assertEqual([round(key.time, 3) for key in doc.layer.effects[0].keys("amount")], [3.0, 4.0], "from the playhead")
        press(w, "Ctrl+Z")
        self.assertEqual(doc.layer.effects, ())
        press(w, "Ctrl+Shift+Z")
        self.save("mine & yours", leave_out=(1,))
        self.assertEqual(self.button, "Replace")
        self.assertEqual([len(one.effects) for one in effects.custom.all()], [1])
        with mock.patch.object(QInputDialog, "getText", return_value=("Best", True)):
            effects.rename_preset("mine & yours")
        self.assertEqual([one.name for one in CustomPresets().all()], ["Best"], "also after a restart")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            effects.delete_preset("Best")
        self.assertEqual(self.menu().actions()[0].text(), "Best")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            effects.delete_preset("Best")
        self.assertEqual(self.menu().actions()[0].text(), "Nothing saved yet")
        self.assertEqual(w.video.canvas.problem, "")


if __name__ == "__main__":
    unittest.main()
