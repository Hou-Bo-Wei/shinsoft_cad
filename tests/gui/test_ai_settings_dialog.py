"""Tests for the 「AI 助手設定」 dialog, its menu entry and the SDK preload at start-up.

Real Qt platform; conftest.py keeps the windows off the primary monitor. Every
test uses a temporary config folder, fake keys, and either a fake client or a
fake server on 127.0.0.1.
"""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QLabel,
    QLineEdit,
    QMessageBox,
    QWidget,
)

import shincad.app  # noqa: E402
from shincad.app import main  # noqa: E402
from shincad.gui.ai_settings_dialog import AiSettingsDialog  # noqa: E402
from shincad.gui.connection_check import THREAD_NAME  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.llm import (  # noqa: E402
    ClaudeClient,
    KeyInfo,
    KeyStoreError,
    LlmAuthError,
    LlmCancelled,
    LlmConfig,
    LlmConnectionError,
    create_client,
    default_config_path,
    keystore,
    load_config,
)

SAVED_KEY = "sk-ant-api03-FAKE-saved-key-00000000000000000abcd"
TYPED_KEY = "sk-ant-api03-FAKE-typed-key-00000000000000000wxyz"
UNSET_ENV = "SHINCAD_TEST_UNSET_KEY"
SONNET = "claude-sonnet-5-5"
FILE_KEY = "sk-ant-api03-FAKE-file-key-000000000000000000fghj"
ENV_KEY = "sk-ant-api03-FAKE-envv-key-000000000000000000qrst"
# Taken before any test replaces it.
_REAL_PRELOAD = ClaudeClient.preload_sdk
pytestmark = pytest.mark.skipif(not keystore.is_supported(), reason="key store needs Windows")


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No real config folder, no real key from the environment, no real host."""
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("SHINCAD_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("SHINCAD_LLM_MODEL", raising=False)
    # The environment fallback for the Claude key points at a name that is never set.
    monkeypatch.setattr("shincad.llm.config.CLAUDE_API_KEY_ENV", UNSET_ENV)
    real_lookup = socket.getaddrinfo

    def local_only(host, *args, **kwargs):  # type: ignore[no-untyped-def]
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise socket.gaierror("test tried to reach a non-local host")
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", local_only)


@pytest.fixture(autouse=True)
def sdk_reported_as_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake clients need no SDK; this keeps the dialog's progress text predictable."""
    loaded = threading.Event()
    loaded.set()
    monkeypatch.setattr(ClaudeClient, "preload_sdk", staticmethod(lambda: loaded))


@pytest.fixture(autouse=True)
def no_stray_check_threads() -> Iterator[None]:
    yield
    for thread in check_threads():
        thread.join(10)
    assert not check_threads(), "a connection test thread outlived its test"


@pytest.fixture(scope="module")
def sdk_loaded() -> None:
    """The first import of the SDK has been measured at well over a minute."""
    assert _REAL_PRELOAD().wait(300), "the Claude SDK did not finish importing"


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def pump(times: int = 5) -> None:
    for _ in range(times):
        QApplication.processEvents()


def wait_until(predicate: Callable[[], bool], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not reached in time")


def check_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == THREAD_NAME]


class FakeClient:
    """Stands in for both the factory and the client it returns."""

    def __init__(
        self, error: Exception | None = None, *, block: bool = False, ignore_cancel: bool = False
    ) -> None:
        self.error = error
        self.block = block or ignore_cancel
        self.ignore_cancel = ignore_cancel
        self.release = threading.Event()
        self.entered = threading.Event()
        self.configs: list[LlmConfig] = []
        self.claude_keys: list[str | None] = []
        self.threads: list[threading.Thread] = []

    def __call__(self, config: LlmConfig) -> "FakeClient":
        self.configs.append(config)
        return self

    def ping(self, *, cancel: threading.Event | None = None) -> float:
        assert cancel is not None
        self.threads.append(threading.current_thread())
        if self.configs[-1].provider == "anthropic":
            self.claude_keys.append(self.configs[-1].resolve_claude_key())
        self.entered.set()
        deadline = time.monotonic() + 30  # a failing test must not hang the run
        while self.block and not self.release.wait(0.01) and time.monotonic() < deadline:
            if cancel.is_set() and not self.ignore_cancel:
                raise LlmCancelled("請求已被使用者取消")
        if self.error is not None:
            raise self.error
        return 0.25


def no_client(config: LlmConfig):  # type: ignore[no-untyped-def]
    raise AssertionError("this test must not create a client")


@pytest.fixture
def open_dialog(qapp: QApplication) -> Iterator[Callable[..., AiSettingsDialog]]:
    dialogs: list[AiSettingsDialog] = []

    def make(client_factory=no_client) -> AiSettingsDialog:  # type: ignore[no-untyped-def]
        dialog = AiSettingsDialog(client_factory=client_factory)
        dialogs.append(dialog)
        dialog.show()
        pump()
        return dialog

    yield make
    for dialog in dialogs:
        if shiboken6.isValid(dialog):
            dialog.reject()
            dialog.deleteLater()
    pump()


def config_file() -> Path:
    return default_config_path()


def write_config(data: dict) -> bytes:
    config_file().parent.mkdir(parents=True, exist_ok=True)
    config_file().write_text(json.dumps(data), encoding="utf-8")
    return config_file().read_bytes()


def read_config() -> dict:
    return json.loads(config_file().read_text(encoding="utf-8"))


def snapshot() -> dict[str, bytes]:
    folder = config_file().parent
    if not folder.exists():
        return {}
    return {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}


def press(dialog: AiSettingsDialog, key: Qt.Key) -> None:
    """A key press where the keyboard would deliver it: on the focused widget."""
    QTest.keyClick(dialog.focusWidget(), key)
    pump()


def select_provider(dialog: AiSettingsDialog, provider: str) -> None:
    dialog.provider_combo.setCurrentIndex(dialog.provider_combo.findData(provider))
    pump()


def visible_text(dialog: AiSettingsDialog) -> str:
    """Every string the dialog shows or offers as help, except what the key field holds."""
    parts = [dialog.windowTitle()]
    for widget in [dialog, *dialog.findChildren(QWidget)]:
        parts += [widget.toolTip(), widget.statusTip(), widget.whatsThis(), widget.accessibleName()]
        parts.append(widget.windowTitle())
        if isinstance(widget, QLabel):
            parts.append(widget.text())
        if isinstance(widget, QLineEdit):
            parts += [widget.placeholderText(), widget.displayText()]
    return "\n".join(parts)


# ------------------------------------------------------------------ layout and fields


def test_defaults_show_claude_with_no_saved_key(open_dialog):
    dialog = open_dialog()
    assert dialog.windowTitle() == "AI 助手設定"
    assert dialog.provider() == "anthropic"
    assert dialog.claude_group.isVisible() and not dialog.gateway_group.isVisible()
    assert dialog.key_status_label.text() == "尚未設定"
    assert not dialog.delete_key_button.isEnabled()
    assert dialog.key_edit.text() == ""
    combo = dialog.claude_model_combo
    assert combo.isEditable()
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "claude-haiku-5-5",
    ]
    assert combo.currentText() == SONNET
    assert dialog.effort_combo.currentData() == "medium"
    efforts = [dialog.effort_combo.itemData(i) for i in range(dialog.effort_combo.count())]
    assert efforts == ["low", "medium", "high", "xhigh", "max"]
    assert not dialog.cancel_test_button.isVisible() and not dialog.progress.isVisible()
    assert snapshot() == {}, "opening the dialog must not write anything"


def test_provider_choice_shows_only_its_fields(open_dialog):
    dialog = open_dialog()
    select_provider(dialog, "openai")
    assert dialog.gateway_group.isVisible() and not dialog.claude_group.isVisible()
    assert not dialog.key_edit.isVisible()
    assert dialog.base_url_edit.isVisible() and dialog.key_env_edit.isVisible()
    select_provider(dialog, "anthropic")
    assert dialog.claude_group.isVisible() and not dialog.base_url_edit.isVisible()


def test_key_field_is_masked_until_shown(open_dialog):
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Password
    assert TYPED_KEY not in dialog.key_edit.displayText()
    dialog.show_key_button.click()
    assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Normal
    assert dialog.show_key_button.text() == "隱藏"
    dialog.show_key_button.click()
    assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Password
    assert dialog.show_key_button.text() == "顯示"


def test_saved_key_status_and_key_never_read_back(open_dialog, monkeypatch):
    keystore.save_api_key(SAVED_KEY)

    def refuse() -> str:
        raise AssertionError("the dialog must not read the saved key")

    monkeypatch.setattr(keystore, "load_api_key", refuse)
    dialog = open_dialog()
    date = datetime.now().strftime("%Y-%m-%d")
    assert dialog.key_status_label.text() == f"已儲存，結尾 ····abcd，更新於 {date}"
    assert dialog.key_edit.text() == ""
    assert dialog.delete_key_button.isEnabled()
    assert SAVED_KEY not in visible_text(dialog)


def test_saved_date_is_shown_in_local_time(open_dialog, monkeypatch):
    saved_at = datetime(2026, 11, 25, 23, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(keystore, "api_key_info", lambda: KeyInfo(True, "abcd", saved_at))
    dialog = open_dialog()
    assert saved_at.astimezone().strftime("%Y-%m-%d") in dialog.key_status_label.text()


def test_unreadable_key_file_is_reported_and_can_be_deleted(open_dialog, monkeypatch):
    path = keystore.key_store_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a key file")
    dialog = open_dialog()
    assert dialog.key_status_label.text() == "無法讀取"
    problem = dialog.key_problem_label
    assert problem.isVisible() and "已損毀或無法解密" in problem.text()
    assert problem.height() >= problem.heightForWidth(problem.width()), "message is clipped"
    assert dialog.delete_key_button.isEnabled()
    monkeypatch.setattr(dialog, "_confirm_delete", lambda: True)
    dialog.delete_key_button.click()
    assert not path.exists()
    assert dialog.key_status_label.text() == "尚未設定"
    assert not problem.isVisible()


# ------------------------------------------------------------------ saving


def test_saving_a_new_key_replaces_the_old_one(open_dialog):
    keystore.save_api_key(SAVED_KEY)
    dialog = open_dialog()
    dialog.key_edit.setText(f"  {TYPED_KEY}\t")
    QTest.keyClick(dialog.key_edit, Qt.Key.Key_Return)  # Enter means 儲存
    assert dialog.result() == AiSettingsDialog.DialogCode.Accepted
    assert not dialog.isVisible()
    assert keystore.load_api_key() == TYPED_KEY
    assert dialog.key_edit.text() == ""
    assert "sk-ant" not in config_file().read_text(encoding="utf-8")


def test_empty_key_field_keeps_the_saved_key(open_dialog):
    keystore.save_api_key(SAVED_KEY)
    key_bytes = keystore.key_store_path().read_bytes()
    dialog = open_dialog()
    dialog.key_edit.setText("   ")
    dialog.claude_model_combo.setCurrentText("claude-opus-5-5")
    dialog.effort_combo.setCurrentIndex(dialog.effort_combo.findData("high"))
    dialog.save_button.click()
    assert dialog.result() == AiSettingsDialog.DialogCode.Accepted
    assert keystore.key_store_path().read_bytes() == key_bytes
    config = load_config()
    assert (config.provider, config.claude_model, config.effort) == (
        "anthropic",
        "claude-opus-5-5",
        "high",
    )
    reopened = open_dialog()
    assert reopened.claude_model_combo.currentText() == "claude-opus-5-5"
    assert reopened.effort_combo.currentData() == "high"


def test_custom_model_name_is_saved(open_dialog):
    dialog = open_dialog()
    dialog.claude_model_combo.setCurrentText("  claude-custom-1 ")
    dialog.save_button.click()
    assert load_config().claude_model == "claude-custom-1"


@pytest.mark.parametrize("how", ["button", "escape", "close"])
@pytest.mark.parametrize("existing", [True, False])
def test_cancel_changes_nothing(open_dialog, how, existing):
    if existing:
        keystore.save_api_key(SAVED_KEY)
        write_config({"provider": "anthropic", "effort": "low", "timeout_read": 33})
    before = snapshot()
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    dialog.claude_model_combo.setCurrentText("claude-haiku-5-5")
    select_provider(dialog, "openai")
    dialog.base_url_edit.setText("http://127.0.0.1:9/v1")
    if how == "button":
        dialog.cancel_button.click()
    elif how == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.close()
    pump()
    assert not dialog.isVisible()
    assert dialog.result() == AiSettingsDialog.DialogCode.Rejected
    assert snapshot() == before
    assert dialog.key_edit.text() == ""


@pytest.mark.parametrize("bad", ["sk-ant-api03-has space-inside", "sk-ant-全形金鑰"])
def test_invalid_key_keeps_dialog_open_and_input(open_dialog, bad):
    keystore.save_api_key(SAVED_KEY)
    before = snapshot()
    dialog = open_dialog()
    dialog.key_edit.setText(bad)
    dialog.save_button.click()
    pump()
    assert dialog.isVisible()
    assert dialog.key_edit.text() == bad
    assert dialog.error_label.isVisible() and "API 金鑰" in dialog.error_label.text()
    assert bad not in visible_text(dialog)
    assert snapshot() == before
    dialog.key_edit.setText(TYPED_KEY)
    assert not dialog.error_label.isVisible(), "editing clears the stale message"


def test_key_store_failure_is_reported_and_input_kept(open_dialog):
    before = write_config({"provider": "anthropic", "effort": "low"})
    keystore.key_store_path().mkdir()  # nothing can be written over a folder
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    dialog.effort_combo.setCurrentIndex(dialog.effort_combo.findData("max"))
    dialog.save_button.click()
    pump()
    assert dialog.isVisible()
    assert "無法儲存 API 金鑰" in dialog.error_label.text()
    assert dialog.key_edit.text() == TYPED_KEY
    assert dialog.effort_combo.currentData() == "max"
    assert TYPED_KEY not in visible_text(dialog)
    assert config_file().read_bytes() == before, "nothing else changes if the key is not stored"


def test_config_write_failure_says_the_key_was_saved(open_dialog):
    dialog = open_dialog()
    config_file().mkdir(parents=True)  # makes the config write fail
    dialog.key_edit.setText(TYPED_KEY)
    dialog.save_button.click()
    pump()
    assert dialog.isVisible()
    message = dialog.error_label.text()
    assert "新的 API 金鑰已經儲存" in message and "設定檔寫入失敗" in message
    assert "結尾 ····wxyz" in dialog.key_status_label.text()
    assert dialog.key_edit.text() == TYPED_KEY
    assert TYPED_KEY not in visible_text(dialog)


def test_gateway_settings_are_saved_and_claude_settings_kept(open_dialog):
    write_config({"provider": "anthropic", "claude_model": "claude-opus-5-5", "timeout_read": 33})
    dialog = open_dialog()
    select_provider(dialog, "openai")
    dialog.base_url_edit.setText(" http://127.0.0.1:4999/v1 ")
    dialog.gateway_model_edit.setText("local-model")
    dialog.key_env_edit.setText(UNSET_ENV)
    dialog.verify_tls_check.setChecked(False)
    dialog.save_button.click()
    assert dialog.result() == AiSettingsDialog.DialogCode.Accepted
    config = load_config()
    assert config.provider == "openai"
    assert config.base_url == "http://127.0.0.1:4999/v1"
    assert (config.model, config.api_key_env, config.verify_tls) == ("local-model", UNSET_ENV, False)
    assert (config.claude_model, config.timeout_read) == ("claude-opus-5-5", 33)
    assert "api_key" not in read_config()


def test_typed_key_is_saved_even_after_switching_provider(open_dialog):
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    select_provider(dialog, "openai")
    dialog.save_button.click()
    assert keystore.load_api_key() == TYPED_KEY
    assert load_config().provider == "openai"
    assert "sk-ant" not in config_file().read_text(encoding="utf-8")


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_gateway_key_already_in_the_file_is_preserved(open_dialog, provider):
    gateway_key = "sk-litellm-FAKE-gateway-key-12345"
    write_config({"base_url": "http://127.0.0.1:4000/v1", "api_key": gateway_key})
    dialog = open_dialog()
    select_provider(dialog, provider)
    dialog.save_button.click()
    assert read_config()["api_key"] == gateway_key
    assert load_config().resolve_gateway_key() == gateway_key
    assert gateway_key not in visible_text(dialog)


def test_plain_claude_key_in_the_file_is_warned_about_and_removed(open_dialog):
    write_config({"provider": "anthropic", "api_key": SAVED_KEY})
    dialog = open_dialog()
    assert "未加密的 API 金鑰" in dialog.warning_label.text()
    assert SAVED_KEY not in visible_text(dialog)
    dialog.save_button.click()
    assert "sk-ant" not in config_file().read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("provider", "field", "value"),
    [
        ("anthropic", "claude_model_combo", TYPED_KEY),
        ("openai", "base_url_edit", f"http://user:{TYPED_KEY}@127.0.0.1/v1"),
        ("openai", "gateway_model_edit", TYPED_KEY),
        ("openai", "key_env_edit", TYPED_KEY),
        ("openai", "key_env_edit", "sk-gateway-not-a-variable-name"),
        ("openai", "base_url_edit", "ftp://127.0.0.1/v1"),
        ("openai", "base_url_edit", "  "),
        ("openai", "gateway_model_edit", ""),
        ("anthropic", "claude_model_combo", ""),
        ("anthropic", "claude_model_combo", "two words"),
    ],
)
def test_unacceptable_fields_are_not_written(open_dialog, provider, field, value):
    dialog = open_dialog()
    select_provider(dialog, provider)
    widget = getattr(dialog, field)
    if field == "claude_model_combo":
        widget.setCurrentText(value)
    else:
        widget.setText(value)
    dialog.save_button.click()
    pump()
    assert dialog.isVisible()
    assert dialog.error_label.text()
    assert TYPED_KEY not in dialog.error_label.text()
    assert snapshot() == {}


def test_environment_overrides_are_shown_but_not_written(open_dialog, monkeypatch):
    write_config({"base_url": "http://127.0.0.1:4000/v1", "model": "file-model"})
    monkeypatch.setenv("SHINCAD_LLM_BASE_URL", "http://127.0.0.1:4555/v1")
    monkeypatch.setenv("SHINCAD_LLM_MODEL", "env-model")
    dialog = open_dialog()
    assert dialog.base_url_edit.text() == "http://127.0.0.1:4555/v1"
    assert dialog.gateway_model_edit.text() == "env-model"
    assert not dialog.base_url_edit.isEnabled() and not dialog.gateway_model_edit.isEnabled()
    assert "SHINCAD_LLM_BASE_URL" in dialog.override_label.text()
    dialog.save_button.click()
    data = read_config()
    assert (data["base_url"], data["model"]) == ("http://127.0.0.1:4000/v1", "file-model")


def test_broken_config_file_is_reported_and_replaced_only_on_save(open_dialog):
    config_file().parent.mkdir(parents=True)
    config_file().write_text("{not json", encoding="utf-8")
    dialog = open_dialog()
    assert "設定檔無法讀取" in dialog.warning_label.text()
    dialog.reject()
    assert config_file().read_text(encoding="utf-8") == "{not json"
    again = open_dialog()
    again.save_button.click()
    assert load_config().provider == "anthropic"


# ------------------------------------------------------------------ deleting the key


@pytest.mark.parametrize(("answer", "remains"), [("保留", True), ("刪除", False)])
def test_delete_asks_for_confirmation(open_dialog, answer, remains):
    keystore.save_api_key(SAVED_KEY)
    dialog = open_dialog()
    asked: list[str] = []

    def respond() -> None:
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            QTimer.singleShot(20, respond)
            return
        asked.append(box.text() + box.informativeText())
        next(button for button in box.buttons() if button.text() == answer).click()

    QTimer.singleShot(20, respond)
    dialog.delete_key_button.click()
    assert asked and "確定要刪除" in asked[0]
    assert (keystore.load_api_key() == SAVED_KEY) is remains
    assert (dialog.key_status_label.text() == "尚未設定") is not remains
    assert dialog.delete_key_button.isEnabled() is remains
    assert dialog.isVisible()


def test_delete_failure_is_reported(open_dialog, monkeypatch):
    keystore.save_api_key(SAVED_KEY)
    dialog = open_dialog()

    def fail() -> bool:
        raise KeyStoreError("無法刪除 API 金鑰檔：拒絕存取")

    monkeypatch.setattr(keystore, "delete_api_key", fail)
    monkeypatch.setattr(dialog, "_confirm_delete", lambda: True)
    dialog.delete_key_button.click()
    assert "無法刪除" in dialog.error_label.text()
    assert "結尾 ····abcd" in dialog.key_status_label.text()


# ------------------------------------------------------------------ what counts as a key

NOT_A_KEY = {
    "password": "Hunter2-NotAKey!",
    "quoted": f'"{TYPED_KEY}"',
    "assignment": f"ANTHROPIC_API_KEY={TYPED_KEY}",
    "truncated": TYPED_KEY[:9],
    "single-letter": "v",
    "one-short": TYPED_KEY[:29],
    "no-prefix": "x" * 60,
}


@pytest.mark.parametrize("action", ["save", "test"])
@pytest.mark.parametrize("junk", NOT_A_KEY.values(), ids=NOT_A_KEY.keys())
def test_text_that_is_not_an_anthropic_key_is_refused(open_dialog, junk, action):
    keystore.save_api_key(SAVED_KEY)
    before = snapshot()
    fake = FakeClient()
    dialog = open_dialog(fake)
    dialog.key_edit.setText(junk)
    (dialog.save_button if action == "save" else dialog.test_button).click()
    pump()
    assert dialog.isVisible()
    message = dialog.error_label.text()
    assert "sk-ant-" in message and "30" in message and "金鑰" in message
    assert not dialog.progress.isVisible() and not check_threads()
    assert fake.configs == [], "nothing may be sent"
    assert snapshot() == before and keystore.load_api_key() == SAVED_KEY
    assert dialog.key_edit.text() == junk
    if len(junk) > 1:
        assert junk not in visible_text(dialog)


def test_junk_in_the_hidden_key_field_is_refused_on_the_gateway_too(open_dialog):
    keystore.save_api_key(SAVED_KEY)
    before = snapshot()
    dialog = open_dialog()
    dialog.key_edit.setText("Hunter2-NotAKey!")
    select_provider(dialog, "openai")
    dialog.save_button.click()
    assert dialog.isVisible() and "Claude 設定" in dialog.error_label.text()
    assert snapshot() == before


def test_shortest_acceptable_key_is_saved(open_dialog):
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY[:30])
    dialog.save_button.click()
    assert keystore.load_api_key() == TYPED_KEY[:30]


# ------------------------------------------------------------------ typing a model name


@pytest.mark.parametrize("finish", ["click", "enter", "tab"])
@pytest.mark.parametrize("typed", ["claude-opus-5", "claude-sonnet-5", "claude-haiku-5"])
def test_typed_model_name_is_not_completed_into_a_listed_one(open_dialog, typed, finish):
    dialog = open_dialog()
    edit = dialog.claude_model_combo.lineEdit()
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, typed)
    pump()
    assert dialog.claude_model_combo.currentText() == typed
    if finish == "enter":
        QTest.keyClick(edit, Qt.Key.Key_Return)
    else:
        if finish == "tab":
            QTest.keyClick(edit, Qt.Key.Key_Tab)
        dialog.save_button.click()
    pump()
    assert not dialog.isVisible()
    assert load_config().claude_model == typed


# ------------------------------------------------------------------ keyboard around a test


@pytest.mark.parametrize("key", [Qt.Key.Key_Space, Qt.Key.Key_Return])
@pytest.mark.parametrize("outcome", ["success", "failure", "cancel"])
@pytest.mark.parametrize("start", ["key_edit", "test_button"])
def test_a_key_press_after_a_test_does_not_save(open_dialog, start, outcome, key):
    keystore.save_api_key(SAVED_KEY)
    before = snapshot()
    error = LlmConnectionError("無法連線") if outcome == "failure" else None
    fake = FakeClient(error, block=True)
    dialog = open_dialog(fake)
    dialog.key_edit.setText(TYPED_KEY)
    getattr(dialog, start).setFocus()
    dialog.test_button.click()
    assert fake.entered.wait(10)
    pump()
    assert dialog.focusWidget() is dialog.cancel_test_button
    if outcome == "cancel":
        press(dialog, key)
    else:
        fake.release.set()
    wait_until(lambda: dialog.test_button.isEnabled() and not dialog.progress.isVisible())
    assert dialog.focusWidget() is dialog.test_button
    wait_until(lambda: not check_threads())
    fake.release.clear()
    fake.entered.clear()
    press(dialog, key)
    assert dialog.isVisible() and snapshot() == before
    assert fake.entered.wait(10), "the key press belongs to the focused test button"
    fake.release.set()
    wait_until(lambda: not check_threads())


def test_focus_moved_during_a_test_is_left_alone(open_dialog):
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    dialog.test_button.click()
    assert fake.entered.wait(10)
    dialog.cancel_button.setFocus()
    fake.release.set()
    wait_until(lambda: "連線成功" in dialog.result_label.text())
    assert dialog.focusWidget() is dialog.cancel_button


@pytest.mark.parametrize(
    ("provider", "field"), [("anthropic", "key_edit"), ("openai", "base_url_edit")]
)
def test_enter_in_a_text_field_still_saves_after_a_test(open_dialog, provider, field):
    dialog = open_dialog(FakeClient())
    select_provider(dialog, provider)
    dialog.test_button.setFocus()
    dialog.test_button.click()
    wait_until(lambda: "連線成功" in dialog.result_label.text())
    getattr(dialog, field).setFocus()
    press(dialog, Qt.Key.Key_Return)
    assert dialog.result() == AiSettingsDialog.DialogCode.Accepted


@pytest.mark.parametrize("name", ["show_key_button", "delete_key_button"])
def test_enter_on_a_secondary_button_means_save(open_dialog, monkeypatch, name):
    keystore.save_api_key(SAVED_KEY)
    dialog = open_dialog()
    pressed: list[str] = []
    dialog.show_key_button.toggled.connect(lambda on: on and pressed.append("show"))
    monkeypatch.setattr(dialog, "_confirm_delete", lambda: bool(pressed.append("delete")))
    getattr(dialog, name).setFocus()
    press(dialog, Qt.Key.Key_Return)
    assert dialog.result() == AiSettingsDialog.DialogCode.Accepted
    assert pressed == [] and keystore.load_api_key() == SAVED_KEY


def test_starting_a_test_hides_a_revealed_key(open_dialog):
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    dialog.key_edit.setText(TYPED_KEY)
    dialog.show_key_button.click()
    assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Normal
    dialog.test_button.click()
    assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Password
    assert not dialog.show_key_button.isChecked() and dialog.show_key_button.text() == "顯示"
    assert dialog.key_edit.text() == TYPED_KEY
    fake.release.set()
    wait_until(lambda: "連線成功" in dialog.result_label.text())


@pytest.mark.parametrize("how", ["cancel", "escape", "close", "save"])
def test_closing_hides_the_key_again(open_dialog, how):
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    dialog.show_key_button.click()
    if how == "cancel":
        dialog.cancel_button.click()
    elif how == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    elif how == "close":
        dialog.close()
    else:
        dialog.save_button.click()
    assert not dialog.isVisible()
    assert not dialog.show_key_button.isChecked()
    assert dialog.key_edit.echoMode() == QLineEdit.EchoMode.Password
    assert dialog.key_edit.text() == ""


# ------------------------------------------------------------------ a request that ignores cancel


def test_cancel_drops_a_request_that_ignores_it(open_dialog):
    fake = FakeClient(ignore_cancel=True)
    dialog = open_dialog(fake)
    try:
        dialog.test_button.click()
        assert fake.entered.wait(10)
        assert fake.threads[0].daemon, "a hung request must not keep the application alive"
        dialog.cancel_test_button.click()
        pump()
        assert "已取消" in dialog.result_label.text()
        assert dialog.test_button.isEnabled() and dialog.key_edit.isEnabled()
        assert dialog.provider_combo.isEnabled()
        assert not dialog.progress.isVisible() and not dialog.cancel_test_button.isVisible()
        assert fake.threads[0].is_alive()
    finally:
        fake.release.set()
    wait_until(lambda: not check_threads())
    pump(20)
    assert "已取消" in dialog.result_label.text(), "the abandoned result is ignored"


@pytest.mark.parametrize("how", ["cancel", "escape", "close", "save"])
def test_closing_does_not_wait_for_a_request_that_ignores_cancel(open_dialog, how):
    fake = FakeClient(ignore_cancel=True)
    dialog = open_dialog(fake)
    try:
        dialog.test_button.click()
        assert fake.entered.wait(10)
        started = time.monotonic()
        if how == "cancel":
            dialog.cancel_button.click()
        elif how == "escape":
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
        elif how == "close":
            dialog.close()
        else:
            dialog.save_button.click()
        assert time.monotonic() - started < 1.0
        assert not dialog.isVisible()
    finally:
        fake.release.set()
    wait_until(lambda: not check_threads())
    pump(20)


# ------------------------------------------------------------------ keys that remain in effect


def delete_saved_key(dialog: AiSettingsDialog, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(dialog, "_confirm_delete", lambda: True)
    dialog.delete_key_button.click()
    pump()
    return dialog.result_label.text()


def fail_config_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "存取被拒。")

    monkeypatch.setattr("shincad.gui.ai_settings_dialog.save_config", fail)


@pytest.mark.parametrize("in_file", [True, False])
@pytest.mark.parametrize("in_environment", [True, False])
def test_delete_names_the_key_sources_that_remain(
    open_dialog, monkeypatch, in_file, in_environment
):
    keystore.save_api_key(SAVED_KEY)
    if in_file:
        write_config({"provider": "anthropic", "api_key": FILE_KEY})
    if in_environment:
        monkeypatch.setenv(UNSET_ENV, ENV_KEY)
    dialog = open_dialog()
    text = delete_saved_key(dialog, monkeypatch)
    assert "已刪除儲存的金鑰" in text
    assert (str(config_file()) in text and "未加密" in text) is in_file
    assert (f"環境變數 {UNSET_ENV}" in text) is in_environment
    if in_file:
        assert load_config().resolve_claude_key() == FILE_KEY, "the message tells the truth"
    elif in_environment:
        assert load_config().resolve_claude_key() == ENV_KEY
    else:
        assert text == "已刪除儲存的金鑰。"
    shown = visible_text(dialog)
    assert FILE_KEY not in shown and ENV_KEY not in shown


def test_delete_does_not_name_a_gateway_key_in_the_file(open_dialog, monkeypatch):
    keystore.save_api_key(SAVED_KEY)
    write_config({"base_url": "http://127.0.0.1:4000/v1", "api_key": "sk-litellm-FAKE-12345"})
    dialog = open_dialog()
    assert delete_saved_key(dialog, monkeypatch) == "已刪除儲存的金鑰。"


@pytest.mark.parametrize("typed", [TYPED_KEY, ""], ids=["new-key", "no-new-key"])
def test_failed_config_write_names_the_plain_key_still_in_effect(open_dialog, monkeypatch, typed):
    write_config({"provider": "anthropic", "api_key": FILE_KEY})
    fail_config_writes(monkeypatch)
    dialog = open_dialog()
    dialog.key_edit.setText(typed)
    dialog.save_button.click()
    pump()
    message = dialog.error_label.text()
    assert dialog.isVisible() and "設定檔寫入失敗" in message
    assert ("新的 API 金鑰已經儲存" in message) is bool(typed)
    assert "仍使用設定檔" in message and "未加密" in message and str(config_file()) in message
    assert load_config().resolve_claude_key() == FILE_KEY, "the message tells the truth"
    shown = visible_text(dialog)
    assert FILE_KEY not in shown and (not typed or typed not in shown)


@pytest.mark.parametrize("typed", [TYPED_KEY, ""], ids=["new-key", "no-new-key"])
def test_failed_config_write_names_the_environment_key_only_while_it_is_used(
    open_dialog, monkeypatch, typed
):
    monkeypatch.setenv(UNSET_ENV, ENV_KEY)
    fail_config_writes(monkeypatch)
    dialog = open_dialog()
    dialog.key_edit.setText(typed)
    dialog.save_button.click()
    pump()
    # A newly saved key takes precedence over the environment variable.
    assert (f"仍使用環境變數 {UNSET_ENV}" in dialog.error_label.text()) is not bool(typed)
    assert ENV_KEY not in visible_text(dialog)


# ------------------------------------------------------------------ the first SDK import


def test_loading_message_while_the_sdk_is_imported(open_dialog, monkeypatch):
    loaded = threading.Event()
    monkeypatch.setattr(ClaudeClient, "preload_sdk", staticmethod(lambda: loaded))
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    dialog.test_button.click()
    pump()
    text = dialog.result_label.text()
    assert "正在載入" in text and "SDK" in text and "正在測試" not in text
    assert dialog.progress.isVisible() and dialog.cancel_test_button.isVisible()
    loaded.set()
    wait_until(lambda: "正在測試" in dialog.result_label.text())
    assert "正在載入" not in dialog.result_label.text()
    fake.release.set()
    wait_until(lambda: "連線成功" in dialog.result_label.text())


def test_gateway_test_does_not_load_the_sdk(open_dialog, monkeypatch):
    def fail() -> None:
        raise AssertionError("the gateway needs no Claude SDK")

    monkeypatch.setattr(ClaudeClient, "preload_sdk", staticmethod(fail))
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    select_provider(dialog, "openai")
    dialog.test_button.click()
    pump()
    assert "正在測試" in dialog.result_label.text()
    fake.release.set()
    wait_until(lambda: "連線成功" in dialog.result_label.text())


# ------------------------------------------------------------------ wording


def test_gateway_401_gives_gateway_advice_once(open_dialog):
    dialog = open_dialog(FakeClient(LlmAuthError("授權失敗（HTTP 401）", status=401)))
    select_provider(dialog, "openai")
    dialog.test_button.click()
    wait_until(lambda: "連線失敗" in dialog.result_label.text())
    text = dialog.result_label.text()
    assert text.count("無效或已過期") == 1 and text.count("請") == 1
    assert "金鑰環境變數" in text and "HTTP 401" in text


def test_key_store_messages_use_the_name_of_the_dialog(open_dialog):
    path = keystore.key_store_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a key file")
    dialog = open_dialog()
    problem = dialog.key_problem_label.text()
    assert "「AI 助手設定」" in problem and "「AI 設定」" not in problem


def test_key_store_message_from_a_connection_test_uses_the_name_of_the_dialog(open_dialog):
    dialog = open_dialog(FakeClient(KeyStoreError("請到「AI 設定」重新輸入金鑰。")))
    dialog.test_button.click()
    wait_until(lambda: "連線失敗" in dialog.result_label.text())
    assert "「AI 助手設定」" in dialog.result_label.text()


def test_key_field_context_menu_is_traditional_chinese(open_dialog):
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    menu = dialog.key_edit.createStandardContextMenu()
    texts = [action.text().split("\t")[0] for action in menu.actions() if action.text()]
    menu.deleteLater()
    for expected in ("復原", "剪下", "複製", "貼上", "刪除", "全部選擇"):
        assert any(expected in text for text in texts), (expected, texts)
    assert not any("Paste" in text or "Undo" in text for text in texts)


@pytest.mark.parametrize(
    "name",
    ["warning_label", "key_status_label", "key_problem_label", "result_label", "error_label"],
)
def test_messages_are_never_rich_text(open_dialog, name):
    assert getattr(open_dialog(), name).textFormat() == Qt.TextFormat.PlainText


def test_warnings_never_show_a_key(open_dialog):
    write_config({TYPED_KEY: 1})  # the "unknown setting" message quotes the name
    dialog = open_dialog()
    assert "設定檔無法讀取" in dialog.warning_label.text()
    assert "***" in dialog.warning_label.text()
    assert TYPED_KEY not in visible_text(dialog)


# ------------------------------------------------------------------ both providers' fields


def test_saving_on_the_gateway_also_saves_claude_edits(open_dialog):
    dialog = open_dialog()
    dialog.claude_model_combo.setCurrentText("claude-haiku-5-5")
    dialog.effort_combo.setCurrentIndex(dialog.effort_combo.findData("high"))
    dialog.key_edit.setText(TYPED_KEY)
    select_provider(dialog, "openai")
    dialog.save_button.click()
    config = load_config()
    assert (config.provider, config.claude_model, config.effort) == (
        "openai",
        "claude-haiku-5-5",
        "high",
    )
    assert keystore.load_api_key() == TYPED_KEY


def test_saving_on_claude_also_saves_gateway_edits(open_dialog):
    dialog = open_dialog()
    select_provider(dialog, "openai")
    dialog.base_url_edit.setText("http://127.0.0.1:4999/v1")
    dialog.gateway_model_edit.setText("local-model")
    dialog.key_env_edit.setText(UNSET_ENV)
    dialog.verify_tls_check.setChecked(False)
    select_provider(dialog, "anthropic")
    dialog.save_button.click()
    config = load_config()
    assert config.provider == "anthropic"
    assert (config.base_url, config.model, config.api_key_env, config.verify_tls) == (
        "http://127.0.0.1:4999/v1",
        "local-model",
        UNSET_ENV,
        False,
    )


@pytest.mark.parametrize(
    ("edited", "field", "value", "section"),
    [
        ("openai", "base_url_edit", "ftp://127.0.0.1/v1", "本地閘道設定"),
        ("openai", "gateway_model_edit", "", "本地閘道設定"),
        ("openai", "key_env_edit", TYPED_KEY, "本地閘道設定"),
        ("anthropic", "claude_model_combo", "two words", "Claude 設定"),
    ],
    ids=["url", "empty-model", "key-in-env-name", "claude-model"],
)
def test_bad_edit_in_the_hidden_section_is_reported_not_dropped(
    open_dialog, edited, field, value, section
):
    dialog = open_dialog()
    select_provider(dialog, edited)
    widget = getattr(dialog, field)
    if field == "claude_model_combo":
        widget.setCurrentText(value)
    else:
        widget.setText(value)
    select_provider(dialog, "openai" if edited == "anthropic" else "anthropic")
    dialog.save_button.click()
    pump()
    assert dialog.isVisible() and section in dialog.error_label.text()
    assert TYPED_KEY not in dialog.error_label.text()
    assert snapshot() == {}


def test_untouched_hidden_fields_are_preserved_and_do_not_block_saving(open_dialog):
    # A name the dialog would not accept if it were typed there.
    write_config({"provider": "anthropic", "api_key_env": "MY-KEY", "model": "file-model"})
    dialog = open_dialog()
    dialog.save_button.click()
    assert dialog.result() == AiSettingsDialog.DialogCode.Accepted
    assert (read_config()["api_key_env"], read_config()["model"]) == ("MY-KEY", "file-model")


# ------------------------------------------------------------------ delete confirmation keys


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape])
def test_enter_and_escape_in_the_delete_confirmation_keep_the_key(open_dialog, key):
    keystore.save_api_key(SAVED_KEY)
    dialog = open_dialog()
    seen: list[tuple[str, str]] = []
    stuck: list[bool] = []

    def respond() -> None:
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            QTimer.singleShot(20, respond)
            return
        seen.append((box.defaultButton().text(), box.escapeButton().text()))
        QTest.keyClick(box.focusWidget() or box, key)
        if box.isVisible():
            stuck.append(True)
            box.reject()

    QTimer.singleShot(20, respond)
    dialog.delete_key_button.click()
    assert seen == [("保留", "保留")] and not stuck
    assert keystore.load_api_key() == SAVED_KEY
    assert dialog.isVisible()


# ------------------------------------------------------------------ connection test


@pytest.mark.parametrize(("typed", "expected"), [(TYPED_KEY, TYPED_KEY), ("", SAVED_KEY)])
def test_connection_test_uses_what_the_dialog_holds_without_saving(open_dialog, typed, expected):
    keystore.save_api_key(SAVED_KEY)
    before = snapshot()
    fake = FakeClient()
    dialog = open_dialog(fake)
    dialog.key_edit.setText(typed)
    dialog.claude_model_combo.setCurrentText("claude-opus-5-5")
    dialog.effort_combo.setCurrentIndex(dialog.effort_combo.findData("low"))
    dialog.test_button.click()
    wait_until(lambda: "連線成功" in dialog.result_label.text())
    assert fake.claude_keys == [expected]
    config = fake.configs[0]
    assert (config.claude_model, config.effort, config.max_retries) == ("claude-opus-5-5", "low", 0)
    assert "claude-opus-5-5" in dialog.result_label.text()
    assert fake.threads[0] is not threading.main_thread()
    assert snapshot() == before
    assert dialog.key_edit.text() == typed


def test_connection_test_prefers_saved_key_over_old_key_in_file(open_dialog):
    write_config({"provider": "anthropic", "api_key": TYPED_KEY})
    keystore.save_api_key(SAVED_KEY)
    fake = FakeClient()
    dialog = open_dialog(fake)
    dialog.test_button.click()
    wait_until(lambda: "連線成功" in dialog.result_label.text())
    assert fake.claude_keys == [SAVED_KEY]


def test_connection_test_of_gateway_uses_the_fields(open_dialog):
    fake = FakeClient()
    dialog = open_dialog(fake)
    select_provider(dialog, "openai")
    dialog.base_url_edit.setText("http://127.0.0.1:4321/v1")
    dialog.gateway_model_edit.setText("local-model")
    dialog.key_env_edit.setText(UNSET_ENV)
    dialog.key_edit.setText("hidden field is ignored by a gateway test")
    dialog.test_button.click()
    wait_until(lambda: "連線成功" in dialog.result_label.text())
    config = fake.configs[0]
    assert (config.provider, config.base_url, config.model) == (
        "openai",
        "http://127.0.0.1:4321/v1",
        "local-model",
    )
    assert config.api_key is None
    assert snapshot() == {}


def test_connection_test_rejects_a_malformed_key_without_a_request(open_dialog):
    dialog = open_dialog(no_client)
    dialog.key_edit.setText("sk-ant two parts")
    dialog.test_button.click()
    assert "API 金鑰" in dialog.error_label.text()
    assert not dialog.progress.isVisible() and not check_threads()


def test_busy_state_and_cancel(open_dialog):
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    dialog.key_edit.setText(TYPED_KEY)
    dialog.test_button.click()
    assert fake.entered.wait(10)
    pump()
    assert dialog.progress.isVisible() and dialog.cancel_test_button.isVisible()
    assert not dialog.test_button.isEnabled()
    assert not dialog.key_edit.isEnabled() and not dialog.provider_combo.isEnabled()
    assert "正在測試" in dialog.result_label.text()
    dialog.cancel_test_button.click()
    wait_until(lambda: "已取消" in dialog.result_label.text())
    assert not dialog.progress.isVisible() and not dialog.cancel_test_button.isVisible()
    assert dialog.test_button.isEnabled() and dialog.key_edit.isEnabled()
    assert dialog.key_edit.text() == TYPED_KEY
    wait_until(lambda: not check_threads())
    # A second test works after a cancelled one.
    fake.block = False
    dialog.test_button.click()
    wait_until(lambda: "連線成功" in dialog.result_label.text())


@pytest.mark.parametrize("how", ["cancel", "escape", "close", "save"])
def test_closing_mid_test_leaves_no_thread(open_dialog, how):
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    dialog.test_button.click()
    assert fake.entered.wait(10)
    started = time.monotonic()
    if how == "cancel":
        dialog.cancel_button.click()
    elif how == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    elif how == "close":
        dialog.close()
    else:
        dialog.save_button.click()
    assert time.monotonic() - started < 1.0
    assert not dialog.isVisible()
    wait_until(lambda: not fake.threads[0].is_alive() and not check_threads(), 3)
    pump(20)


def test_destroying_the_dialog_mid_test_cancels_it(open_dialog):
    fake = FakeClient(block=True)
    dialog = open_dialog(fake)
    dialog.test_button.click()
    assert fake.entered.wait(10)
    dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(dialog)
    wait_until(lambda: not fake.threads[0].is_alive())


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            LlmAuthError("Claude API 金鑰無效或已過期（HTTP 401）。", status=401),
            "API 金鑰無效或已過期",
        ),
        (LlmAuthError("此金鑰沒有權限（HTTP 403）", status=403), "沒有權限"),
        (LlmAuthError("尚未設定 Claude API 金鑰。"), "尚未設定 Claude API 金鑰"),
        (KeyStoreError("API 金鑰檔已損毀"), "已損毀"),
        (LlmConnectionError(f"無法連上 {TYPED_KEY}"), "無法連上 ***"),
        (RuntimeError(f"boom {TYPED_KEY}"), "未預期的錯誤（RuntimeError）"),
    ],
)
def test_connection_failures_are_explained_without_the_key(open_dialog, error, expected):
    dialog = open_dialog(FakeClient(error))
    dialog.key_edit.setText(TYPED_KEY)
    dialog.test_button.click()
    wait_until(lambda: "連線失敗" in dialog.result_label.text())
    assert expected in dialog.result_label.text()
    assert "boom" not in dialog.result_label.text(), "an unknown error's text is not quoted"
    assert TYPED_KEY not in visible_text(dialog)
    assert dialog.test_button.isEnabled()
    dialog.key_edit.setText(TYPED_KEY + "x")
    assert not dialog.result_label.isVisible(), "an old outcome must not outlive an edit"


# ------------------------------------------------------------------ against local servers


class FakeServer(ThreadingHTTPServer):
    """Answers like the Claude API or a gateway; records no header values."""

    daemon_threads = False

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.mode = "ok"
        self.expected_key = TYPED_KEY
        self.paths: list[str] = []
        self.key_matched: list[bool] = []
        self.received = threading.Event()
        self.release = threading.Event()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def handle_error(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        pass  # a cancelled client drops its connection


class _Handler(BaseHTTPRequestHandler):
    server: FakeServer

    def log_message(self, *args: object) -> None:
        pass

    def _serve(self) -> None:
        server = self.server
        self.rfile.read(int(self.headers.get("content-length") or 0))
        server.paths.append(self.path)
        server.key_matched.append(
            self.headers.get("authorization") == f"Bearer {server.expected_key}"
        )
        server.received.set()
        if server.mode == "stall":
            server.release.wait(30)
            return
        status = 200
        if server.mode == "unauthorized":
            status = 401
            body = {
                "type": "error",
                "error": {
                    "type": "authentication_error",
                    # A server echoing the key must not get it onto the screen.
                    "message": f"invalid x-api-key {server.expected_key}",
                },
            }
        elif self.command == "GET":
            body = {
                "type": "model",
                "id": SONNET,
                "display_name": "Claude",
                "created_at": "2026-01-01T00:00:00Z",
            }
        else:
            body = {"choices": [{"message": {"content": "p"}, "finish_reason": "length"}]}
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _serve


@pytest.fixture
def server() -> Iterator[FakeServer]:
    fake = FakeServer()
    thread = threading.Thread(target=fake.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    yield fake
    fake.release.set()
    fake.shutdown()
    fake.server_close()
    thread.join(5)


def claude_factory(server: FakeServer) -> Callable[[LlmConfig], ClaudeClient]:
    return lambda config: ClaudeClient(config, base_url=server.url)


def test_invalid_or_expired_key_against_a_local_server(
    sdk_loaded, open_dialog, server, caplog, capfd
):
    caplog.set_level(logging.DEBUG)
    server.mode = "unauthorized"
    dialog = open_dialog(claude_factory(server))
    dialog.key_edit.setText(TYPED_KEY)
    dialog.test_button.click()
    wait_until(lambda: "連線失敗" in dialog.result_label.text(), 30)
    text = dialog.result_label.text()
    assert "API 金鑰無效或已過期" in text and "HTTP 401" in text
    assert text.count("無效或已過期") == 1 and text.count("請") == 1, "advice is given once"
    assert "「AI 助手設定」" in text and "「AI 設定」" not in text
    assert server.key_matched == [True], "one request, carrying the unsaved key"
    assert TYPED_KEY not in visible_text(dialog)
    output = capfd.readouterr()
    for captured in (caplog.text, output.out, output.err):
        assert TYPED_KEY not in captured
    assert snapshot() == {}


def test_replaced_key_takes_effect_without_restart(sdk_loaded, open_dialog, server):
    keystore.save_api_key(SAVED_KEY)
    long_lived = ClaudeClient(LlmConfig(), base_url=server.url)
    server.expected_key = SAVED_KEY
    long_lived.ping()
    dialog = open_dialog()
    dialog.key_edit.setText(TYPED_KEY)
    dialog.save_button.click()
    server.expected_key = TYPED_KEY
    long_lived.ping()
    assert server.key_matched == [True, True]
    reopened = open_dialog(claude_factory(server))
    reopened.test_button.click()
    wait_until(lambda: "連線成功" in reopened.result_label.text(), 30)
    assert server.key_matched == [True, True, True]


def test_closing_during_a_stalled_claude_request(sdk_loaded, open_dialog, server):
    server.mode = "stall"
    dialog = open_dialog(claude_factory(server))
    dialog.key_edit.setText(TYPED_KEY)
    dialog.test_button.click()
    wait_until(server.received.is_set, 30)
    started = time.monotonic()
    dialog.close()
    assert time.monotonic() - started < 1.0
    wait_until(lambda: not check_threads(), 5)
    pump(20)


@pytest.mark.parametrize("mode", ["ok", "stall"])
def test_gateway_request_against_a_local_server(open_dialog, server, mode):
    server.mode = mode
    dialog = open_dialog(create_client)  # the factory the application uses
    select_provider(dialog, "openai")
    dialog.base_url_edit.setText(f"{server.url}/v1")
    dialog.key_env_edit.setText(UNSET_ENV)
    dialog.test_button.click()
    if mode == "ok":
        wait_until(lambda: "連線成功" in dialog.result_label.text())
        assert server.paths == ["/v1/chat/completions"]
    else:
        wait_until(server.received.is_set)
        dialog.cancel_test_button.click()
        started = time.monotonic()
        wait_until(lambda: "已取消" in dialog.result_label.text())
        assert time.monotonic() - started < 3.0
    wait_until(lambda: not check_threads())


# ------------------------------------------------------------------ main window


@pytest.mark.parametrize("save", [True, False])
def test_tools_menu_opens_the_dialog(qapp, save):
    window = MainWindow()
    window.show()
    pump()
    seen: list[str] = []

    def respond() -> None:
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, AiSettingsDialog):
            QTimer.singleShot(20, respond)
            return
        seen.append(dialog.windowTitle())
        (dialog.accept if save else dialog.reject)()

    try:
        tools_menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "工具")
        assert window.ai_settings_action in tools_menu.actions()
        edit_menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "編輯")
        assert window.ai_settings_action not in edit_menu.actions()
        assert window.ai_settings_action.text() == "AI 助手設定…"
        assert window.ai_settings_action.isEnabled()
        QTimer.singleShot(20, respond)
        window.ai_settings_action.trigger()  # returns once the dialog is closed
        assert seen == ["AI 助手設定"]
        assert config_file().exists() is save
        expected = "AI 助手設定已儲存" if save else "就緒"
        assert window.statusBar().currentMessage() == expected
        assert window.chat_panel.transcript() == []  # the dialog does not start a conversation
    finally:
        window.close()
        pump()


def test_main_window_deletes_the_dialog_after_use(qapp):
    window = MainWindow()
    window.show()
    pump()
    opened: list[AiSettingsDialog] = []

    def respond() -> None:
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, AiSettingsDialog):
            QTimer.singleShot(20, respond)
            return
        opened.append(dialog)
        dialog.reject()

    try:
        for _ in range(2):
            QTimer.singleShot(20, respond)
            window.ai_settings_action.trigger()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pump()
        assert len(opened) == 2
        assert window.findChildren(AiSettingsDialog) == []
        assert not any(shiboken6.isValid(dialog) for dialog in opened)
    finally:
        window.close()
        pump()


# ------------------------------------------------------------------ application start-up


@pytest.mark.parametrize("flag", ["--screenshot", "--selftest"])
def test_headless_modes_do_not_preload_the_sdk(monkeypatch, tmp_path, flag):
    def fail() -> None:
        raise AssertionError("no preload outside the GUI")

    monkeypatch.setattr("shincad.app._preload_llm_sdk", fail)
    monkeypatch.setattr(ClaudeClient, "preload_sdk", staticmethod(fail))
    monkeypatch.setattr("shincad.app._selftest_checks", lambda: [])
    argv = [flag] + ([str(tmp_path / "shot.png")] if flag == "--screenshot" else [])
    assert main(argv) == 0


def test_preload_calls_the_sdk_from_a_background_thread(monkeypatch):
    callers: list[threading.Thread] = []
    called = threading.Event()

    def preload() -> threading.Event:
        callers.append(threading.current_thread())
        called.set()
        return threading.Event()

    monkeypatch.setattr(ClaudeClient, "preload_sdk", staticmethod(preload))
    shincad.app._preload_llm_sdk()
    assert called.wait(10)
    assert callers[0] is not threading.main_thread()
    assert callers[0].daemon, "quitting must not wait for an import"


_APP_SCRIPT = textwrap.dedent(
    """
    import sys
    import threading
    import time

    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    MODE = sys.argv[3]


    class ImportSpy:
        def find_spec(self, name, path=None, target=None):
            if name == "shincad.llm":
                print("shincad.llm imported on", threading.current_thread().name, flush=True)
            return None


    sys.meta_path.insert(0, ImportSpy())

    from PySide6.QtCore import QCoreApplication, QTimer
    from PySide6.QtWidgets import QApplication
    from screen_placement import install

    app = QApplication([])
    install(app)

    import shincad.app as shincad_app

    if MODE == "recorded":
        from shincad.llm import ClaudeClient

        def slow_preload():
            print("preload_sdk on", threading.current_thread().name, flush=True)
            time.sleep(60)  # nothing on the GUI thread may wait for this
            return threading.Event()

        ClaudeClient.preload_sdk = staticmethod(slow_preload)

    real_preload = shincad_app._preload_llm_sdk


    def close_when_ready():
        importing = any(t.name == "shincad-llm-preload" for t in threading.enumerate())
        if MODE == "real":
            if importing:
                QTimer.singleShot(20, close_when_ready)
                return
            attempt = sys.modules["shincad.llm.claude_client"]._sdk_import
            print("sdk import started:", attempt is not None, flush=True)
            print("sdk import finished:", attempt.done.is_set(), flush=True)
        # Close while the import is most likely still running.
        app.closeAllWindows()


    def preload():
        shown = [type(w).__name__ for w in app.topLevelWidgets() if w.isVisible()]
        print("preload with", shown, flush=True)
        print("llm loaded before preload:", "shincad.llm" in sys.modules, flush=True)
        print("paste:", ascii(QCoreApplication.translate("QLineEdit", "&Paste")), flush=True)
        started = time.monotonic()
        real_preload()
        print("preload call was quick:", time.monotonic() - started < 2.0, flush=True)
        QTimer.singleShot(300, close_when_ready)


    shincad_app._preload_llm_sdk = preload
    QTimer.singleShot(90000, lambda: app.exit(3))  # watchdog
    code = shincad_app.main([])
    print("exit", code, flush=True)
    sys.exit(code)
    """
)


@pytest.mark.parametrize("mode", ["recorded", "real"])
def test_gui_start_preloads_after_the_window_is_shown(tmp_path, mode):
    script = tmp_path / "start_app.py"
    script.write_text(_APP_SCRIPT, encoding="utf-8")
    here = Path(__file__).resolve().parent
    proc = subprocess.run(
        [sys.executable, str(script), str(here), str(here.parents[1] / "src"), mode],
        timeout=150,
        capture_output=True,
        text=True,
        errors="replace",
    )
    output = f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert proc.returncode == 0, output
    # An exception in a Qt slot or in a thread only shows up here.
    assert "Traceback" not in proc.stderr, output
    lines = proc.stdout.splitlines()
    assert [line for line in lines if line.startswith("preload with")] == [
        "preload with ['MainWindow']"
    ], output
    assert "preload call was quick: True" in lines, output
    assert f"paste: {ascii('貼上(&P)')}" in lines, output
    assert "exit 0" in lines, output
    if mode == "recorded":
        assert "preload_sdk on shincad-llm-preload" in lines, output
    else:
        assert "llm loaded before preload: False" in lines, output
        assert "shincad.llm imported on shincad-llm-preload" in lines, output
        assert "sdk import started: True" in lines, output
        assert "sdk import finished: False" in lines, "preload must not wait for the SDK"
