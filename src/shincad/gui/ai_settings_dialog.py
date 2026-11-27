"""The 「AI 助手設定」 dialog: provider, model and the user's Anthropic API key."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import threading
from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.connection_check import (
    CheckStatus,
    ClientFactory,
    ConnectionCheck,
    scrub,
)
from shincad.gui.qt_translation import install_qt_translations
from shincad.llm import (
    DEFAULT_CLAUDE_MODEL,
    EFFORT_LEVELS,
    PROVIDER_ANTHROPIC,
    PROVIDER_OPENAI,
    ClaudeClient,
    InvalidKeyError,
    KeyStoreError,
    LlmConfig,
    create_client,
    default_config_path,
    keystore,
    load_config,
    save_config,
)
from shincad.llm import config as llm_config
from shincad.llm.config import ANTHROPIC_KEY_PREFIX

CLAUDE_MODELS = (DEFAULT_CLAUDE_MODEL, "claude-opus-5-5", "claude-haiku-5-5")
_EFFORT_LABELS = {"low": "低", "medium": "中", "high": "高", "xhigh": "超高", "max": "最高"}
# Environment variables that load_config() lets override the gateway settings.
_BASE_URL_ENV = "SHINCAD_LLM_BASE_URL"
_MODEL_ENV = "SHINCAD_LLM_MODEL"
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_POLL_MS = 50
# Real keys are far longer; this only rules out truncated pastes.
_MIN_KEY_LENGTH = 30
_ERROR_STYLE = "color: #c62828;"
_SUCCESS_STYLE = "color: #2e7d32;"
_CLAUDE_SECTION = "Claude 設定"
_GATEWAY_SECTION = "本地閘道設定"
_TESTING_TEXT = "正在測試連線…"
_LOADING_SDK_TEXT = "正在載入 Claude SDK（第一次使用需要較長時間）…"
_CANCELLED_TEXT = "已取消連線測試。"
# Messages from lower layers still name the dialog the way it used to be called.
_OLD_DIALOG_NAME = "「AI 設定」"
_DIALOG_NAME = "「AI 助手設定」"


class _ActionButton(QPushButton):
    """A button that Enter activates, although it is not the dialog's default button."""

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


def _load_settings() -> tuple[LlmConfig, LlmConfig, bool, str]:
    """(settings in the file, settings in effect, environment applies, problem or "")."""
    problem = ""
    try:
        # Not load_config(): its environment overrides must never be written into the file.
        try:
            data = json.loads(default_config_path().read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            data = {}
        stored = LlmConfig.from_dict(data)
    except (OSError, ValueError, RecursionError) as error:
        stored = LlmConfig()
        problem = f"設定檔無法讀取，目前顯示預設值；按「儲存」會覆寫該檔案。\n{error}"
        return stored, stored, False, problem
    try:
        return stored, load_config(), True, problem
    except ValueError as error:
        return stored, stored, False, str(error)


def _key_problem(key: str) -> str:
    """Why ``key`` cannot be an Anthropic API key ("" if it can), without echoing it."""
    if not key.startswith(ANTHROPIC_KEY_PREFIX) or len(key) < _MIN_KEY_LENGTH:
        return (
            f"這看起來不是 Anthropic API 金鑰：金鑰需以 {ANTHROPIC_KEY_PREFIX} 開頭，"
            f"且至少 {_MIN_KEY_LENGTH} 個字元。請重新複製貼上（不要含引號或「名稱=」）。"
        )
    try:
        keystore.validate_api_key(key)
    except InvalidKeyError as error:
        return error.message
    return ""


_SECTIONS = (PROVIDER_ANTHROPIC, PROVIDER_OPENAI)
_SECTION_NAMES = {PROVIDER_ANTHROPIC: _CLAUDE_SECTION, PROVIDER_OPENAI: _GATEWAY_SECTION}


def _env_key_name() -> str:
    """Name of the environment variable that currently supplies a Claude key, or ""."""
    name = llm_config.CLAUDE_API_KEY_ENV
    return name if (os.environ.get(name) or "").strip() else ""


def _holds_plain_claude_key(config: LlmConfig) -> bool:
    """Whether the config carries a Claude key, which save_config() never writes."""
    return bool(config.api_key) and "api_key" not in config.to_dict(include_key=True)


class AiSettingsDialog(QDialog):
    """Edit the LLM settings; nothing but an explicit key deletion happens before 儲存."""

    def __init__(
        self, parent: QWidget | None = None, *, client_factory: ClientFactory = create_client
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI 助手設定")
        self.setMinimumWidth(580)
        install_qt_translations()
        self._client_factory = client_factory
        self._check: ConnectionCheck | None = None
        self._sdk_loading: threading.Event | None = None
        self._key_saved = False
        self._stored, self._effective, env_applies, problem = _load_settings()
        self._locked_base_url = env_applies and bool(os.environ.get(_BASE_URL_ENV))
        self._locked_model = env_applies and bool(os.environ.get(_MODEL_ENV))

        self._build_ui()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_MS)
        self._poll_timer.timeout.connect(self._poll_check)
        self._fill_fields(problem)
        self._initial = {name: self._section_values(name) for name in _SECTIONS}
        self._refresh_key_status()
        self._connect_edits()
        self._provider_changed()
        if self.provider() == PROVIDER_ANTHROPIC:
            self.key_edit.setFocus()

    # ------------------------------------------------------------- layout
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        self.warning_label = self._message_label()
        layout.addWidget(self.warning_label)

        provider_form = QFormLayout()
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Claude（Anthropic API）", PROVIDER_ANTHROPIC)
        self.provider_combo.addItem("OpenAI 相容本地閘道", PROVIDER_OPENAI)
        provider_form.addRow("AI 提供者", self.provider_combo)
        layout.addLayout(provider_form)

        layout.addWidget(self._build_claude_group())
        layout.addWidget(self._build_gateway_group())

        test_row = QHBoxLayout()
        self.test_button = self._button("測試連線", self._start_check, activated_by_enter=True)
        self.cancel_test_button = self._button(
            "取消測試", self._cancel_check, activated_by_enter=True
        )
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(160)
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.cancel_test_button)
        test_row.addWidget(self.progress)
        test_row.addStretch(1)
        layout.addLayout(test_row)
        self.cancel_test_button.hide()
        self.progress.hide()

        self.result_label = self._message_label()
        layout.addWidget(self.result_label)
        layout.addStretch(1)
        self.error_label = self._message_label()
        layout.addWidget(self.error_label)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_button = self.button_box.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("儲存")
        self.save_button.setDefault(True)
        self.cancel_button = self.button_box.button(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setText("取消")
        self.cancel_button.setAutoDefault(False)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _build_claude_group(self) -> QGroupBox:
        self.claude_group = QGroupBox("Claude 設定")
        form = QFormLayout(self.claude_group)

        key_row = QHBoxLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.show_key_button = self._button("顯示")
        self.show_key_button.setCheckable(True)
        self.show_key_button.toggled.connect(self._set_key_visible)
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.show_key_button)
        form.addRow("API 金鑰", key_row)

        status_row = QHBoxLayout()
        self.key_status_label = self._message_label()
        self.key_status_label.show()
        self.delete_key_button = self._button("刪除已儲存的金鑰…", self._delete_key)
        status_row.addWidget(self.key_status_label, 1)
        status_row.addWidget(self.delete_key_button)
        form.addRow("已儲存的金鑰", status_row)
        # Key store messages carry a file path, so they get the full width.
        self.key_problem_label = self._message_label()
        form.addRow(self.key_problem_label)

        self.claude_model_combo = QComboBox()
        self.claude_model_combo.setEditable(True)
        self.claude_model_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        # Inline completion would turn a typed "claude-opus-5" into "claude-opus-5-5".
        self.claude_model_combo.setCompleter(None)
        self.claude_model_combo.addItems(list(CLAUDE_MODELS))
        form.addRow("模型", self.claude_model_combo)

        self.effort_combo = QComboBox()
        for level in EFFORT_LEVELS:
            label = _EFFORT_LABELS.get(level)
            self.effort_combo.addItem(f"{level}（{label}）" if label else level, level)
        form.addRow("思考強度 (effort)", self.effort_combo)

        note = QLabel("金鑰經 Windows 加密後儲存在這台電腦。貼上新金鑰並儲存即可更換，不需重新啟動。")
        note.setWordWrap(True)
        form.addRow(note)
        return self.claude_group

    def _build_gateway_group(self) -> QGroupBox:
        self.gateway_group = QGroupBox("本地閘道設定")
        form = QFormLayout(self.gateway_group)
        self.base_url_edit = QLineEdit()
        form.addRow("伺服器網址", self.base_url_edit)
        self.gateway_model_edit = QLineEdit()
        form.addRow("模型", self.gateway_model_edit)
        self.key_env_edit = QLineEdit()
        self.key_env_edit.setPlaceholderText("例如 LITELLM_API_KEY；不需要金鑰可留空")
        form.addRow("金鑰環境變數名稱", self.key_env_edit)
        self.verify_tls_check = QCheckBox("驗證 TLS 憑證")
        form.addRow("", self.verify_tls_check)
        self.override_label = QLabel()
        self.override_label.setWordWrap(True)
        form.addRow(self.override_label)
        self.override_label.hide()
        return self.gateway_group

    def _button(
        self,
        text: str,
        slot: Callable[[], None] | None = None,
        *,
        activated_by_enter: bool = False,
    ) -> QPushButton:
        button = _ActionButton(text) if activated_by_enter else QPushButton(text)
        # Enter in a text field must mean 儲存, not whichever button happens to be near.
        button.setAutoDefault(False)
        if slot is not None:
            button.clicked.connect(lambda _checked=False: slot())
        return button

    def _message_label(self) -> QLabel:
        label = QLabel()
        label.setWordWrap(True)
        # Server messages are shown verbatim and must not be interpreted as rich text.
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.hide()
        return label

    # ------------------------------------------------------------- state
    def _fill_fields(self, problem: str) -> None:
        stored, effective = self._stored, self._effective
        self.provider_combo.setCurrentIndex(self.provider_combo.findData(effective.provider))
        self.claude_model_combo.setCurrentText(effective.claude_model)
        self.effort_combo.setCurrentIndex(self.effort_combo.findData(effective.effort))
        self.base_url_edit.setText(effective.base_url)
        self.gateway_model_edit.setText(effective.model)
        self.key_env_edit.setText(effective.api_key_env)
        self.verify_tls_check.setChecked(effective.verify_tls)

        locked = []
        for edit, is_locked, name in (
            (self.base_url_edit, self._locked_base_url, _BASE_URL_ENV),
            (self.gateway_model_edit, self._locked_model, _MODEL_ENV),
        ):
            if is_locked:
                edit.setReadOnly(True)
                edit.setEnabled(False)
                locked.append(name)
        if locked:
            self.override_label.setText(
                f"灰色欄位目前由環境變數 {'、'.join(locked)} 指定，無法在此修改。"
            )
            self.override_label.show()

        warnings = [problem] if problem else []
        if _holds_plain_claude_key(stored):
            warnings.append(
                "設定檔內有未加密的 API 金鑰，按「儲存」時會從設定檔移除。"
                "請把金鑰貼到「API 金鑰」欄位，讓它加密儲存。"
            )
        self._set_message(self.warning_label, scrub("\n".join(warnings)), _ERROR_STYLE)

    def _connect_edits(self) -> None:
        for signal in (
            self.key_edit.textChanged,
            self.claude_model_combo.currentTextChanged,
            self.effort_combo.currentIndexChanged,
            self.base_url_edit.textChanged,
            self.gateway_model_edit.textChanged,
            self.key_env_edit.textChanged,
            self.verify_tls_check.toggled,
        ):
            signal.connect(lambda *_: self._clear_messages())
        self.provider_combo.currentIndexChanged.connect(lambda *_: self._provider_changed())

    def provider(self) -> str:
        return self.provider_combo.currentData()

    def _provider_changed(self) -> None:
        anthropic = self.provider() == PROVIDER_ANTHROPIC
        # Hide first so that the dialog never has to make room for both groups.
        (self.gateway_group if anthropic else self.claude_group).hide()
        (self.claude_group if anthropic else self.gateway_group).show()
        self._clear_messages()

    def _typed_key(self) -> str:
        return self.key_edit.text().strip()

    def _set_key_visible(self, visible: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.key_edit.setEchoMode(mode)
        self.show_key_button.setText("隱藏" if visible else "顯示")

    def _set_message(self, label: QLabel, text: str, style: str = "") -> None:
        text = text.replace(_OLD_DIALOG_NAME, _DIALOG_NAME)
        label.setStyleSheet(style)
        label.setText(text)
        label.setVisible(bool(text))
        if text and self.isVisible():
            self._grow_to_fit()

    def _grow_to_fit(self) -> None:
        # Word-wrapped text does not enlarge a window by itself.
        needed = self.layout().totalHeightForWidth(self.width())
        if needed > self.height():
            self.resize(self.width(), needed)

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().showEvent(event)
        self._grow_to_fit()

    def _show_error(self, text: str) -> None:
        self._set_message(self.error_label, text, _ERROR_STYLE)

    def _clear_messages(self) -> None:
        # An outcome shown next to changed values would be misleading.
        self._set_message(self.result_label, "")
        self._show_error("")

    # ------------------------------------------------------------- saved key
    def _refresh_key_status(self) -> None:
        self._key_saved = False
        problem = ""
        try:
            info = keystore.api_key_info()
        except KeyStoreError as error:
            text, problem = "無法讀取", error.message
            # An unreadable key file can still be removed.
            deletable = keystore.is_supported()
        else:
            self._key_saved = deletable = info.saved
            if info.saved and info.saved_at is not None:
                ending = f"，結尾 ····{info.last4}" if info.last4 else ""
                date = info.saved_at.astimezone().strftime("%Y-%m-%d")
                text = f"已儲存{ending}，更新於 {date}"
            else:
                text = "尚未設定"
        self.key_status_label.setText(text)
        self._set_message(self.key_problem_label, problem, _ERROR_STYLE)
        self.delete_key_button.setEnabled(deletable)
        self.key_edit.setPlaceholderText(
            "貼上新的金鑰可取代舊的；留空則沿用已儲存的金鑰"
            if self._key_saved
            else "貼上 API 金鑰（sk-ant-…）"
        )

    def _confirm_delete(self) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("刪除 API 金鑰")
        box.setText("確定要刪除已儲存的 API 金鑰嗎？")
        box.setInformativeText("刪除後立即生效，之後按「取消」也無法復原。")
        delete = box.addButton("刪除", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("保留", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        confirmed = box.clickedButton() == delete
        box.deleteLater()
        return confirmed

    def _delete_key(self) -> None:
        if not self._confirm_delete():
            return
        self._clear_messages()
        try:
            keystore.delete_api_key()
        except KeyStoreError as error:
            self._show_error(error.message)
        else:
            notes = []
            if _holds_plain_claude_key(_load_settings()[0]):
                notes.append(
                    f"設定檔內仍有未加密的 API 金鑰，會繼續使用（{default_config_path()}）。"
                )
            env_name = _env_key_name()
            if env_name:
                notes.append(f"環境變數 {env_name} 提供的金鑰仍可使用。")
            self._set_message(self.result_label, "\n".join(["已刪除儲存的金鑰。", *notes]))
        self._refresh_key_status()

    # ------------------------------------------------------------- values
    def _section_values(self, section: str) -> dict[str, object]:
        """What the fields of one provider's section currently hold."""
        if section == PROVIDER_ANTHROPIC:
            return {
                "claude_model": self.claude_model_combo.currentText(),
                "effort": self.effort_combo.currentData(),
            }
        return {
            "base_url": self.base_url_edit.text(),
            "model": self.gateway_model_edit.text(),
            "api_key_env": self.key_env_edit.text(),
            "verify_tls": self.verify_tls_check.isChecked(),
        }

    def _sections_in_use(self, *, hidden: bool) -> list[str]:
        """The shown section, plus the other one when asked for and edited."""
        shown = self.provider()
        sections = [shown]
        other = PROVIDER_OPENAI if shown == PROVIDER_ANTHROPIC else PROVIDER_ANTHROPIC
        # An untouched section may hold values that could not be typed anew; keep them as is.
        if hidden and self._section_values(other) != self._initial[other]:
            sections.append(other)
        return sections

    def _section_problem(self, section: str, *, leaks_only: bool) -> tuple[QWidget, str] | None:
        """The first unacceptable field of a section and why, without echoing what was typed."""
        if section == PROVIDER_ANTHROPIC:
            fields = [(self.claude_model_combo, "模型", self.claude_model_combo.currentText())]
        else:
            fields = [
                (self.base_url_edit, "伺服器網址", self.base_url_edit.text()),
                (self.gateway_model_edit, "模型", self.gateway_model_edit.text()),
                (self.key_env_edit, "金鑰環境變數名稱", self.key_env_edit.text()),
            ]
        found: tuple[QWidget, str] | None = None
        for widget, label, value in fields:
            # These fields end up in the plain-text config file.
            if ANTHROPIC_KEY_PREFIX in value.lower():
                found = widget, f"「{label}」欄位看起來含有 API 金鑰，金鑰只能填在「API 金鑰」欄位。"
                break
        if found is None and not leaks_only:
            found = self._missing_value_problem(section)
        if found is None or section == self.provider():
            return found
        widget, message = found
        return widget, f"「{_SECTION_NAMES[section]}」（目前未顯示，請切換 AI 提供者後修正）：{message}"

    def _missing_value_problem(self, section: str) -> tuple[QWidget, str] | None:
        if section == PROVIDER_ANTHROPIC:
            model = self.claude_model_combo.currentText().strip()
            if not model or any(char.isspace() for char in model):
                return self.claude_model_combo, "請選擇或輸入 Claude 模型名稱（不可含有空白）。"
            return None
        if not self.base_url_edit.text().strip():
            return self.base_url_edit, "請輸入伺服器網址。"
        if not self.gateway_model_edit.text().strip():
            return self.gateway_model_edit, "請輸入模型名稱。"
        env_name = self.key_env_edit.text().strip()
        if env_name and not _ENV_NAME_RE.fullmatch(env_name):
            return self.key_env_edit, (
                "金鑰環境變數名稱只能使用英文字母、數字與底線，且不可用數字開頭。"
                "這裡要填變數名稱，不是金鑰本身。"
            )
        return None

    def _input_problem(self, *, check_key: bool, hidden: bool) -> tuple[QWidget, str] | None:
        """The first unacceptable field and why, without echoing what was typed."""
        sections = self._sections_in_use(hidden=hidden)
        for section in sections:
            problem = self._section_problem(section, leaks_only=True)
            if problem is not None:
                return problem
        if check_key and self._typed_key():
            message = _key_problem(self._typed_key())
            if message:
                where = "" if self.provider() == PROVIDER_ANTHROPIC else "Claude 設定的金鑰欄位："
                return self.key_edit, where + message
        for section in sections:
            problem = self._section_problem(section, leaks_only=False)
            if problem is not None:
                return problem
        return None

    def _with_fields(self, base: LlmConfig, sections: list[str]) -> LlmConfig:
        """``base`` with the fields of ``sections`` applied; raises ValueError."""
        changes: dict[str, object] = {"provider": self.provider()}
        if PROVIDER_ANTHROPIC in sections:
            changes["claude_model"] = self.claude_model_combo.currentText().strip()
            changes["effort"] = self.effort_combo.currentData()
        if PROVIDER_OPENAI in sections:
            if not self._locked_base_url:
                changes["base_url"] = self.base_url_edit.text().strip()
            if not self._locked_model:
                changes["model"] = self.gateway_model_edit.text().strip()
            changes["api_key_env"] = self.key_env_edit.text().strip()
            changes["verify_tls"] = self.verify_tls_check.isChecked()
        return dataclasses.replace(base, **changes)

    def _validated(self, base: LlmConfig, *, check_key: bool, hidden: bool) -> LlmConfig | None:
        """The settings to use, or None after showing what is wrong.

        ``hidden``: also take over edits made in the section that is not shown.
        """
        self._show_error("")
        problem = self._input_problem(check_key=check_key, hidden=hidden)
        if problem is not None:
            widget, message = problem
            self._show_error(message)
            widget.setFocus()
            return None
        sections = self._sections_in_use(hidden=hidden)
        try:
            return self._with_fields(base, sections)
        except ValueError as error:
            message = scrub(str(error), self._typed_key())
            if len(sections) > 1:
                try:
                    self._with_fields(base, sections[:1])
                except ValueError:
                    pass
                else:  # the shown section is fine, so the other one is at fault
                    message = f"「{_SECTION_NAMES[sections[1]]}」（目前未顯示）：{message}"
            self._show_error(message)
            return None

    # ------------------------------------------------------------- connection test
    def _start_check(self) -> None:
        if self._check is not None:
            return
        anthropic = self.provider() == PROVIDER_ANTHROPIC
        # A test of a revealed key must not leave it on screen.
        self.show_key_button.setChecked(False)
        config = self._validated(self._effective, check_key=anthropic, hidden=False)
        if config is None:
            return
        # A test should report the first failure instead of retrying behind a busy bar.
        config.max_retries = 0
        self._sdk_loading = None
        if anthropic:
            if self._typed_key():
                config.api_key = self._typed_key()
            elif self._key_saved:
                config.api_key = None  # not an older key that the config file may still hold
            self._sdk_loading = ClaudeClient.preload_sdk()
        self._set_busy(True)
        self.cancel_test_button.setFocus()
        self._show_progress_text()
        self._check = ConnectionCheck(config, self._client_factory)
        # Covers a dialog destroyed without being closed first.
        cancel = self._check.cancel_event
        self.destroyed.connect(lambda *_: cancel.set())
        self._poll_timer.start()

    def _show_progress_text(self) -> None:
        loading = self._sdk_loading is not None and not self._sdk_loading.is_set()
        self._set_message(self.result_label, _LOADING_SDK_TEXT if loading else _TESTING_TEXT)

    def _cancel_check(self) -> None:
        """Abandon the running test at once; its thread ends on its own."""
        if self._stop_check():
            self._set_message(self.result_label, _CANCELLED_TEXT)

    def _poll_check(self) -> None:
        check = self._check
        if check is None:
            return
        if not check.done:
            if self._sdk_loading is not None:
                self._show_progress_text()
                if self._sdk_loading.is_set():
                    self._sdk_loading = None
            return
        self._check = None
        self._poll_timer.stop()
        self._leave_busy()
        result = check.result
        style = {CheckStatus.OK: _SUCCESS_STYLE, CheckStatus.FAILED: _ERROR_STYLE}
        self._set_message(self.result_label, result.message, style.get(result.status, ""))

    def _stop_check(self) -> bool:
        """Cancel a running test without waiting for it; False if none was running.

        The worker thread touches no Qt object, so it may outlive the request
        for a moment (a hung one only ends with its own timeout) and its result
        is dropped.
        """
        check, self._check = self._check, None
        self._poll_timer.stop()
        if check is None:
            return False
        check.cancel()
        self._leave_busy()
        return True

    def _leave_busy(self) -> None:
        self._sdk_loading = None
        focus_was_here = self.focusWidget() in (None, self.cancel_test_button)
        self._set_busy(False)
        # Where the keyboard was left stays put; otherwise it goes back to what was pressed.
        if focus_was_here:
            self.test_button.setFocus()

    def _set_busy(self, busy: bool) -> None:
        for widget in (self.provider_combo, self.claude_group, self.gateway_group, self.test_button):
            widget.setEnabled(not busy)
        self.cancel_test_button.setEnabled(busy)
        self.cancel_test_button.setVisible(busy)
        self.progress.setVisible(busy)

    # ------------------------------------------------------------- closing
    def accept(self) -> None:
        """Validate and save; the dialog stays open, with its input, if anything fails."""
        self._stop_check()
        self._set_message(self.result_label, "")
        config = self._validated(self._stored, check_key=True, hidden=True)
        if config is None:
            return
        typed = self._typed_key()
        if typed:
            # The key goes first: if it cannot be stored, nothing at all has changed.
            try:
                keystore.save_api_key(typed)
            except KeyStoreError as error:
                self._show_error(scrub(error.message, typed))
                return
        try:
            save_config(config, include_key="api_key" in config.to_dict(include_key=True))
        except (OSError, ValueError) as error:
            reason = getattr(error, "strerror", None) or str(error)
            prefix = "新的 API 金鑰已經儲存，但" if typed else ""
            self._refresh_key_status()
            self._show_error(
                scrub(
                    f"{prefix}設定檔寫入失敗（{default_config_path()}）：{reason}"
                    + self._remaining_key_note(),
                    typed,
                )
            )
            return
        super().accept()

    def _remaining_key_note(self) -> str:
        """Which key stays in effect although the settings file could not be written."""
        if _holds_plain_claude_key(_load_settings()[0]):
            return (
                f"\n目前仍使用設定檔內未加密的 API 金鑰（{default_config_path()}），"
                "請手動移除它或稍後再儲存一次。"
            )
        env_name = _env_key_name()
        if env_name and not self._key_saved:
            return f"\n目前仍使用環境變數 {env_name} 提供的金鑰。"
        return ""

    def done(self, result: int) -> None:
        # Every way of closing the dialog ends here.
        self._stop_check()
        self.show_key_button.setChecked(False)
        self.key_edit.setText("")  # unlike clear(), this also drops the undo history
        super().done(result)
