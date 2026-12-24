"""AI core without Qt: mapping, validation, export, provider, usage.

Run: python -m unittest discover -s tests"""
import http.server
import json
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

import numpy as np

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
import ai_export as ex
import ai_provider as pv
import ai_schema as sc
import ai_usage as us
import synth


def answer(**over):
    data = json.loads((Path(__file__).parent / "response_ok.json").read_text("utf-8"))
    data.update(over)
    return data


def parse(data, n=20, w=512, h=512):
    return sc.parse_response(json.dumps(data), "demo-001", "S01", n, w, h)


def finding(**over):
    return {**answer()["findings"][0], **over}


class Mapping(unittest.TestCase):
    def test_roadmap_reversed_499(self):
        s = ex.build_selection(synth.pairs(499, descending=True)[:], range(200, 300))
        self.assertEqual(s.frames[0].viewer_index, 299)
        ex_max, ex.MAX_IMAGES = ex.MAX_IMAGES, 499
        try:
            s = ex.build_selection(synth.pairs(499, descending=True), range(499))
        finally:
            ex.MAX_IMAGES = ex_max
        got = {k: s.frames[k - 1].viewer_index + 1 for k in (106, 342, 308, 284)}
        self.assertEqual(got, {106: 394, 342: 158, 308: 192, 284: 216})

    def test_forward_and_subset(self):
        p = synth.pairs(30)
        s = ex.build_selection(p, [9, 7, 8])
        self.assertEqual([f.viewer_index for f in s.frames], [7, 8, 9])
        self.assertEqual([f.number for f in s.frames], [1, 2, 3])
        self.assertEqual(s.frames[0].slice_key, str(p[7][0]))
        self.assertEqual(s.frames[0].sop_uid, p[7][1].SOPInstanceUID)
        self.assertAlmostEqual(s.slice_spacing, 1.0)
        self.assertEqual([c for c, _ in s.warnings], ["partial"])

    def test_geometry_warnings(self):
        p = synth.pairs(10)
        del p[5]
        self.assertIn("uneven_spacing", dict(ex.build_selection(p, range(9)).warnings))
        p = synth.pairs(6)
        p[3][1].ImagePositionPatient = p[2][1].ImagePositionPatient
        self.assertIn("dup_position", dict(ex.build_selection(p, range(6)).warnings))
        p = synth.pairs(6)
        del p[2][1].ImagePositionPatient
        s = ex.build_selection(p, range(6))
        self.assertIn("no_geometry", dict(s.warnings))
        self.assertEqual([f.viewer_index for f in s.frames], list(range(6)))

    def test_rejects(self):
        def code(change, idx=range(5)):
            p = synth.pairs(5)
            change(p[2][1])
            with self.assertRaises(ex.ExportError) as cm:
                ex.build_selection(p, idx)
            return cm.exception.code
        self.assertEqual(code(lambda d: setattr(d, "Modality", "MR")), "not_ct")
        self.assertEqual(code(lambda d: setattr(d, "NumberOfFrames", 3)), "multiframe")
        self.assertEqual(code(lambda d: setattr(d, "SamplesPerPixel", 3)), "color")
        self.assertEqual(code(lambda d: setattr(d, "Rows", 64)), "mixed_size")
        self.assertEqual(code(lambda d: setattr(d, "BurnedInAnnotation", "YES")), "burned_in")
        self.assertEqual(code(lambda d: setattr(
            d, "ImageOrientationPatient", [1, 0, 0, 0, 0, -1])), "mixed_orientation")
        self.assertEqual(code(lambda d: None, []), "no_images")
        with self.assertRaises(ex.ExportError) as cm:
            ex.build_selection(synth.pairs(3, ImageOrientationPatient=[1, 0, 0, 0, 0, -1]),
                               range(3))
        self.assertEqual(cm.exception.code, "not_axial")
        with self.assertRaises(ex.ExportError) as cm:
            ex.build_selection(synth.pairs(101), range(101))
        self.assertEqual(cm.exception.code, "too_many")

    def test_same_paths_other_study(self):
        p = synth.pairs(5)
        s = ex.build_selection(p, range(5))
        self.assertTrue(ex.selection_is_current(s, [("a", p)]))
        self.assertFalse(ex.selection_is_current(s, [("b", synth.pairs(5))]))
        self.assertFalse(ex.selection_is_current(s, []))


class Export(unittest.TestCase):
    def test_png_non_square_exact_and_clean(self):
        with tempfile.TemporaryDirectory() as d:
            synth.write_series(d, 3, target=(1, (30, 50, 16, 12)))
            import pydicom
            pairs = [(q, pydicom.dcmread(q, stop_before_pixels=True))
                     for q in sorted(Path(d).glob("*.dcm"))]
            s = ex.build_selection(pairs, range(3))
            read = lambda q: pydicom.dcmread(q).pixel_array.astype(np.float32)
            imgs = ex.export_images(s, (40, 400), read)
            self.assertIsNone(ex.export_images(s, (40, 400), read, lambda: True))
        png = imgs[1]
        self.assertNotIn(b"SYNTH", b"".join(imgs))
        kinds, pos, idat = [], 8, b""
        while pos < len(png):
            n, kind = struct.unpack(">I4s", png[pos:pos + 8])
            data = png[pos + 8:pos + 8 + n]
            self.assertEqual(struct.unpack(">I", png[pos + 8 + n:pos + 12 + n])[0],
                             zlib.crc32(kind + data))
            kinds.append(kind)
            idat += data if kind == b"IDAT" else b""
            pos += 12 + n
        self.assertEqual(kinds, [b"IHDR", b"IDAT", b"IEND"])
        px = np.frombuffer(zlib.decompress(idat), np.uint8).reshape(96, 129)[:, 1:]
        ys, xs = np.where(px == 255)
        self.assertEqual((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1), (30, 50, 46, 62))

    def test_unreadable_pixels(self):
        s = ex.build_selection(synth.pairs(3), range(3))
        with self.assertRaises(ex.ExportError) as cm:
            ex.export_images(s, (40, 400), lambda _p: None)
        self.assertEqual(cm.exception.code, "no_pixels")

    def test_identifiers(self):
        ds = synth.header(1, 0, "1.2", PatientName="홍길동", PatientID="AB12345",
                          InstitutionName="Some Hospital")
        for text in ("홍길동 요관 결석", "pt ab12345", "900101-1234567",
                     "2026-01-02 검사와 비교", "id 12345678"):
            self.assertTrue(ex.find_identifiers(text, ds), text)
        self.assertEqual(ex.find_identifiers("좌측 요관 결석, 5 mm 이상", ds), [])
        ds.PatientName = "KIM^A"
        self.assertEqual(ex.find_identifiers("Kimura disease", ds), [])
        self.assertEqual(ex.find_identifiers("Mr Kim", ds), ["kim"])


class Schema(unittest.TestCase):
    def test_ok(self):
        r = parse(answer())
        f = r.findings[0]
        self.assertEqual((f.frame, f.frame_range, f.bbox, f.errors),
                         (6, (5, 8), (262, 265, 25, 25), []))
        self.assertIsNone(r.findings[1].bbox)
        self.assertEqual(r.findings[1].errors, [])

    def test_empty(self):
        self.assertEqual(parse(answer(findings=[])).findings, [])

    def test_edges_inclusive_exclusive(self):
        ok = parse(answer(findings=[finding(bbox_xywh=[0, 0, 512, 512])])).findings[0]
        self.assertEqual(ok.bbox, (0, 0, 512, 512))

    def test_bad_boxes_are_not_clipped(self):
        for box in ([500, 0, 13, 5], [0, 508, 5, 5], [-1, 0, 5, 5], [1, 1, 0, 5],
                    [1, 1, 5], ["1", 1, 5, 5], [1, 1, True, 5], [1, 1, float("nan"), 5]):
            f = parse(answer(findings=[finding(bbox_xywh=box)])).findings[0]
            self.assertIsNone(f.bbox, box)
            self.assertTrue(f.errors, box)
            self.assertEqual(f.frame, 6)

    def test_bad_frames(self):
        for frame in (0, 21, -3, 6.5, "6", True):
            f = parse(answer(findings=[finding(frame_1based=frame)])).findings[0]
            self.assertIsNone(f.frame, frame)
            self.assertIsNone(f.bbox, frame)
        for rng in ([8, 5], [5, 21], [7, 8], [5]):
            f = parse(answer(findings=[finding(frame_range_1based=rng)])).findings[0]
            self.assertIsNone(f.frame_range, rng)
            self.assertIsNotNone(f.bbox)

    def test_duplicate_ids_stay_unique(self):
        r = parse(answer(findings=[finding(), finding(), finding(id="")]))
        self.assertEqual(len({f.id for f in r.findings}), 3)
        self.assertTrue(r.findings[1].errors)

    def test_unusable(self):
        bad = [answer(request_id="other"), answer(series_id="S02"),
               answer(schema_version="2.0"), answer(findings=None),
               answer(limitations="x"), answer(review_scope="all"), [1],
               {k: v for k, v in answer().items() if k != "findings"},
               answer(findings=["x"])]
        for data in bad:
            with self.assertRaises(sc.SchemaError):
                parse(data)
        with self.assertRaises(sc.SchemaError):
            sc.parse_response('{"schema_version": "1.0", ', "demo-001", "S01", 5, 9, 9)

    def test_mock_provider_follows_contract(self):
        for n in (1, 2, 7):
            s = ex.build_selection(synth.pairs(n), range(n))
            req = ex.AnalysisRequest(s, [b""] * n, (40, 400))
            r = sc.parse_response(pv.MockProvider(0).analyze(req).text, req.request_id,
                                  req.series_id, n, s.width, s.height)
            self.assertEqual([f.errors for f in r.findings], [[], [], []])


class _Server:
    """Local stand-in for the Messages API.  Replies, in order: (status, dict) for
    JSON, or a list of stream events; a number in the list is a pause in seconds.
    get: path -> dict or (status, dict); hang: never answer a POST."""

    def __init__(self, *replies, headers=None, get=None, hang=False):
        self.requests, replies = [], list(replies)
        self.closed_early = threading.Event()
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((dict(self.headers), json.loads(body)))
                if hang:
                    if self.rfile.read(1) == b"":       # until the client hangs up
                        outer.closed_early.set()
                    return
                reply = replies.pop(0)
                if isinstance(reply, list):
                    return self.stream(reply)
                self.answer(*reply)

            def do_GET(self):
                found = (get or {}).get(self.path, (404, {"error": "no such path"}))
                self.answer(*(found if isinstance(found, tuple) else (200, found)))

            def answer(self, status, data):
                raw = json.dumps(data).encode()
                self.send_response(status)
                for k, v in {"Content-Type": "application/json", "retry-after-ms": "1",
                             "Content-Length": str(len(raw)), **(headers or {})}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def stream(self, events):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for e in events:
                        if isinstance(e, (int, float)):
                            time.sleep(e)
                            continue
                        self.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())
                        self.wfile.flush()
                except OSError:
                    outer.closed_early.set()

            def log_message(self, *a):
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.http.shutdown()
        self.http.server_close()


def reply(text="{}", stop="end_turn", details=None, pings=0):
    """The event sequence of one streamed message, thinking block included."""
    events = [{"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "content": [],
        "model": "claude-opus-5-6", "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 1200, "cache_read_input_tokens": 100,
                  "cache_creation_input_tokens": 8, "output_tokens": 1}}}]
    events += [{"type": "content_block_start", "index": 0,
                "content_block": {"type": "thinking", "thinking": "", "signature": ""}}]
    for _ in range(pings):
        events += [0.05, {"type": "content_block_delta", "index": 0,
                          "delta": {"type": "thinking_delta", "thinking": ""}}]
    events += [{"type": "content_block_stop", "index": 0},
               {"type": "content_block_start", "index": 1,
                "content_block": {"type": "text", "text": ""}},
               {"type": "content_block_delta", "index": 1,
                "delta": {"type": "text_delta", "text": text}},
               {"type": "content_block_stop", "index": 1},
               {"type": "message_delta",
                "delta": {"stop_reason": stop, "stop_sequence": None, "stop_details": details},
                "usage": {"output_tokens": 1000,
                          "output_tokens_details": {"thinking_tokens": 200}}},
               {"type": "message_stop"}]
    return events


def api_error(kind, message="nope"):
    return {"type": "error", "error": {"type": kind, "message": message}}


class Provider(unittest.TestCase):
    def setUp(self):
        p = synth.pairs(2, PatientID="SECRETID", InstitutionName="SECRETHOSP",
                        rows=512, cols=512)
        s = ex.build_selection(p, range(2))
        self.uids = [s.series_uid] + [f.sop_uid for f in s.frames]
        self.req = ex.AnalysisRequest(s, [b"png1", b"png2"], (40, 400), "stones",
                                      "claude-opus-5-6")

    def call(self, *replies, headers=None, cancelled=lambda: False):
        with _Server(*replies, headers=headers) as srv:
            p = pv.ClaudeProvider("sk-test", srv.url, timeout=5)
            try:
                return p.analyze(self.req, cancelled), srv.requests
            except pv.ProviderError as exc:
                return exc, srv.requests

    def test_request_shape_and_privacy(self):
        r, sent = self.call(reply("hello"))
        self.assertEqual((r.text, r.retries), ("hello", 0))
        self.assertEqual(r.usage, {"input": 1308, "output": 1000, "cached": 100,
                                   "reasoning": 200})
        body = sent[0][1]
        self.assertEqual((body["model"], body["stream"]), ("claude-opus-5-6", True))
        self.assertEqual(body["output_config"]["effort"], "medium")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        for rejected in ("temperature", "top_p", "top_k", "thinking", "tool_choice"):
            self.assertNotIn(rejected, body)
        content = body["messages"][0]["content"]
        self.assertEqual([c["type"] for c in content], ["text", "image"] * 2 + ["text"])
        self.assertEqual(content[1]["source"],
                         {"type": "base64", "media_type": "image/png", "data": "cG5nMQ=="})
        self.assertEqual(content[1]["transformations"], {"oversized_image": "error"})
        raw = json.dumps(body)
        for secret in ("SECRETID", "SECRETHOSP", "SYNTH", "PHANTOM", ".dcm", "/x/", "sk-test",
                       *self.uids):
            self.assertNotIn(secret, raw)

    def test_retry_then_ok(self):
        r, sent = self.call((429, api_error("rate_limit_error")),
                            (529, api_error("overloaded_error")), reply("x"))
        self.assertEqual((r.text, r.retries, len(sent)), ("x", 2, 3))

    def test_http_errors(self):
        for status, kind, code in ((401, "authentication_error", "auth"),
                                   (403, "permission_error", "auth"),
                                   (400, "invalid_request_error", "http"),
                                   (404, "not_found_error", "http")):
            e, sent = self.call((status, api_error(kind)))
            self.assertEqual((e.code, len(sent)), (code, 1), status)
            self.assertIn(str(status), e.detail)
            self.assertNotIn("sk-test", e.detail)
        e, sent = self.call(*[(429, api_error("rate_limit_error"))] * 3)
        self.assertEqual((e.code, e.retries, len(sent)), ("rate_limit", 2, 3))

    def test_stop_reasons_never_look_like_a_result(self):
        for stop, code in (("max_tokens", "incomplete"), ("refusal", "refusal"),
                           ("schema_enforcement_failed", "bad_response"),
                           ("model_context_window_exceeded", "incomplete")):
            details = {"type": "refusal", "category": "bio", "explanation": None}
            e, _ = self.call(reply('{"findings": []}', stop,
                                   details if stop == "refusal" else None))
            self.assertIsInstance(e, pv.ProviderError, stop)
            self.assertEqual((e.code, e.usage["output"]), (code, 1000), stop)
        self.assertEqual(self.call(reply(""))[0].code, "bad_response")

    def test_broken_stream(self):
        e, _ = self.call(reply("x")[:4] + [api_error("overloaded_error")])
        self.assertIsInstance(e, pv.ProviderError)
        e, _ = self.call(reply("x")[:4])
        self.assertIsInstance(e, pv.ProviderError)

    def test_redirect_is_not_followed(self):
        with _Server(reply("stolen")) as other:
            e, _ = self.call((307, {}), headers={"Location": other.url})
            self.assertIsInstance(e, pv.ProviderError)
            self.assertEqual(other.requests, [])

    def test_cancel(self):
        e, sent = self.call(cancelled=lambda: True)
        self.assertEqual((e.code, sent), ("cancelled", []))
        t0 = time.monotonic()
        with _Server(reply("late", pings=100)) as srv:
            with self.assertRaises(pv.ProviderError) as cm:
                pv.ClaudeProvider("k", srv.url).analyze(
                    self.req, lambda: time.monotonic() - t0 > 0.5)
            self.assertLess(time.monotonic() - t0, 3)
            self.assertTrue(srv.closed_early.wait(3))
        e = cm.exception
        self.assertEqual((e.code, e.partial, e.usage["input"]), ("cancelled", True, 1308))

    def test_network(self):
        with self.assertRaises(pv.ProviderError) as cm:
            pv.ClaudeProvider("k", "http://127.0.0.1:9", max_retries=0).analyze(self.req)
        self.assertEqual(cm.exception.code, "network")

    def test_destination_cannot_be_changed_by_environment(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_BASE_URL": "http://evil.invalid"}):
            p = pv.ClaudeProvider("k")
        self.assertEqual(str(p._client.base_url).rstrip("/"), "https://api.anthropic.com")

    def test_missing_sdk(self):
        with mock.patch.dict("sys.modules", {"anthropic": None}):
            with self.assertRaises(pv.ProviderError) as cm:
                pv.ClaudeProvider("k")
        self.assertEqual(cm.exception.code, "no_sdk")


def responses(text="{}", status="completed", **over):
    return 200, {"status": status, "output": [
        {"type": "reasoning", "summary": []},
        {"type": "message", "content": [{"type": "output_text", "text": text}]}],
        "usage": {"input_tokens": 1308, "input_tokens_details": {"cached_tokens": 100},
                  "output_tokens": 1000,
                  "output_tokens_details": {"reasoning_tokens": 200}}, **over}


class OpenAI(unittest.TestCase):
    def setUp(self):
        s = ex.build_selection(synth.pairs(2, PatientID="SECRETID", rows=512, cols=512), range(2))
        self.uids = [s.series_uid] + [f.sop_uid for f in s.frames]
        self.req = ex.AnalysisRequest(s, [b"png1", b"png2"], (40, 400), "stones",
                                      "gpt-6.3-astra")

    def call(self, *replies, headers=None):
        with _Server(*replies, headers=headers) as srv:
            try:
                return pv.OpenAIProvider("sk-test", srv.url, timeout=5, backoff=0.01).analyze(
                    self.req), srv.requests
            except pv.ProviderError as exc:
                return exc, srv.requests

    def test_request_shape_and_privacy(self):
        r, sent = self.call(responses("hello"))
        self.assertEqual((r.text, r.usage), ("hello", {
            "input": 1308, "output": 1000, "cached": 100, "reasoning": 200}))
        headers, body = sent[0]
        self.assertEqual(headers["Authorization"], "Bearer sk-test")
        self.assertIs(body["store"], False)
        self.assertEqual((body["text"]["format"]["type"], body["text"]["format"]["strict"]),
                         ("json_schema", True))
        content = body["input"][0]["content"]
        self.assertEqual([c["type"] for c in content],
                         ["input_text"] + ["input_text", "input_image"] * 2)
        self.assertEqual(content[2], {"type": "input_image", "detail": "original",
                                      "image_url": "data:image/png;base64,cG5nMQ=="})
        raw = json.dumps(body)
        for secret in ("SECRETID", "SYNTH", "PHANTOM", ".dcm", "/x/", "sk-test", *self.uids):
            self.assertNotIn(secret, raw)

    def test_errors_and_retries(self):
        err = {"error": {"message": "bad key sk-test"}}
        r, sent = self.call((503, err), (429, err), responses("x"))
        self.assertEqual((r.text, r.retries, len(sent)), ("x", 2, 3))
        for status, code in ((401, "auth"), (403, "auth"), (400, "http")):
            e, sent = self.call((status, err))
            self.assertEqual((e.code, len(sent)), (code, 1))
            self.assertNotIn("sk-test", e.detail)
        self.assertEqual(self.call(*[(429, err)] * 3)[0].code, "rate_limit")

    def test_unfinished_answers_never_look_like_a_result(self):
        e, _ = self.call(responses("{}", "incomplete",
                                   incomplete_details={"reason": "max_output_tokens"}))
        self.assertEqual((e.code, e.detail, e.usage["output"]),
                         ("incomplete", "max_output_tokens", 1000))
        e, _ = self.call(responses("{}", "failed", error={"message": "boom"}))
        self.assertEqual((e.code, e.detail), ("incomplete", "boom"))
        e, _ = self.call(responses(output=[{"type": "message", "content": [
            {"type": "refusal", "refusal": "no"}]}]))
        self.assertEqual((e.code, e.detail), ("refusal", "no"))
        self.assertEqual(self.call(responses(""))[0].code, "bad_response")

    def test_redirect_is_not_followed(self):
        with _Server(responses("stolen")) as other:
            e, _ = self.call((307, {}), headers={"Location": other.url})
            self.assertEqual((e.code, other.requests), ("http", []))

    def test_key_from_environment(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            self.assertFalse(pv.OpenAIProvider().has_credentials)
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "k"}):
            self.assertTrue(pv.OpenAIProvider().has_credentials)


def chat(answer, finish="stop"):
    return 200, {"choices": [{"finish_reason": finish, "message": {
        "role": "assistant", "reasoning_content": "hm",
        "content": answer if isinstance(answer, str) else json.dumps(answer)}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 50}}


def local_answer(**over):
    return {"report_draft": "d", "limitations": [], "findings": [dict({
        "label": "stone", "priority": 4, "frame": 2, "first_frame": 1, "last_frame": 2,
        "box_2d": [500, 250, 750, 375]}, **over)]}


class Local(unittest.TestCase):
    """MedGemma 2 on a server the user runs."""

    def setUp(self):
        # Not square: a swap of x and y cannot go unnoticed.
        self.s = ex.build_selection(synth.pairs(2, PatientID="SECRETID", rows=400, cols=800),
                                    range(2))
        self.req = ex.AnalysisRequest(self.s, [b"png1", b"png2"], (40, 400), "stones",
                                      "medgemma-2")

    def call(self, *replies, key=None, **server):
        with _Server(*replies, **server) as srv:
            try:
                return pv.LocalProvider(srv.url, key, timeout=5).analyze(self.req), srv.requests
            except pv.ProviderError as exc:
                return exc, srv.requests

    def parse(self, result):
        return sc.parse_response(result.text, self.req.request_id, self.req.series_id,
                                 2, 800, 400).findings[0]

    def test_box_is_converted_to_pixels(self):
        r, sent = self.call(chat(local_answer()))
        f = self.parse(r)
        self.assertEqual((f.id, f.frame, f.frame_range, f.bbox, f.errors),
                         ("F01", 2, (1, 2), (200, 200, 100, 100), []))
        self.assertEqual(r.usage, {"input": 900, "output": 50, "cached": 0, "reasoning": 0})
        headers, body = sent[0]
        self.assertNotIn("Authorization", headers)
        self.assertEqual([c["type"] for c in body["messages"][0]["content"]],
                         ["text"] + ["image_url", "text"] * 2 + ["text"])
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        for secret in ("SECRETID", "SYNTH", ".dcm", self.s.series_uid, self.req.request_id):
            self.assertNotIn(secret, json.dumps(body))

    def test_preview_shows_all_text(self):
        _r, sent = self.call(chat(local_answer()))
        shown = pv.LocalProvider.sent_text(self.req)
        for c in sent[0][1]["messages"][0]["content"]:
            if c["type"] == "text" and not c["text"].startswith("FRAME "):
                self.assertIn(c["text"], shown)

    def test_bad_boxes_are_reported_not_repaired(self):
        for box in ([750, 250, 500, 375], [0, 0, 1200, 500], [1, 2, 3]):
            f = self.parse(self.call(chat(local_answer(box_2d=box)))[0])
            self.assertIsNone(f.bbox, box)
            self.assertTrue(f.errors, box)
        f = self.parse(self.call(chat(local_answer(
            frame=None, first_frame=None, last_frame=None, box_2d=None)))[0])
        self.assertEqual((f.frame, f.bbox, f.errors), (None, None, []))

    def test_fenced_json(self):
        r, _ = self.call(chat("```json\n" + json.dumps(local_answer()) + "\n```"))
        self.assertEqual(self.parse(r).label, "stone")

    def test_failures(self):
        for reply_, code in ((chat("{}", "length"), "incomplete"), (chat(""), "bad_response"),
                             (chat("not json"), "bad_response"), (chat("{}"), "bad_response"),
                             (chat("[1]"), "bad_response"),
                             ((200, {"error": "model crashed"}), "bad_response"),
                             ((401, {"error": {"message": "no"}}), "server_key"),
                             ((400, {"error": "exceeds the available context size"}), "context"),
                             ((500, {"error": {"message": "k-secret"}}), "http")):
            e, sent = self.call(reply_, key="k-secret")
            self.assertIsInstance(e, pv.ProviderError, code)
            self.assertEqual((e.code, len(sent)), (code, 1))
            self.assertNotIn("k-secret", e.detail)
        with self.assertRaises(pv.ProviderError) as cm:
            pv.LocalProvider("127.0.0.1:9").analyze(self.req)
        self.assertEqual(cm.exception.code, "no_server")

    def test_cancel_hangs_up(self):
        t0 = time.monotonic()
        with _Server(hang=True) as srv:
            with self.assertRaises(pv.ProviderError) as cm:
                pv.LocalProvider(srv.url).analyze(
                    self.req, lambda: time.monotonic() - t0 > 0.4)
            self.assertTrue(srv.closed_early.wait(3))
        self.assertEqual(cm.exception.code, "cancelled")
        self.assertLess(time.monotonic() - t0, 3)

    def test_proxy_and_redirect_are_ignored(self):
        with _Server(chat(local_answer())) as other:
            with mock.patch.dict("os.environ", {"http_proxy": other.url, "HTTP_PROXY": other.url}):
                r, sent = self.call(chat(local_answer()), key="k")
            self.assertEqual((len(sent), sent[0][0]["Authorization"]), (1, "Bearer k"))
            e, _ = self.call((307, {}), headers={"Location": other.url})
            self.assertEqual((e.code, other.requests), ("http", []))

    def test_models(self):
        lm = {"/api/v1/models": {"models": [
            {"type": "llm", "key": "abc/bf16", "display_name": "Medgemma 2 26B A4B Instruct",
             "capabilities": {"vision": False}},
            {"type": "embedding", "key": "nomic", "display_name": "Nomic"}]}}
        plain = {"/v1/models": {"data": [{"id": "medgemma-27b-it"}, {"id": "medgemma-2-E4B-it"}]}}
        with _Server(get=lm) as srv:
            self.assertEqual(pv.LocalProvider(srv.url).models(),
                             [pv.LocalModel("abc/bf16", "Medgemma 2 26B A4B Instruct", False)])
        with _Server(get=plain) as srv:
            found = pv.LocalProvider(srv.url).models()
        self.assertEqual(pv.pick_medgemma(found).id, "medgemma-2-E4B-it")
        self.assertIsNone(pv.pick_medgemma(found[:1]))
        seeing = pv.LocalModel("m", "MedGemma2", True)
        self.assertIs(pv.pick_medgemma([pv.LocalModel("b", "MedGemma 2", False), seeing]), seeing)

    def test_urls(self):
        for text, want in (("localhost:1234", "http://localhost:1234/v1"),
                           (" http://h:1/v1/ ", "http://h:1/v1"),
                           ("https://h/api/v1/chat/completions", "https://h/api/v1"),
                           ("[::1]:8888", "http://[::1]:8888/v1")):
            self.assertEqual(pv.normalize_url(text), want)
        for text in ("", "ftp://h", "http://u:secret@h", "h:port", "http://h/v1?x=1"):
            with self.assertRaises(pv.ProviderError) as cm:
                pv.normalize_url(text)
            self.assertNotIn("secret", str(cm.exception))
        for url, external in (("127.0.0.1:1", False), ("localhost:1", False), ("[::1]:1", False),
                              ("192.168.0.7:1", True), ("127.0.0.1.evil.com", True),
                              ("macstudio:1234", True)):
            self.assertIs(pv.LocalProvider(url).external, external, url)


class Rgb(unittest.TestCase):
    def test_three_windows(self):
        hu = np.array([[-1024.0, 0, 40], [80, 215, 1024]])
        rgb = ex.render(hu, ex.MEDGEMMA_RGB)
        self.assertEqual(rgb.shape, (2, 3, 3))
        self.assertEqual(rgb[0, 0].tolist(), [0, 0, 0])
        self.assertEqual(rgb[0, 2].tolist(), [132, 127, 127])
        self.assertEqual(rgb[1, 2].tolist(), [255, 255, 255])
        png = ex.encode_png(rgb)
        self.assertEqual(struct.unpack(">IIBB", png[16:26]), (3, 2, 8, 2))
        n = struct.unpack(">I", png[33:37])[0]
        rows = np.frombuffer(zlib.decompress(png[41:41 + n]), np.uint8).reshape(2, 10)
        self.assertEqual(rows[:, 1:].tobytes(), rgb.tobytes())


class Usage(unittest.TestCase):
    def test_estimate(self):
        pr = us.load_pricing({})
        self.assertEqual(us.image_tokens("claude", 512, 512), 361)
        self.assertEqual(us.image_tokens("openai", 512, 512), 308)
        tokens, cost, worst = us.estimate(pr, "claude", "claude-opus-5-6", 7, 512, 512, 32000)
        self.assertEqual(tokens, 1500 + 7 * 361)
        self.assertAlmostEqual(cost, (4027 * 4 + 3000 * 20) / 1e6)
        self.assertAlmostEqual(worst, (4027 * 4 + 32000 * 20) / 1e6)

    def test_cost_and_settings(self):
        pr = us.load_pricing({"ai_pricing": {"krw_per_usd": 1500, "models": {
            "m": {"input": 1, "output": 2}}}})
        self.assertEqual(pr["krw_per_usd"], 1500)
        self.assertAlmostEqual(us.cost_usd(pr, "m", 1e6, 1e6), 3.0)
        self.assertAlmostEqual(us.cost_usd(pr, "claude-opus-5-6", 1e6, 0, cached=1e6), 0.2)
        self.assertIsNone(us.cost_usd(pr, "unknown", 1, 1))
        self.assertIsNone(us.normalize_usage(None))
        self.assertNotIn("m", us.DEFAULT_PRICING["models"])


if __name__ == "__main__":
    unittest.main()
