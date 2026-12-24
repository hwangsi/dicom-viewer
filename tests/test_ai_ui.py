"""AI panel inside the real viewer window, off screen, with synthetic CT."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(Path(__file__).parent), str(ROOT)]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_home = tempfile.TemporaryDirectory()
os.environ["APPDATA"] = os.environ["HOME"] = os.environ["XDG_CONFIG_HOME"] = _home.name

import synth
import dicom_viewer as dv
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel

import ai_provider
import ai_roi

BOX = (30, 50, 16, 12)       # where synth puts the 300 HU target
N, TARGET = 12, 4            # descending series: viewer index 4 is frame 8


def setUpModule():
    global app, tmp
    app = QApplication.instance() or QApplication([])
    tmp = tempfile.TemporaryDirectory()
    synth.write_series(Path(tmp.name) / "a", N, descending=True, target=(TARGET, BOX))
    synth.write_series(Path(tmp.name) / "b", N, descending=True, target=(TARGET, BOX))


def tearDownModule():
    dv._shutdown_pools()
    tmp.cleanup()


class FakeProvider(ai_provider.Provider):
    """Answers with the given findings; waits for `gate` first when set."""
    name, external, url = "claude", True, "https://example.invalid"

    def __init__(self, findings=None, error=None, gate=None):
        self.findings, self.error, self.gate = findings, error, gate
        self.requests = []

    def analyze(self, request, cancelled=lambda: False):
        self.requests.append(request)
        if self.gate:
            self.gate.wait(5)
        if self.error:
            raise self.error
        usage = {"input": 1308, "output": 1000, "cached": 0, "reasoning": 0}
        return ai_provider.ProviderResult(json.dumps({
            "schema_version": "1.0", "request_id": request.request_id, "series_id": "S01",
            "review_scope": "selected", "report_draft": "draft", "limitations": [],
            "findings": self.findings}), usage)


def f(fid="F01", frame=N - TARGET, box=BOX, priority=3):
    return {"id": fid, "label": fid, "priority": priority, "frame_1based": frame,
            "frame_range_1based": [frame, frame] if frame else None,
            "bbox_xywh": list(box) if box else None}


class Ui(unittest.TestCase):
    def setUp(self):
        self.win = dv.DicomViewer()
        self.win.resize(1400, 900)
        self.win._load_path(str(Path(tmp.name) / "a"))
        self.win._toggle_ai_panel()
        self.ai = self.win._ai_panel
        self.assertIsNotNone(self.ai)
        self.ai._confirm = lambda *a: True
        self.ai.scope.setCurrentIndex(2)
        self.ai.first.setValue(1)
        self.ai.last.setValue(N)
        app.processEvents()

    def tearDown(self):
        self.win.close()
        self.win.deleteLater()
        app.processEvents()

    @property
    def panel(self):
        return self.win.viewer_grid.active_panel

    def wait(self, cond, seconds=5):
        end = time.monotonic() + seconds
        while not cond() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        self.assertTrue(cond())

    def analyse(self, provider):
        self.ai._provider = lambda: provider
        self.ai.model.setCurrentText("claude-opus-5-6")
        self.ai.run()
        self.wait(lambda: self.ai._job is None)
        return self.ai.overlay.candidates

    def at(self, col, row):
        x, y = self.panel._image_to_screen(row, col)
        return QPoint(round(x), round(y))

    def drag(self, a, b, button=Qt.MouseButton.LeftButton):
        QTest.mousePress(self.panel, button, pos=a)
        QTest.mouseMove(self.panel, (a + b) / 2)
        QTest.mouseMove(self.panel, b)
        QTest.mouseRelease(self.panel, button, pos=b)

    # ── review workflow ─────────────────────────────────────
    def test_mock_workflow(self):
        self.ai.provider.setCurrentIndex(0)
        self.ai._confirm = lambda *a: self.fail("mock must not ask to send")
        before = self.log_lines()
        self.ai.run()
        self.assertFalse(self.ai.run_button.isEnabled())
        self.wait(lambda: self.ai._job is None and self.ai.list.count() == 3)
        self.assertEqual(self.log_lines(), before)
        line = self.ai.list.fontMetrics().height()
        self.assertGreater(self.ai.list.visualItemRect(self.ai.list.item(0)).height(), 2 * line)
        self.assertIn("[모의", self.ai.draft.toPlainText())
        self.ai.list.setCurrentRow(2)            # no location: must not move the view
        idx = self.panel.idx
        self.ai.set_status(ai_roi.APPROVED)
        self.assertEqual((self.panel.idx, self.panel._annotations), (idx, []))

    def test_select_goes_to_original_slice_and_draws_there(self):
        self.panel.idx = 0
        self.panel._render()
        self.analyse(FakeProvider([f()]))
        self.assertEqual(self.panel.idx, 0)
        self.ai.list.setCurrentRow(0)
        self.assertEqual(self.panel.idx, TARGET)
        self.panel.zoom = 1.7
        self.panel._pan_offset_x = 15
        self.panel._make_display()
        img = self.panel.grab().toImage()
        x, y, w, h = BOX
        a, b = self.at(x, y), self.at(x + w, y + h)

        def pink(px, py):
            c = img.pixelColor(px, py)
            return c.red() > 200 and c.green() < 160 and c.blue() > 150
        for corner in (a, b, QPoint(a.x(), b.y()), QPoint(b.x(), a.y())):
            self.assertTrue(any(pink(corner.x() + i, corner.y() + j)
                                for i in range(-3, 4) for j in range(-3, 4)))
        self.panel.idx = 0
        self.panel._render()
        self.assertEqual(self.ai.overlay.visible_on(self.panel), [])

    def test_approve_measures_target_and_can_be_undone(self):
        c, = self.analyse(FakeProvider([f()]))
        self.ai.list.setCurrentRow(0)
        self.ai.set_status(ai_roi.APPROVED)
        item, = self.panel._annotations
        self.assertEqual((item["type"], item["p1"], item["p2"]), ("roi", (50, 30), (62, 46)))
        self.assertGreater(item["stats"]["mean"], 280)
        self.assertEqual(self.ai.overlay.visible_on(self.panel), [])
        self.win._change_layout("1x2")
        app.processEvents()
        self.ai.set_status(ai_roi.EXCLUDED)
        self.assertFalse(any(p._annotations for p in self.win.viewer_grid.panels))
        self.ai.set_status(ai_roi.PENDING)
        self.assertEqual(c.status, "pending")

    def test_selection_without_current_row(self):
        c, = self.analyse(FakeProvider([f()]))
        self.ai.list.item(0).setSelected(True)       # what screen readers and UIA do
        self.assertIs(self.ai.overlay.selected, c)
        self.assertTrue(self.ai.buttons["approve"].isEnabled())

    def test_edit_box(self):
        c, = self.analyse(FakeProvider([f()]))
        self.ai.list.setCurrentRow(0)
        x, y, w, h = BOX
        top = self.at(x + w / 2, y)
        self.drag(top, self.at(x + w / 2 + 10, y - 6))
        self.assertEqual([round(v) for v in c.box], [40, 44, 16, 12])
        self.assertIn("위치 수정됨", self.ai.list.item(0).text())
        self.drag(self.at(56, 56), self.at(66, 60))
        self.assertEqual([round(v) for v in c.box], [40, 44, 26, 16])
        self.drag(self.at(53, 44), self.at(53, 1))         # stays inside the image
        self.assertGreaterEqual(c.box[1], 0)
        self.assertEqual(c.box[3], 16)
        self.ai.reset_box()
        self.assertEqual(tuple(c.box), BOX)

    def test_wl_drag_still_works_inside_box(self):
        c, = self.analyse(FakeProvider([f(box=(20, 20, 80, 60))]))
        self.ai.list.setCurrentRow(0)
        wl, ww = self.panel.wl, self.panel.ww
        self.drag(self.at(60, 50), self.at(75, 60), Qt.MouseButton.LeftButton)
        self.drag(self.at(60, 50), self.at(75, 60), Qt.MouseButton.RightButton)
        self.assertNotEqual((wl, ww), (self.panel.wl, self.panel.ww))
        self.assertFalse(c.moved)

    def test_manual_roi_and_clear_do_not_touch_candidates(self):
        c, = self.analyse(FakeProvider([f()]))
        self.ai.list.setCurrentRow(0)
        self.win._set_annotation_tool("roi")
        self.drag(self.at(30, 50), self.at(46, 62))
        self.assertEqual(len(self.panel._annotations), 1)
        self.assertFalse(c.moved)
        self.win._clear_all_annotations()
        self.assertEqual((self.panel._annotations, len(self.ai.overlay.candidates)), ([], 1))
        self.win._set_annotation_tool("none")

    def test_group_sync_ignores_candidates(self):
        self.win._change_layout("1x2")
        app.processEvents()
        self.analyse(FakeProvider([f()]))
        for p in self.win.viewer_grid.panels:
            self.win.sync_manager.ctrl_add(p)
        self.ai.list.setCurrentRow(0)
        x, y, w, _h = BOX
        self.drag(self.at(x + w / 2, y), self.at(x + w / 2 + 5, y))
        self.assertEqual([p._annotations for p in self.win.viewer_grid.panels], [[], []])
        self.ai.set_status(ai_roi.APPROVED)
        self.assertEqual(sum(len(p._annotations) for p in self.win.viewer_grid.panels), 1)

    def test_hide_panel_hides_boxes(self):
        self.analyse(FakeProvider([f()]))
        self.ai.list.setCurrentRow(0)
        self.assertEqual(len(self.ai.overlay.visible_on(self.panel)), 1)
        self.win._toggle_ai_panel()
        app.processEvents()
        self.assertEqual(self.ai.overlay.visible_on(self.panel), [])
        self.win._toggle_ai_panel()
        app.processEvents()
        self.assertEqual(len(self.ai.overlay.visible_on(self.panel)), 1)

    # ── failure paths ───────────────────────────────────────
    def test_empty_is_not_normal(self):
        self.analyse(FakeProvider([]))
        self.assertIn("정상이라는 뜻이 아닙니다", self.ai.status.text())

    def test_bad_box_keeps_text(self):
        c, = self.analyse(FakeProvider([f(box=(120, 0, 20, 5))]))
        self.assertIsNone(c.box)
        self.assertIn("위치 오류", self.ai.list.item(0).text())
        self.ai.list.setCurrentRow(0)
        self.assertEqual(self.panel.idx, TARGET)

    def test_cancel_drops_late_answer_but_logs_it(self):
        gate = threading.Event()
        p = FakeProvider([f()], gate=gate)
        self.ai._provider = lambda: p
        self.ai.model.setCurrentText("claude-opus-5-6")
        self.ai.run()
        self.wait(lambda: p.requests)
        self.ai.cancel()
        self.assertTrue(self.ai.run_button.isEnabled())
        gate.set()
        self.wait(lambda: self.ai._records)
        self.assertEqual(self.ai.overlay.candidates, [])
        self.assertEqual(self.ai._records[0]["status"], "cancelled")
        self.assertGreater(self.ai._records[0]["cost_usd"], 0)

    def test_study_switch_drops_late_answer(self):
        gate = threading.Event()
        p = FakeProvider([f()], gate=gate)
        self.ai._provider = lambda: p
        self.ai.model.setCurrentText("claude-opus-5-6")
        self.ai.run()
        self.wait(lambda: p.requests)
        before = self.log_lines()
        self.win._load_path(str(Path(tmp.name) / "b"))
        gate.set()
        self.wait(lambda: self.log_lines() == before + 1)
        app.processEvents()
        self.assertEqual((self.ai.overlay.candidates, self.ai._records), ([], []))

    def log_lines(self):
        p = Path(self.ai._usage_log)
        return len(p.read_text("utf-8").splitlines()) if p.exists() else 0

    def test_study_switch_clears_results_reload_keeps_them(self):
        self.analyse(FakeProvider([f()]))
        self.win._load_path(str(Path(tmp.name) / "a"))
        self.assertEqual(len(self.ai.overlay.candidates), 1)
        self.win._load_path(str(Path(tmp.name) / "b"))
        self.assertEqual((self.ai.overlay.candidates, self.ai.draft.toPlainText()), ([], ""))

    def test_provider_error_and_usage_log(self):
        err = ai_provider.ProviderError("incomplete", "max_output_tokens",
                                        {"input": 1308, "output": 8000, "cached": 0,
                                         "reasoning": 0}, 1)
        self.assertEqual(self.analyse(FakeProvider(error=err)), [])
        self.assertIn("정상 판정이 아닙니다", self.ai.status.text())
        last = json.loads(Path(self.ai._usage_log).read_text("utf-8").splitlines()[-1])
        self.assertEqual((last["status"], last["retries"], last["images"]), ("incomplete", 1, N))
        self.assertNotIn("SYNTH", json.dumps(last))

    def test_nothing_sent_without_confirmation_or_with_identifiers(self):
        p = FakeProvider([f()])
        self.ai._confirm = lambda *a: False
        self.analyse(p)
        self.ai._confirm = lambda *a: True
        self.ai.purpose.setText("syn00123 follow-up")
        self.analyse(p)
        self.assertEqual(p.requests, [])

    def choose(self, name):
        self.ai.provider.setCurrentIndex(self.ai.provider.findData(name))

    def test_missing_key(self):
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY"):
            os.environ.pop(name, None)
        for name, env in (("openai", "OPENAI_API_KEY"), ("claude", "ANTHROPIC_API_KEY")):
            self.choose(name)
            self.ai.run()
            self.assertIsNone(self.ai._job)
            self.assertIn(env, self.ai.status.text())

    def test_each_provider_keeps_its_model_and_key(self):
        self.choose("openai")
        self.assertEqual(self.ai._model_id(), "gpt-6.3-astra")
        self.ai.model.setCurrentText("gpt-6.2-sol")
        self.ai._keys["openai"] = "sk-openai"
        self.choose("claude")
        self.assertEqual(self.ai._model_id(), "claude-opus-5-6")
        os.environ.pop("ANTHROPIC_API_KEY", None)
        self.assertIsNone(self.ai._provider())        # the OpenAI key is not reused
        self.assertFalse(self.ai.server.isVisibleTo(self.ai))
        self.choose("openai")
        self.assertEqual(self.ai._model_id(), "gpt-6.2-sol")
        self.assertEqual(self.ai._provider()._key, "sk-openai")

    def local(self, *replies, **server):
        """Switch to MedGemma on a stand-in server; returns it once searched."""
        from test_ai_core import _Server
        srv = _Server(*replies, **server)
        self.addCleanup(srv.__exit__)
        self.ai.server.setCurrentText(srv.url)
        self.choose("medgemma")
        self.wait(lambda: self.ai._find_job is None)
        return srv

    LM_STUDIO = {"/api/v1/models": {"models": [
        {"type": "llm", "key": "other", "display_name": "Qwen", "capabilities": {"vision": True}},
        {"type": "llm", "key": "0f/bf16", "display_name": "Medgemma 2 26B",
         "capabilities": {"vision": True}}]}}

    def test_medgemma_on_this_computer(self):
        from test_ai_core import chat, local_answer
        self.ai._confirm = lambda *a: self.fail("nothing leaves this computer")
        srv = self.local(chat(local_answer()), chat(local_answer()), get=self.LM_STUDIO)
        self.assertEqual((self.ai.model.currentText(), self.ai._model_id()),
                         ("Medgemma 2 26B", "0f/bf16"))
        self.ai.run()
        self.wait(lambda: self.ai._job is None)
        self.assertEqual(srv.requests[0][1]["model"], "0f/bf16")
        self.assertEqual(len(self.ai.overlay.candidates), 1)
        self.assertEqual(self.ai.overlay.candidates[0].box, [32, 48, 16, 24])   # 128 x 96
        self.assertNotIn("MedGemma 2가 아닌", self.ai.status.text())
        self.assertIn("API 비용 없음", self.ai.usage.text())
        rec = json.loads(Path(self.ai._usage_log).read_text("utf-8").splitlines()[-1])
        self.assertEqual((rec["provider"], rec["model_name"], rec["cost_usd"]),
                         ("medgemma", "Medgemma 2 26B", 0.0))
        self.assertEqual(dv._read_settings()["ai_panel"],
                         {"server": srv.url + "/v1", "model": "0f/bf16"})
        self.ai.model.setCurrentText("Qwen")
        self.ai.run()
        self.wait(lambda: self.ai._job is None)
        self.assertEqual(srv.requests[1][1]["model"], "other")
        self.assertIn("MedGemma 2가 아닌", self.ai.status.text())

    def test_medgemma_missing_or_blind(self):
        self.local(get={"/v1/models": {"data": [{"id": "qwen"}]}})
        self.assertEqual(self.ai._model_id(), "")        # never picks another model
        self.ai.run()
        self.assertIsNone(self.ai._job)
        self.assertIn("MedGemma 2가 없습니다", self.ai.status.text())
        blind = json.loads(json.dumps(self.LM_STUDIO))
        blind["/api/v1/models"]["models"][1]["capabilities"]["vision"] = False
        self.choose("mock")
        self.local(get=blind)
        self.ai.find_models()
        self.wait(lambda: self.ai._find_job is None)
        self.assertIn("mmproj", self.ai.status.text())

    def test_models_with_the_same_name(self):
        twins = {"/api/v1/models": {"models": [
            {"type": "llm", "key": k, "display_name": "Medgemma 2"} for k in ("a", "b")]}}
        self.local(get=twins)
        self.ai.model.setCurrentIndex(1)
        self.assertEqual(self.ai._model_id(), "b")

    def test_new_server_needs_a_new_search_and_its_own_key(self):
        from test_ai_core import _Server, chat, local_answer
        self.local(get=self.LM_STUDIO)
        self.ai._keys[self.ai._key_id()] = "sk-first"
        self.assertEqual(self.ai._provider()._key, "sk-first")
        with _Server(chat(local_answer()), get={"/v1/models": {"data": [
                {"id": "medgemma-2-x"}]}}) as other:
            self.ai.server.setCurrentText(other.url)
            self.assertEqual(self.ai._provider()._key, "")
            self.ai.run()                  # searches instead of using the old model
            self.wait(lambda: self.ai._find_job is None)
            self.assertEqual((other.requests, self.ai._model_id()), ([], "medgemma-2-x"))
            self.ai.run()
            self.wait(lambda: self.ai._job is None)
            self.assertEqual(other.requests[0][1]["model"], "medgemma-2-x")

    def test_medgemma_server_states(self):
        self.local(get={"/api/v1/models": (401, {"error": {"message": "x"}})})
        self.assertIn("API 키를 요구", self.ai.status.text())
        self.ai.server.setCurrentText("127.0.0.1:9")
        self.ai.find_models()
        self.wait(lambda: self.ai._find_job is None)
        self.assertIn("연결하지 못했습니다", self.ai.status.text())
        self.ai.server.setCurrentText("ftp://x")
        self.ai.find_models()
        self.assertIn("주소", self.ai.status.text())

    def test_medgemma_on_another_computer_asks_first(self):
        asked = []
        self.ai._confirm = lambda req, provider: asked.append(provider.url)
        self.ai._local_models = [ai_provider.LocalModel("m", "MedGemma 2")]
        self.ai._local_url = "http://192.0.2.1:1234/v1"
        self.ai.server.setCurrentText("192.0.2.1:1234")
        self.choose("medgemma")
        self.ai.model.setCurrentText("m")
        self.ai.run()
        self.wait(lambda: self.ai._job is None)
        self.assertEqual(asked, ["http://192.0.2.1:1234/v1"])
        self.assertEqual(self.ai.overlay.candidates, [])

    def test_preview_of_every_provider(self):
        from ai_panel import PreviewDialog
        p = FakeProvider([f()])
        self.analyse(p)
        req = p.requests[0]
        for provider, words in (
                (ai_provider.OpenAIProvider("k"), ("api.openai.com", "30일")),
                (ai_provider.ClaudeProvider("k"), ("api.anthropic.com", "30일")),
                (ai_provider.LocalProvider("10.0.0.2:1234"), ("10.0.0.2", "API 비용 없음"))):
            d = PreviewDialog(req, provider, self.ai.pricing, self.ai.tr,
                              self.ai._cost_text, [], self.win)
            text = "\n".join(w.text() for w in d.findChildren(QLabel))
            for word in words:
                self.assertIn(word, text)
            self.assertIn("Report", d.text.toPlainText())

    def test_preview_gate(self):
        from ai_panel import PreviewDialog
        p = FakeProvider([f()])
        self.analyse(p)
        d = PreviewDialog(p.requests[0], p, self.ai.pricing, self.ai.tr,
                          self.ai._cost_text, [], self.win)
        self.assertFalse(d.send.isEnabled() or d.checks[0].isEnabled())
        for v in range(1, N + 1):
            d.slider.setValue(v)
        for c in d.checks:
            self.assertFalse(d.send.isEnabled())
            c.setChecked(True)
        self.assertTrue(d.send.isEnabled())
        self.assertFalse(d.image.pixmap().isNull())
        self.assertNotIn("SYN", d.text.toPlainText())

    def test_languages(self):
        import ai_panel
        self.assertEqual(ai_panel._T["ko"].keys(), ai_panel._T["en"].keys())
        self.analyse(FakeProvider([f()]))
        for lang in ("en", "ja", "ko"):
            self.win._switch_lang(lang)
        self.assertEqual(self.ai.run_button.text(), "분석")


class Optional(unittest.TestCase):
    def test_viewer_runs_without_ai_modules(self):
        code = ("import sys; sys.modules['ai_panel'] = None\n"
                "import dicom_viewer as d\n"
                "from PyQt6.QtWidgets import QApplication\n"
                "a = QApplication([]); w = d.DicomViewer()\n"
                "assert not [m for m in sys.modules if (m.startswith('ai_') or m == 'anthropic')"
                " and sys.modules[m]]\n"
                f"w._load_path({str(Path(tmp.name) / 'a')!r}); w._toggle_ai_panel()\n"
                "assert w._ai_panel is None and w.viewer_grid.active_panel._raw_pix\n"
                "d._shutdown_pools(); print('fine')")
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                           text=True, timeout=60)
        self.assertIn("fine", r.stdout, r.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
