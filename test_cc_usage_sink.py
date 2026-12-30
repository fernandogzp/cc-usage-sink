#!/usr/bin/env python3
"""Tests for cc-usage-sink and cc-usage-report. They start the real sink on a free loopback port, in a
throwaway directory, and send it made-up OTLP payloads.

    python3 test_cc_usage_sink.py
"""
import http.client
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="cc-usage-test-")
os.environ["CC_USAGE_DIR"] = TMP
loader = importlib.machinery.SourceFileLoader("sink", str(HERE / "cc-usage-sink"))
sink = importlib.util.module_from_spec(importlib.util.spec_from_loader("sink", loader))
loader.exec_module(sink)


def attr(key, value):
    kind = "intValue" if isinstance(value, int) else "doubleValue" if isinstance(value, float) else "stringValue"
    return {"key": key, "value": {kind: str(value) if kind == "intValue" else value}}


def payload(event, **attrs):
    record = {"timeUnixNano": str(int(time.time() * 1e9)),
              "attributes": [attr("event.name", event)] + [attr(k.replace("__", "."), v) for k, v in attrs.items()]}
    return {"resourceLogs": [{"resource": {"attributes": [attr("service.version", "0.0.0-test")]},
                              "scopeLogs": [{"logRecords": [record]}]}]}


class Sink(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), sink.H)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        for f in Path(TMP).glob("*.jsonl"):
            f.unlink()

    def post(self, body, path="/v1/logs", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        conn.request("POST", path, data, {"Content-Type": "application/json", **(headers or {})})
        status = conn.getresponse().status
        conn.close()
        return status

    def rows(self):
        return [json.loads(line) for f in sorted(Path(TMP).glob("*.jsonl")) for line in f.read_text().splitlines()]

    def test_a_usage_event_is_stored_with_its_usage_fields(self):
        self.assertEqual(self.post(payload("api_request", model="m-1", input_tokens=120, output_tokens=30,
                                           cost_usd=0.01, query_source="main")), 200)
        (row,) = self.rows()
        self.assertEqual(row["event"], "api_request")
        self.assertEqual(row["attrs"], {"model": "m-1", "input_tokens": 120, "output_tokens": 30, "cost_usd": 0.01,
                                        "query_source": "main"})
        self.assertEqual(row["version"], "0.0.0-test")

    def test_text_and_identity_never_reach_the_disk(self):
        self.post(payload("api_request", model="m-1", prompt="my secret plan", user__email="me@example.org",
                          response="an answer", tool_input="rm -rf x", organization__id="org-1"))
        text = "".join(f.read_text() for f in Path(TMP).glob("*.jsonl"))
        for leaked in ("my secret plan", "me@example.org", "an answer", "rm -rf x", "org-1"):
            self.assertNotIn(leaked, text)
        self.assertEqual(self.rows()[0]["attrs"], {"model": "m-1"})

    def test_the_event_name_prefix_is_accepted(self):
        self.post(payload("claude_code.tool_result", tool_name="Bash", success="true"))
        self.assertEqual(self.rows()[0]["event"], "tool_result")

    def test_the_record_time_is_turned_into_milliseconds(self):
        body = payload("api_request", model="m-1")
        body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["timeUnixNano"] = "1000000000"
        self.post(body)
        self.assertEqual(self.rows()[0]["t"], 1000)

    def test_the_observed_time_is_used_when_the_record_time_is_missing(self):
        body = payload("api_request", model="m-1")
        record = body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
        del record["timeUnixNano"]
        record["observedTimeUnixNano"] = "3000000000"
        self.post(body)
        self.assertEqual(self.rows()[0]["t"], 3000)

    def test_a_record_time_of_zero_is_not_a_time(self):
        for given, want in (({"timeUnixNano": "0", "observedTimeUnixNano": "1700000000123000000"}, 1700000000123), ({"timeUnixNano": "0"}, None), ({}, None)):
            for f in Path(TMP).glob("*.jsonl"):
                f.unlink()
            body = payload("api_request", model="m")
            record = body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
            record.pop("timeUnixNano", None)
            record.update(given)
            before = time.time() * 1000 - 1
            self.assertEqual(self.post(body), 200)
            t = self.rows()[0]["t"]
            self.assertTrue(t == want if want else before <= t <= time.time() * 1000, (given, t))

    def test_an_unreadable_observed_time_does_not_cost_the_whole_batch(self):
        for odd in ("soon", [1], float("inf")):
            body = payload("api_request", model="good")
            records = body["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
            records.append({**records[0], "timeUnixNano": "0", "observedTimeUnixNano": odd})
            self.assertEqual(self.post(body), 200)
        self.assertEqual(len(self.rows()), 6)
        self.assertTrue(all(r["t"] > time.time() * 1000 - 60_000 for r in self.rows()))

    def test_an_address_with_a_query_string_or_a_slash_is_stored_too(self):
        for n, path in enumerate(("/v1/logs?key=1", "/v1/logs/", "/v1/logs/?key=1"), 1):
            self.assertEqual(self.post(payload("api_request", model="m"), path=path), 200)
            self.assertEqual(len(self.rows()), n, path)

    def test_odd_values_do_not_stop_the_report(self):
        rows = [{"model": ["a", "b"], "cost_usd": 1}, {"model": {"x": 1}, "cost_usd": "free"}, {"model": "good", "cost_usd": "0.5", "input_tokens": [1], "output_tokens": "7"},
                {"model": None, "query_source": ["odd", 1], "cost_usd": "nan"}, {"model": "good", "output_tokens": 10 ** 400}]
        with open(Path(TMP) / time.strftime("%Y-%m-%d.jsonl", time.gmtime()), "w") as f:
            f.writelines(json.dumps({"t": time.time() * 1000, "event": "api_request", "attrs": a}) + "\n" for a in rows)
        r = self.report()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5 requests", r.stdout)
        self.assertIn('["a", "b"]', r.stdout)
        self.assertIn('["odd", 1]', r.stdout)
        self.assertRegex(r.stdout, r"good +2 +33\.3%.* 7\n")

    def test_other_events_are_dropped(self):
        self.assertEqual(self.post(payload("user_prompt", prompt="hello")), 200)
        self.assertEqual(self.rows(), [])

    def test_metrics_and_traces_are_accepted_and_dropped(self):
        self.assertEqual(self.post({"resourceMetrics": []}, path="/v1/metrics"), 200)
        self.assertEqual(self.rows(), [])

    def test_a_request_for_another_host_is_refused(self):
        self.assertEqual(self.post(payload("api_request", model="m"), headers={"Host": "evil.example"}), 403)
        self.assertEqual(self.rows(), [])

    def test_a_request_from_a_web_page_is_refused(self):
        self.assertEqual(self.post(payload("api_request", model="m"), headers={"Origin": "https://evil.example"}), 403)
        self.assertEqual(self.rows(), [])

    def test_broken_json_is_refused(self):
        self.assertEqual(self.post(b"{not json"), 400)

    def test_old_files_are_removed_at_start(self):
        old = Path(TMP) / "2000-01-01.jsonl"
        old.write_text("{}\n")
        os.utime(old, (0, 0))
        sink.prune()
        self.assertFalse(old.exists())

    def test_files_inside_the_keep_window_are_kept(self):
        recent = Path(TMP) / "2001-01-02.jsonl"
        recent.write_text("{}\n")
        age = time.time() - 2 * 86400
        os.utime(recent, (age, age))
        sink.prune()
        self.assertTrue(recent.exists())

    def test_a_file_exactly_at_the_cutoff_is_kept(self):
        now = 1_700_000_000.0
        cut = now - sink.KEEP_DAYS * 86400
        boundary = Path(TMP) / "2001-01-03.jsonl"
        boundary.write_text("{}\n")
        os.utime(boundary, (cut, cut))
        with mock.patch.object(sink, "time", SimpleNamespace(time=lambda: now)):
            sink.prune()
        self.assertTrue(boundary.exists())

    def test_an_empty_directory_setting_means_the_default_not_the_current_folder(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as state:
            mine = Path(cwd) / "2000-01-01.jsonl"
            mine.write_text("{}\n")
            os.utime(mine, (0, 0))
            code = ("import importlib.machinery as m, sys; s = m.SourceFileLoader('s', sys.argv[1]).load_module(); "
                    "s.OUT.mkdir(parents=True, exist_ok=True); s.prune(); print(s.OUT)")
            env = {**os.environ, "CC_USAGE_DIR": "", "XDG_STATE_HOME": state}
            r = subprocess.run([sys.executable, "-W", "ignore", "-c", code, str(HERE / "cc-usage-sink")],
                               capture_output=True, text=True, env=env, cwd=cwd)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), str(Path(state) / "cc-usage"))
            self.assertTrue(mine.exists())

    def test_an_empty_directory_setting_means_the_default_for_the_report(self):
        with tempfile.TemporaryDirectory() as state:
            (Path(state) / "cc-usage").mkdir()
            row = {"t": int(time.time() * 1000), "event": "api_request", "attrs": {"model": "m-1"}}
            day = time.strftime("%Y-%m-%d.jsonl", time.gmtime())
            (Path(state) / "cc-usage" / day).write_text(json.dumps(row) + "\n")
            r = self.report(env={"CC_USAGE_DIR": "", "XDG_STATE_HOME": state})
            self.assertIn("1 requests", r.stdout, r.stderr)

    def test_files_the_sink_did_not_write_are_never_removed(self):
        other = Path(TMP) / "my-data.jsonl"
        other.write_text("{}\n")
        os.utime(other, (0, 0))
        sink.prune()
        self.assertTrue(other.exists())

    def report(self, *args, env=None):
        return subprocess.run([sys.executable, str(HERE / "cc-usage-report"), *args], capture_output=True, text=True,
                              env={**os.environ, "CC_USAGE_DIR": TMP, **(env or {})})

    def test_days_can_be_given_with_an_equals_sign(self):
        r = self.report("--days=7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("last 7 day(s)", r.stdout)

    def test_an_argument_it_does_not_know_is_an_error_not_a_one_day_report(self):
        for args in (["--dayz", "7"], ["7"], ["--days"], ["--days", "week"], ["--days", "0"]):
            r = self.report(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertNotIn("Traceback", r.stderr)
            self.assertEqual(r.stdout, "")

    def test_help_prints_the_usage_and_no_report(self):
        r = self.report("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("usage:", r.stdout)
        self.assertNotIn("requests\n", r.stdout)

    def test_the_report_adds_up_requests_by_source_and_model(self):
        for _ in range(3):
            self.post(payload("api_request", model="m-1", query_source="main", cost_usd=0.03, output_tokens=10))
        self.post(payload("api_request", model="m-2", query_source="side", cost_usd=0.01, output_tokens=5))
        r = subprocess.run([sys.executable, str(HERE / "cc-usage-report")], capture_output=True, text=True,
                           env={**os.environ, "CC_USAGE_DIR": TMP})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("4 requests", r.stdout)
        main = next(line for line in r.stdout.splitlines() if line.startswith("main"))
        self.assertEqual(main.split()[1:4], ["m-1", "3", "90.0%"])

    def test_a_missing_content_length_is_treated_as_zero(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(b"POST /v1/logs HTTP/1.0\r\n"
                      b"Host: 127.0.0.1\r\n"
                      b"Content-Type: application/json\r\n\r\n")
            s.settimeout(1.0)
            response = s.recv(4096)
        self.assertTrue(response.startswith(b"HTTP/1.0 400"), response)

    def test_a_body_of_exactly_the_maximum_size_is_accepted(self):
        body = b'{"resourceLogs":[]}' + b" " * (sink.MAX_BODY - len(b'{"resourceLogs":[]}'))
        self.assertEqual(len(body), sink.MAX_BODY)
        self.assertEqual(self.post(body), 200)

    def test_non_ascii_values_are_written_as_utf8(self):
        self.assertEqual(self.post(payload("api_request", model="modèle-日本")), 200)
        text = "".join(f.read_text(encoding="utf-8") for f in Path(TMP).glob("*.jsonl"))
        self.assertIn("modèle-日本", text)
        self.assertNotIn("\\u00e8", text)

    def test_array_values_are_decoded_recursively(self):
        model = {"arrayValue": {"values": [{"stringValue": "a"},
                                            {"arrayValue": {"values": [{"intValue": "2"}]}}]}}
        record = {"timeUnixNano": str(int(time.time() * 1e9)),
                  "attributes": [attr("event.name", "api_request"),
                                 {"key": "model", "value": model}]}
        body = {"resourceLogs": [{"resource": {"attributes": [attr("service.version", "0.0.0-test")]},
                                   "scopeLogs": [{"logRecords": [record]}]}]}
        self.assertEqual(self.post(body), 200)
        self.assertEqual(self.rows()[0]["attrs"], {"model": ["a", [2]]})

    def test_kvlist_values_are_kept(self):
        kvlist = {"values": [{"key": "kind", "value": {"stringValue": "x"}}]}
        record = {"timeUnixNano": str(int(time.time() * 1e9)),
                  "attributes": [attr("event.name", "api_request"),
                                 {"key": "model", "value": {"kvlistValue": kvlist}}]}
        body = {"resourceLogs": [{"resource": {"attributes": [attr("service.version", "0.0.0-test")]},
                                   "scopeLogs": [{"logRecords": [record]}]}]}
        self.assertEqual(self.post(body), 200)
        self.assertEqual(self.rows()[0]["attrs"], {"model": kvlist})

    def test_a_file_just_past_the_cutoff_is_removed(self):
        now = 1_700_000_000.0
        cut = now - sink.KEEP_DAYS * 86400
        expired = Path(TMP) / "2001-01-04.jsonl"
        expired.write_text("{}\n")
        os.utime(expired, (cut - 1, cut - 1))
        with mock.patch.object(sink, "time", SimpleNamespace(time=lambda: now)):
            sink.prune()
        self.assertFalse(expired.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
