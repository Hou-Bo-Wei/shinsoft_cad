"""Loading the SDK takes seconds: it can be preloaded, and cancel works while it runs.

Every case runs in a fresh interpreter, where the SDK has not been imported yet.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

from claude_fake_server import claude_env  # noqa: F401

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parents[1] / "src"
LIMIT = 1.0

_PREAMBLE = f"""
import json, sys, threading, time
sys.path[:0] = [{str(SRC)!r}, {str(TESTS)!r}]
from claude_fake_server import FAKE_KEY, FakeClaude, json_reply, stall, text_reply
from shincad.llm import ClaudeClient, LlmConfig, user_message
from shincad.llm.errors import LlmCancelled, LlmRequestError
assert "anthropic" not in sys.modules

class Finder:
    \"\"\"Observes the SDK import; can make it slow or make it fail.\"\"\"
    calls, delay, broken = 0, 0.0, False
    def find_spec(self, name, path=None, target=None):
        if name == "anthropic":
            Finder.calls += 1
            time.sleep(Finder.delay)
            if Finder.broken:
                raise ImportError("blocked by the test", name=name)
        return None

sys.meta_path.insert(0, Finder())

def make(server):
    config = LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=0)
    return ClaudeClient(config, base_url=server.url)

def cancelled_after(call, seconds):
    \"\"\"Run call(cancel) in a thread, cancel it, and report how late everything was.\"\"\"
    cancel, outcome = threading.Event(), []
    def work():
        try:
            call(cancel)
            outcome.append("completed")
        except BaseException as exc:
            clean = exc.__context__ is None and exc.__cause__ is None
            outcome.append(type(exc).__name__ if clean else "chained " + type(exc).__name__)
    began = time.monotonic()
    worker = threading.Thread(target=work)
    worker.start()
    time.sleep(seconds)
    started = time.monotonic()
    cancel.set()
    worker.join(90)
    ended = time.monotonic()
    return {{"outcome": outcome, "reaction": ended - started, "late": ended - began - seconds}}
"""


def _run(body: str) -> tuple[dict, str]:
    code = _PREAMBLE + textwrap.dedent(body)
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=180
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.strip().splitlines()
    return (json.loads(lines[-1]) if lines else {}), done.stderr


def test_cancel_acts_while_the_sdk_is_still_importing() -> None:
    result, _ = _run(
        """
        Finder.delay = 6.0
        reports = []
        with FakeClaude(text_reply("好")) as server:
            client = make(server)
            calls = [
                lambda c: client.chat([user_message("x")], cancel=c),
                lambda c: list(client.stream([user_message("x")], cancel=c)),
                lambda c: client.ping(cancel=c),
                lambda c: client.list_models(cancel=c),
            ]
            for call in calls:
                reports.append(cancelled_after(call, 0.3))
            still_importing = "anthropic" not in sys.modules
            sent_while_cancelled = len(server.requests)
            answer = client.chat([user_message("x")], cancel=threading.Event()).content
        print(json.dumps({"reports": reports, "still_importing": still_importing,
                          "sent": sent_while_cancelled, "answer": answer, "imports": Finder.calls}))
        """
    )
    for report in result["reports"]:
        assert report["outcome"] == ["LlmCancelled"], result
        assert report["reaction"] < LIMIT, result
    assert result["still_importing"] is True
    assert result["sent"] == 0
    # Cancelling neither broke the import nor started a second one.
    assert result["answer"] == "好"
    assert result["imports"] == 1


def test_cancel_stays_prompt_throughout_the_real_import() -> None:
    result, _ = _run(
        """
        reports = []
        with FakeClaude(stall()) as server:
            client = make(server)
            while True:
                reports.append(cancelled_after(lambda c: client.ping(cancel=c), 0.3))
                # translate() is the last thing the module defines.
                loaded = hasattr(sys.modules.get("shincad.llm.claude_transport"), "translate")
                if loaded or len(reports) > 300:
                    break
        print(json.dumps({"reports": reports}))
        """
    )
    assert all(r["outcome"] == ["LlmCancelled"] for r in result["reports"]), result
    # "late" also counts any time the importing thread kept the canceller itself from running.
    assert max(r["late"] for r in result["reports"]) < LIMIT, result


def test_preload_imports_in_the_background_once() -> None:
    result, _ = _run(
        """
        Finder.delay = 2.0
        began = time.monotonic()
        first = ClaudeClient.preload_sdk()
        second = ClaudeClient.preload_sdk()
        returned_after = time.monotonic() - began
        pending = not first.is_set()
        assert first.wait(120)
        third = ClaudeClient.preload_sdk()
        loaded = "anthropic" in sys.modules and "shincad.llm.claude_transport" in sys.modules
        with FakeClaude(text_reply("好")) as server:
            answer = make(server).chat([user_message("x")]).content
            sent = len(server.requests)
        print(json.dumps({"returned_after": returned_after, "pending": pending, "loaded": loaded,
                          "same": first is second is third, "imports": Finder.calls,
                          "answer": answer, "sent": sent}))
        """
    )
    assert result["returned_after"] < LIMIT, result
    assert result["pending"] is True
    assert result["loaded"] is True
    assert result["same"] is True
    assert result["imports"] == 1
    assert (result["answer"], result["sent"]) == ("好", 1)


def test_failed_load_is_reported_by_the_request_and_tried_again() -> None:
    result, stderr = _run(
        """
        Finder.broken = True
        assert ClaudeClient.preload_sdk().wait(120)
        with FakeClaude(text_reply("好")) as server:
            client = make(server)
            try:
                client.chat([user_message("x")])
            except LlmRequestError as exc:
                message, chained = str(exc), exc.__context__ is not None
            sent = len(server.requests)
            Finder.broken = False
            answer = client.chat([user_message("x")]).content
        print(json.dumps({"message": message, "chained": chained, "sent": sent, "answer": answer}))
        """
    )
    assert "Claude SDK" in result["message"] and "anthropic" in result["message"]
    assert result["chained"] is False
    assert result["sent"] == 0
    assert result["answer"] == "好"
    # The background thread keeps its own failure; nothing is printed as unhandled.
    assert "Traceback" not in stderr


def test_exit_while_preloading_is_clean() -> None:
    _, stderr = _run(
        """
        Finder.delay = 0.2
        ClaudeClient.preload_sdk()
        time.sleep(0.5)
        """
    )
    assert stderr.strip() == ""
