"""The modeling assistant: one conversation in which the model builds parts via tools.

Threading contract
------------------
``ModelingAssistant.run`` blocks until the request is over; call it from a
worker thread. The document belongs to another thread (the GUI thread), so the
assistant reads and writes it only through ``executor``.

* ``executor(fn)`` (default: call directly) must run ``fn`` once, to
  completion, on the thread that owns the document, block until it has finished,
  and return its value (or raise what it raised). When it cannot (the window is
  closing, the event loop has stopped) it must raise instead of blocking, and
  must not run ``fn`` afterwards.
* The GUI thread must never block joining or waiting for the worker: the worker
  may be waiting for the GUI thread inside ``executor``, which deadlocks. To
  shut down, call ``cancel()``, make the executor raise from then on, and let
  the worker end by itself (or keep the event loop running while waiting).
* While ``busy``, the GUI must disable editing, undo, redo, new and open. The
  request's undo group is open while waiting for the model: a user edit would
  become part of the assistant's undo step, undo and redo raise, and after
  new/open the assistant would carry on in a different document. Nobody else
  may end or abort that group.
* ``on_event`` is called on the worker thread; hand events to the GUI without
  blocking (a queued signal). An ``Exception`` it raises is logged and ignored.
* ``RequestFinished`` is the last event of a request. The assistant is already
  idle when it is delivered, so the next request may be started from that
  callback (it then runs nested in the first ``run``). Calling ``run`` from any
  earlier event raises RuntimeError, which the listener sees (and which is
  logged if the listener lets it out). Re-enable editing on ``RequestFinished``
  and whenever ``run`` raises.
* ``cancel()``, ``busy`` and ``usage`` may be used from any thread. ``cancel``
  affects only a request that has already started, and cannot interrupt an
  ``executor`` job.
* A ``BaseException`` that is not an ``Exception`` (KeyboardInterrupt,
  SystemExit, asyncio.CancelledError ...) from the listener, the executor or the
  client propagates out of ``run``, after the history has been repaired, the
  group closed and ``RequestFinished`` delivered.

Conversation rules
------------------
Claude's preserved thinking and the prompt cache need an unchanged prefix: the
system prompt and tool list are fixed when the assistant is created and the
history only grows. The two exceptions rewind it: a refused request is removed
(it would otherwise be sent again), and ``reset`` starts over. Each user turn
carries a snapshot of the model state taken when the request started.

One request is one undo group, so a single undo reverts everything it did. When
a request ends early (cancel, client error, refusal, step limit, truncated
replies) the changes already applied are KEPT and the group is still closed, so
they remain one undoable step. If closing fails, the request reports
``changed=True`` and the group is closed when the next request starts. The
history is left valid: every tool call gets a result, a reply that did not
arrive completely or holds only thinking is not recorded, and the next user turn
starts with a note saying how the previous request ended.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .assistant_tools import (
    ToolOutcome,
    ToolSet,
    bounded_state_text,
    build_toolset,
    ensure_built,
    run_tool,
    summarize_document,
)
from .claude_redact import scrub_text
from .errors import LlmCancelled, LlmError, LlmRefusalError, LlmResponseError
from .types import (
    ChatResult,
    ReasoningDelta,
    StreamDone,
    TextDelta,
    ToolCall,
    Usage,
    system_message,
    tool_result_message,
    user_message,
)

if TYPE_CHECKING:
    from shincad.core.session import Session

    from .factory import ChatClient

__all__ = [
    "AssistantError",
    "AssistantEvent",
    "AssistantReasoning",
    "AssistantText",
    "DEFAULT_MAX_STEPS",
    "Executor",
    "ModelingAssistant",
    "OUTCOMES",
    "RequestFinished",
    "ASSEMBLY_SYSTEM_PROMPT",
    "DRAWING_SYSTEM_PROMPT",
    "SYSTEM_PROMPT",
    "TokenUsage",
    "ToolFinished",
    "ToolStarted",
]

_logger = logging.getLogger("shincad.llm")

Executor = Callable[[Callable[[], Any]], Any]

DEFAULT_MAX_STEPS = 24
# A model that is cut off again right after being told so will keep doing it, at full price.
_MAX_TRUNCATED_REPLIES = 2
_LABEL_CHARS = 24
_MAX_CONTEXT_CHARS = 3000
_STUB_KEEP_CHARS = 300
_STATE_BLOCK = re.compile(r"<model_state>.*?</model_state>", re.S)
_SELECTION_BLOCK = re.compile(r"\n*<selection>.*?</selection>", re.S)
_THINKING_BLOCKS = ("thinking", "redacted_thinking")

OUTCOMES = ("done", "cancelled", "step_limit", "length", "refused", "error")

SYSTEM_PROMPT = """你是 ShinCAD（類 SolidWorks 的 3D CAD 軟體）內建的建模助理。使用者用自然語言描述想要的零件，你呼叫工具在目前的文件中建出來。

規則：
- 一律用繁體中文回答，簡短說明做了什麼與最終尺寸；不要貼出工具的原始 JSON。
- 單位一律是 mm，Z 軸朝上。標準平面：top＝XY（上視，法向 +Z）、front＝XZ（前視，法向 −Y）、right＝YZ（右視，法向 +X）。
- 使用者說「長×寬×高」時依序對應 X×Y×Z；沒有指定位置時，從原點往正方向放（最小角落在原點）。
- 每則使用者訊息後面附有 <model_state>，是該請求開始時的模型狀態（特徵樹、重建狀態、體積、包圍盒）。之後的變化以工具結果或 model_state 工具為準。
- 文件裡沒有零件時先用 part_create 建立；之後使用工具回傳的 id（零件 id、特徵 id），不要自己猜。
- 新增特徵用 feature_add__<型別> 工具（例如 feature_add__box、feature_add__sketch、feature_add__extrude），參數放在 params 裡。草圖只存 2D 資料，必須再用 extrude 拉伸或切除才會變成實體。
- 一個工具呼叫若讓特徵重建失敗，系統會自動復原那一步並回報錯誤；請依錯誤訊息修正參數後重試，不要重複同樣的呼叫。
- 完成後務必驗證：對照工具結果中的 part_geometry（或呼叫 model_state）的體積、包圍盒與實體數，確認符合使用者要求；不符就修正後再驗證。
- 使用者訊息可能附有 <selection>：使用者當下在畫面上選取的面、邊、頂點或特徵。其中的 reference 可原樣放進特徵參數的參考欄位（例如圓角的邊）；使用者說「這個面」「選的邊」就是指它。
- 只能使用提供的工具。沒有對應工具的功能不要假裝做到，直接說明做不到並提出可行的替代方式。
- 需求有歧義時選擇合理的預設值並在回答中說明，不要為了小細節反問。

工具分「常用」與「進階類別」：目前只提供常用工具（基本實體特徵），進階類別要先呼叫 more_tools(category=…) 啟用，下一步才能用（已啟用的在這段對話中持續有效）。類別：shape_features 掃出／疊層拉伸／拔模／肋／參考軸、sheet_metal 鈑金、surface 曲面、direct_edit 直接編輯與多實體、advanced_features 螺紋／圓頂／包覆／縮放／彎曲／曲線排列、weldment 熔接件、mold 模具、configurations 組態與設計表、part_misc 外觀／文件屬性與單位／連接點、simulation 靜應力模擬。
常見流程：
- 實體：sketch → extrude（凸出或切除）→ fillet／chamfer／hole／shell／linear_pattern 等；簡單塊體可直接用 box、cylinder。
- 鈑金：feature_add__sheet_metal（板厚、彎折半徑、K 係數）→ base_flange → edge_flange；flat_pattern_info 查展平尺寸。
- 熔接件：sketch3d（骨架線）→ structural_member（型材）；cutlist_get 取得切割清單。
- 曲面：extruded_surface 等 → knit_surface → thicken。模具：shrink → parting_line → shut_off → parting_surface → tooling_split。
- 組態：config_add → config_set_value（零件參數、特徵參數、壓縮、材質）→ config_activate，或一次用 design_table_set。
- 靜應力模擬：part_material_set → sim_study_set（網格）→ sim_fixture_add（固定面）→ sim_load_add（力或壓力）→ sim_run → sim_results。"""

ASSEMBLY_SYSTEM_PROMPT = """你是 ShinCAD（類 SolidWorks 的 3D CAD 軟體）內建的組合件助理。使用者用自然語言描述想要的組合件，你呼叫工具在目前的組合件文件中完成。

規則：
- 一律用繁體中文回答，簡短說明做了什麼；不要貼出工具的原始 JSON。單位 mm，Z 軸朝上。
- 每則使用者訊息後面附有 <model_state>，是該請求開始時的組合件狀態（零組件、結合、佈線、電線）。之後的變化以工具結果或 assembly_info／routing_info 為準。
- 零組件用 component_insert（零件檔是 .shcad 的完整路徑）插入；第一個自動固定在原點。移動、固定、抑制、刪除用 component_* 工具。
- 零組件之間用 mate_add 加結合（重合、平行、垂直、相切、同軸心、距離、角度、鎖定；進階：寬度、對稱、路徑；機械：齒輪、齒條與小齒輪、螺旋；距離／角度可給 min／max 成為範圍結合）。面與邊以零件的編號指定，先用 component_geometry 查詢。
- component_insert 也可插入 .shasm 子組合件（當成一個剛性零組件；它裡面的面也能拿來結合）。bom_info 查詢材料明細表（頂層／縮排／僅零件）。
- 電氣佈線（拉電線）：接頭零件有「連接點」（CPoint，帶腳位名稱）、線夾有「佈線點」（RPoint）。component_routing_points 列出零組件的連接點與佈線點。
  route_create 建立佈線（從接頭的 cpoint 出發，經過線夾的 rpoint 與自由的 via 點，到另一個 cpoint）；wire_assign 或 wire_fromto_import（CSV 文字）指派電線，電線會自動走佈線網路中最短的路徑並回報長度；
  電線規格用 wire_library_list 查詢。route_add_via／route_move_via 調整路徑。失敗時（彎折半徑不足、腳位不存在、線夾穿不過）依錯誤訊息修正後重試。routing_info 查詢狀態。
- 零件本身（草圖、特徵、為零件加連接點）在零件視窗處理，這裡幾乎沒有那些工具（由上而下設計用 component_new_part 建新零件）。需要時請使用者先在零件視窗完成。
- 只能使用提供的工具。沒有對應工具的功能不要假裝做到，直接說明做不到並提出替代方式。
- 需求有歧義時選擇合理的預設值並在回答中說明，不要為了小細節反問。

工具分「常用」與「進階類別」：目前只提供常用工具，進階類別要先呼叫 more_tools(category=…) 啟用，下一步才能用。類別：asm_patterns 零組件排列與鏡射、asm_features 組合件切除／孔／曲線、asm_checks 間隙／孔對齊檢查與結合診斷、asm_config 組態／顯示狀態／輕量化／外部參考、asm_routing 電氣佈線、asm_explode 爆炸視圖、asm_motion 馬達與動作關鍵影格，另有零件側的 part_basic、sheet_metal、weldment 等。
常見流程：
- 組裝：component_insert（用 position 指定位置，第一個自動固定）→ mate_add 或 smart_mate（面與邊用 component_geometry 查編號）→ interference_check／assembly_info 驗證。標準螺絲用 stdpart_insert 或 stdpart_smart_fasteners（依孔自動配螺栓與螺帽）。
- 組態：asm_config_add → asm_config_set（零組件壓縮、零件組態、結合值）→ asm_config_activate；外觀變化用 display_state_*。
- 動作：motor_add，或 motion_key_add 記錄關鍵影格並用 motion_settings_set 選插值。爆炸：explode_step_add。"""

DRAWING_SYSTEM_PROMPT = """你是 ShinCAD（類 SolidWorks 的 3D CAD 軟體）內建的工程圖助理。使用者用自然語言描述想要的工程圖，你呼叫工具在目前的工程圖文件中完成。

規則：
- 一律用繁體中文回答，簡短說明做了什麼；不要貼出工具的原始 JSON。單位 mm。
- 每則使用者訊息後面附有 <model_state>，是該請求開始時的工程圖狀態（模型檔、圖頁、視圖、尺寸、註解）。之後的變化以工具結果或 drawing_info 為準。
- 視圖座標是「該視圖的模型座標 mm」（x 向右、y 向上，原點在模型外框中心的投影點）；圖紙座標則以圖紙左下角為原點。工具的說明會註明用哪一種。
- 建立視圖：view_standard_add 一次放標準三視圖（含等角視）；view_add 放單一視角；view_projected_add、view_section_add（剖面，切割線可有多段做偏移剖面）、view_detail_add（細部放大圖）由既有視圖衍生。
- 標註：dimension_import_model 匯入草圖尺寸與孔／圓角／倒角標註（會跟著模型更新）；dimension_add 加手動尺寸（點選邊線時會記住模型的邊，模型改變時尺寸跟著走）；center_mark_add、note_add、balloon_auto_add、bom_add 等。
- 孔標註與尺寸可能互相重疊：dimension_declutter 會把它們自動排開。
- 零件本身（草圖、特徵）要在零件視窗修改，這裡沒有那些工具。
- 只能使用提供的工具。沒有對應工具的功能不要假裝做到，直接說明做不到並提出替代方式。
- 需求有歧義時選擇合理的預設值並在回答中說明，不要為了小細節反問。

工具分「常用」與「進階類別」：目前只提供常用工具，進階類別要先呼叫 more_tools(category=…) 啟用，下一步才能用。類別：drawing_views 輔助／對齊剖面／局部剖視／斷裂／裁剪視圖、drawing_symbols 粗糙度／幾何公差／基準／熔接符號／尺寸公差、drawing_tables 孔表／修訂表／一般表格／BOM 欄位／手動號球、drawing_format 圖頁格式／圖層／自訂屬性／2D 草圖。
常見流程：view_standard_add（三視圖）→ dimension_import_model（匯入尺寸）→ dimension_declutter → note_add／center_mark_add；組合件工程圖再加 bom_add 與 balloon_auto_add。換紙張或格式：sheet_edit；用 sheet_format_apply 套公司圖頁格式（drawing_format 類別）。"""

_NOTE_INTERRUPTED = (
    "（系統註記：上一個請求沒有正常完成——{reason}。{changes}"
    "不要自行繼續或重做上一個請求，除非使用者在本訊息中要求；也不要假設其中未回報結果的動作已完成。"
    "請以本訊息附的 model_state 為準。）"
)
_NOTE_REFUSED = (
    "（系統註記：上一個請求被模型拒絕回應，該請求與它的回覆已從對話中移除。{changes}"
    "不要自行重做那個請求。請以本訊息附的 model_state 為準。）"
)
_CHANGES_APPLIED = "它結束時已套用的變更沒有自動復原，但使用者之後可能已手動復原或修改模型。"
_NO_CHANGES = "它結束時沒有變更模型。"
_OUTCOME_REASONS = {
    "cancelled": "使用者中止了請求",
    "step_limit": "達到步數上限",
    "length": "回覆超過長度上限而被截斷",
    "refused": "模型拒絕回應",
    "error": "發生錯誤",
}


# ------------------------------------------------------------------ events


@dataclass(frozen=True)
class TokenUsage:
    """Accumulated token counts; ``prompt_tokens`` includes the cache reads/writes."""

    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def uncached_prompt_tokens(self) -> int:
        return max(0, self.prompt_tokens - self.cache_read_tokens - self.cache_write_tokens)

    def plus(self, usage: Usage | None, *, calls: int = 1) -> "TokenUsage":
        """A new total with ``usage`` (may be None: count the call only) added."""
        if not isinstance(usage, Usage):
            usage = Usage()
        return TokenUsage(
            self.model_calls + calls,
            self.prompt_tokens + usage.prompt_tokens,
            self.completion_tokens + usage.completion_tokens,
            self.cache_read_tokens + usage.cache_read_tokens,
            self.cache_write_tokens + usage.cache_write_tokens,
        )

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            self.model_calls + other.model_calls,
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class AssistantText:
    """A piece of the model's visible reply."""

    text: str


@dataclass(frozen=True)
class AssistantReasoning:
    """A piece of the model's (summarized) reasoning."""

    text: str


@dataclass(frozen=True)
class ToolStarted:
    """A tool call is about to run; ``arguments`` is None when they did not parse."""

    call_id: str
    name: str
    arguments: dict[str, Any] | None
    command: str | None


@dataclass(frozen=True)
class ToolFinished:
    """A tool call's result as sent to the model (also for calls that never ran)."""

    call_id: str
    name: str
    ok: bool
    result: dict[str, Any]


@dataclass(frozen=True)
class AssistantError:
    """The request stopped because of ``kind`` (an outcome name); message is zh-TW."""

    kind: str
    message: str


@dataclass(frozen=True)
class RequestFinished:
    """Always the last event of a request.

    ``outcome`` is one of ``OUTCOMES``; ``text`` is the model's visible reply
    in this request; ``summary`` the model state at the end (None when it could
    not be read); ``changed`` whether the document differs from the start (one
    undo reverts it all). ``changed`` is also True when the request could not be
    closed, because that is then unknown.
    """

    outcome: str
    text: str
    summary: dict[str, Any] | None
    usage: TokenUsage
    conversation_usage: TokenUsage
    steps: int
    changed: bool
    error: str | None = None


AssistantEvent = AssistantText | AssistantReasoning | ToolStarted | ToolFinished | AssistantError | RequestFinished

_Listener = Callable[[AssistantEvent], None] | None


def _safe(exc: BaseException) -> str:
    """An exception's text with API keys masked, for messages shown to the user or the model."""
    return scrub_text(str(exc))


def _direct(fn: Callable[[], Any]) -> Any:
    return fn()


class _Stop(Exception):
    """Internal: end the loop with an outcome; ``usage`` is that of a failed model call."""

    def __init__(self, outcome: str, message: str, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.message = message
        self.usage = usage


@dataclass
class _Progress:
    """What the running request has done so far."""

    usage: TokenUsage = field(default_factory=TokenUsage)
    steps: int = 0
    texts: list[str] = field(default_factory=list)


def _only_thinking(result: ChatResult) -> bool:
    """A reply of nothing but thinking: Claude rejects it when it is replayed."""
    blocks = result.content_blocks
    return bool(blocks) and not result.tool_calls and all(
        block.get("type") in _THINKING_BLOCKS for block in blocks
    )


def _failed_usage(result: ChatResult | None, exc: LlmError) -> Usage | None:
    if result is not None:
        return result.usage
    return getattr(exc, "usage", None)


# ---------------------------------------------------------------- assistant


class ModelingAssistant:
    """Owns one conversation with the model about one ``Session``'s document."""

    def __init__(
        self,
        session: "Session",
        client: "ChatClient",
        *,
        executor: Executor | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
        toolset: ToolSet | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        client_options: dict[str, Any] | None = None,
        context_provider: Callable[[], str | None] | None = None,
    ) -> None:
        """``max_steps`` limits model calls per request; ``client_options`` go to ``stream``.

        ``context_provider`` returns extra text for each user turn (the GUI's
        current selection); it runs through ``executor`` when a request starts.

        ``executor`` runs document work on the owning thread; its contract is in
        the module docstring.
        """
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1:
            raise ValueError(f"max_steps 必須是正整數，收到 {max_steps!r}")
        self._session = session
        self._client = client
        self._executor: Executor = executor or _direct
        self.max_steps = max_steps
        self._toolset = toolset if toolset is not None else build_toolset(session.registry)
        self._system_prompt = system_prompt
        self._client_options = dict(client_options or {})
        self._context_provider = context_provider
        self._history: list[dict[str, Any]] = [system_message(system_prompt)]
        self._usage = TokenUsage()
        self._notes: list[str] = []
        self._lock = threading.Lock()
        self._busy = False
        self._cancel: threading.Event | None = None
        # Ticket of the undo group this assistant opened and has not closed yet.
        # Only touched by jobs run through the executor.
        self._open_group: object | None = None

    # -- read-only views ---------------------------------------------------

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

    @property
    def tools(self) -> list[dict[str, Any]]:
        """The tool list the next request sends (copy); grows when ``more_tools`` enables a category."""
        return self._toolset.tools

    @property
    def toolset(self) -> ToolSet:
        return self._toolset

    @property
    def history(self) -> list[dict[str, Any]]:
        """The conversation so far (deep copy, including the system message)."""
        return json.loads(json.dumps(self._history, ensure_ascii=False))

    @property
    def usage(self) -> TokenUsage:
        """Token usage of the whole conversation."""
        return self._usage

    @property
    def busy(self) -> bool:
        return self._busy

    def cancel(self) -> None:
        """Ask the running request to stop (thread-safe; no-op when idle)."""
        event = self._cancel
        if event is not None:
            event.set()

    def reset(self) -> None:
        """Start a new conversation: history, pending notes and ``usage`` are cleared.

        The document and its undo history are not touched. Raises RuntimeError
        while a request is running.
        """
        with self._lock:
            if self._busy:
                raise RuntimeError("助理正在處理請求，無法重設對話")
            self._history = [system_message(self._system_prompt)]
            self._notes = []
            self._usage = TokenUsage()
            self._toolset.reset()

    def history_chars(self) -> int:
        """Size of the conversation in characters (about a third of it is tokens)."""
        return sum(len(json.dumps(m, ensure_ascii=False)) for m in self._history)

    def compact_history(self, keep_turns: int = 2) -> int:
        """Shrink the old part of the conversation; returns how many entries were shortened.

        Tool results of earlier turns become a one-line stub and their
        ``<model_state>`` / ``<selection>`` blocks are dropped; the model's own
        words, the user's requests and the last ``keep_turns`` turns stay as
        they are. The prompt cache prefix changes once, so call this only when
        the conversation has grown large. Raises RuntimeError while a request runs.
        """
        with self._lock:
            if self._busy:
                raise RuntimeError("助理正在處理請求，無法壓縮對話")
            starts = [i for i, m in enumerate(self._history) if m["role"] == "user"]
            if len(starts) <= keep_turns:
                return 0
            limit = starts[-keep_turns] if keep_turns > 0 else len(self._history)
            changed = 0
            for index, message in enumerate(self._history[:limit]):
                content = message.get("content")
                if not isinstance(content, str):
                    continue
                if message["role"] == "tool" and len(content) > _STUB_KEEP_CHARS:
                    ok = '"ok":false' not in content[:40] and not message.get("is_error")
                    message["content"] = json.dumps(
                        {"ok": ok, "omitted": True, "note": "舊的工具結果已省略以節省 token；需要時請用 model_state 查詢"},
                        ensure_ascii=False,
                    )
                    changed += 1
                elif message["role"] == "user":
                    shrunk = _STATE_BLOCK.sub("<model_state>（舊狀態已省略）</model_state>", content)
                    shrunk = _SELECTION_BLOCK.sub("", shrunk)
                    if shrunk != content:
                        message["content"] = shrunk
                        changed += 1
            return changed

    # -- one request ---------------------------------------------------------

    def run(self, text: str, on_event: _Listener = None) -> RequestFinished:
        """Handle one user request to the end; blocks (call from a worker thread).

        Does not raise for model, network or tool failures: they end the request
        with an ``AssistantError`` event and a matching ``RequestFinished``
        outcome. Raises ValueError for empty text and RuntimeError when a
        request is already running. A ``BaseException`` that is not an
        ``Exception`` is re-raised after the request has been closed.
        """
        if not isinstance(text, str) or not text.strip():
            raise ValueError("請求內容不可為空白")
        with self._lock:
            if self._busy:
                raise RuntimeError("助理正在處理上一個請求")
            self._busy = True
            cancel = threading.Event()
            self._cancel = cancel
        try:
            return self._run(text.strip(), on_event, cancel)
        finally:
            self._release(cancel)

    def _release(self, cancel: threading.Event) -> None:
        """Become idle, unless that already happened and a newer request is running."""
        with self._lock:
            if self._cancel is cancel:
                self._busy = False
                self._cancel = None

    def _emit(self, on_event: _Listener, event: AssistantEvent) -> None:
        if on_event is None:
            return
        try:
            on_event(event)
        except Exception:  # noqa: BLE001 - a broken listener must not corrupt the history
            _logger.exception("assistant event listener raised")

    def _run(self, text: str, on_event: _Listener, cancel: threading.Event) -> RequestFinished:
        label = "AI：" + (text if len(text) <= _LABEL_CHARS else text[:_LABEL_CHARS] + "…")
        ticket = object()
        start = len(self._history)
        carried: list[str] = []  # notes that went into this request's user turn
        before: dict[str, Any] | None = None
        progress = _Progress()
        outcome, error = "done", None
        interrupt: BaseException | None = None
        try:
            before, state, context = self._start(label, ticket)
            carried = list(self._notes)
            self._history.append(user_message(self._user_turn(text, state, context)))
            self._loop(progress, cancel, on_event)
        except _Stop as stop:
            outcome, error = stop.outcome, stop.message
        except Exception as exc:  # noqa: BLE001 - keep the conversation usable
            _logger.exception("assistant loop failed")
            outcome, error = "error", f"內部錯誤：{_safe(exc)}"
        except BaseException as exc:  # re-raised once everything is consistent
            interrupt = exc
            outcome, error = "error", f"請求被中斷（{type(exc).__name__}）"

        unanswered = self._answer_unanswered()
        started = before is not None
        summary, changed = None, False
        try:
            if started:
                summary, changed = self._executor(lambda: self._end(ticket, before))
            else:  # the start job may have opened the group before it failed
                self._executor(lambda: self._close_group(ticket))
        except BaseException as exc:  # noqa: BLE001 - the next request closes the group
            _logger.exception("assistant could not close the request")
            changed = started
            if outcome == "done":
                outcome, error = "error", f"無法結束請求：{_safe(exc)}"
            if interrupt is None and not isinstance(exc, Exception):
                interrupt = exc

        changes = _CHANGES_APPLIED if changed else _NO_CHANGES
        if outcome == "refused":
            del self._history[start:]
            self._notes = [*carried, _NOTE_REFUSED.format(changes=changes)]
        elif outcome != "done" and started:
            self._notes.append(_NOTE_INTERRUPTED.format(reason=_OUTCOME_REASONS[outcome], changes=changes))

        finished = RequestFinished(
            outcome, "\n".join(progress.texts), summary, progress.usage, self._usage, progress.steps, changed, error
        )
        closing: list[AssistantEvent] = list(unanswered)
        if outcome != "done":
            closing.append(AssistantError(outcome, error or _OUTCOME_REASONS[outcome]))
        for event in closing:
            interrupt = self._emit_closing(on_event, event, interrupt)
        self._release(cancel)  # first: the listener may start the next request
        interrupt = self._emit_closing(on_event, finished, interrupt)
        if interrupt is not None:
            raise interrupt
        return finished

    def _emit_closing(
        self, on_event: _Listener, event: AssistantEvent, interrupt: BaseException | None
    ) -> BaseException | None:
        """Emit without letting a BaseException skip the remaining events; returns the first one."""
        try:
            self._emit(on_event, event)
        except BaseException as exc:  # noqa: BLE001
            return interrupt if interrupt is not None else exc
        return interrupt

    def _start(self, label: str, ticket: object) -> tuple[dict[str, Any], dict[str, Any], str | None]:
        try:
            before, state, context = self._executor(lambda: self._begin(label, ticket))
        except Exception as exc:  # noqa: BLE001
            _logger.exception("assistant could not start a request")
            raise _Stop("error", f"無法讀取模型狀態：{_safe(exc)}") from None
        return before, state, context

    def _loop(self, progress: _Progress, cancel: threading.Event, on_event: _Listener) -> None:
        """Call the model and run its tools until it is done; raises _Stop otherwise."""
        step_limit = f"已達步數上限（{self.max_steps} 次模型呼叫）"
        truncated = 0  # consecutive replies cut off at the length limit
        while True:
            if cancel.is_set():
                raise _Stop("cancelled", "已取消")
            if progress.steps >= self.max_steps:
                raise _Stop("step_limit", step_limit)
            progress.steps += 1
            result = self._counted_call(progress, cancel, on_event)
            if not _only_thinking(result):
                self._history.append(result.to_message())
            if result.content:
                progress.texts.append(result.content)
            truncated = truncated + 1 if result.finish_reason == "length" else 0
            if result.tool_calls:
                stop = None
                if truncated >= _MAX_TRUNCATED_REPLIES:
                    stop = _Stop("length", f"回覆連續 {truncated} 次超過長度上限而被截斷")
                elif progress.steps >= self.max_steps:
                    stop = _Stop("step_limit", step_limit)
                skip = None if stop is None else f"{stop.message}，此工具呼叫未執行"
                self._answer_tools(result.tool_calls, cancel, on_event, skip)
                if cancel.is_set():
                    raise _Stop("cancelled", "已取消")
                if stop is not None:
                    raise stop
                continue
            if result.finish_reason == "pause_turn":
                continue
            if result.finish_reason == "length":
                raise _Stop("length", "回覆超過長度上限而被截斷")
            return

    # -- document side (runs through the executor) ---------------------------

    def _begin(self, label: str, ticket: object) -> tuple[dict[str, Any], dict[str, Any], str | None]:
        self._close_group()  # one left open by a request that could not close it
        session = self._session
        session.begin_group(label)
        self._open_group = ticket
        try:
            ensure_built(session.document)
            return session.document.to_dict(), summarize_document(session.document), self._read_context()
        except BaseException:
            self._close_group(ticket)
            raise

    def _end(self, ticket: object, before: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        self._close_group(ticket)
        document = self._session.document
        return summarize_document(document), document.to_dict() != before

    def _close_group(self, ticket: object | None = None) -> None:
        """Close the undo group this assistant still has open, if any.

        With ``ticket`` only that request's group is closed, so a job that runs
        late cannot end a newer request's group.
        """
        if self._open_group is None or (ticket is not None and ticket is not self._open_group):
            return
        if self._session.in_group:
            self._session.end_group()
        self._open_group = None

    # -- helpers ---------------------------------------------------------------

    def _read_context(self) -> str | None:
        if self._context_provider is None:
            return None
        try:
            text = self._context_provider()
        except Exception:  # noqa: BLE001 - the request is still worth running without it
            _logger.exception("assistant context provider failed")
            return None
        return text[:_MAX_CONTEXT_CHARS] if isinstance(text, str) and text.strip() else None

    def _user_turn(self, text: str, state: dict[str, Any], context: str | None = None) -> str:
        notes = "".join(note + "\n\n" for note in self._notes)
        self._notes.clear()
        extra = f"\n\n<selection>\n{context}\n</selection>" if context else ""
        turn = f"{notes}{text}\n\n<model_state>\n{bounded_state_text(state)}\n</model_state>{extra}"
        # A lone surrogate would make every later request impossible to encode.
        return turn.encode("utf-8", "replace").decode("utf-8")

    def _counted_call(self, progress: _Progress, cancel: threading.Event, on_event: _Listener) -> ChatResult:
        """One model call, added to both usage totals however it ends."""
        usage: Usage | None = None
        try:
            result = self._call_model(cancel, on_event)
            usage = result.usage
            return result
        except _Stop as stop:
            usage = stop.usage
            raise
        finally:
            progress.usage = progress.usage.plus(usage)
            self._usage = self._usage.plus(usage)

    def _call_model(self, cancel: threading.Event, on_event: _Listener) -> ChatResult:
        result: ChatResult | None = None
        try:
            for event in self._client.stream(
                list(self._history), self._toolset.tools, None, cancel=cancel, **self._client_options
            ):
                if isinstance(event, TextDelta):
                    if event.text:
                        self._emit(on_event, AssistantText(event.text))
                elif isinstance(event, ReasoningDelta):
                    if event.text:
                        self._emit(on_event, AssistantReasoning(event.text))
                elif isinstance(event, StreamDone):
                    result = event.result
            if result is None:
                raise LlmResponseError("模型的回應沒有結束事件")
            if cancel.is_set():
                # Arrived complete, but the user asked to stop: do not act on it.
                raise LlmCancelled("請求已被使用者取消")
        except LlmCancelled as exc:
            raise _Stop("cancelled", _safe(exc) or "已取消", _failed_usage(result, exc)) from None
        except LlmRefusalError as exc:
            raise _Stop("refused", _safe(exc), _failed_usage(result, exc)) from None
        except LlmError as exc:
            raise _Stop("error", _safe(exc), _failed_usage(result, exc)) from None
        return result

    def _answer_tools(
        self,
        calls: list[ToolCall],
        cancel: threading.Event,
        on_event: _Listener,
        skip: str | None,
    ) -> None:
        """Run the calls in order, appending one result per call."""
        for call in calls:
            outcome: ToolOutcome
            if skip is not None:
                outcome = ToolOutcome(False, {"ok": False, "error": skip})
            elif cancel.is_set():
                outcome = ToolOutcome(False, {"ok": False, "error": "使用者已中止請求，此工具呼叫未執行"})
            else:
                outcome = self._run_one(call, on_event)
            self._emit(on_event, self._record(call.id, call.name, outcome))

    def _record(self, call_id: str, name: str, outcome: ToolOutcome) -> ToolFinished:
        """Append one tool result to the history; returns the event that reports it."""
        content = outcome.to_json()
        message = tool_result_message(call_id, content)
        if not outcome.ok:
            message["is_error"] = True
        self._history.append(message)
        return ToolFinished(call_id, name, outcome.ok, json.loads(content))

    def _answer_unanswered(self) -> list[ToolFinished]:
        """Give each call of the last reply that has no result an error result.

        Only needed when the loop was left abnormally; without it the server
        would reject every later request.
        """
        for index in range(len(self._history) - 1, 0, -1):
            if self._history[index]["role"] == "assistant":
                break
        else:
            return []
        answered = [m["tool_call_id"] for m in self._history[index + 1 :] if m["role"] == "tool"]
        added: list[ToolFinished] = []
        for call in self._history[index].get("tool_calls") or []:
            if call["id"] in answered:
                answered.remove(call["id"])
                continue
            error = "請求中斷，沒有取得此工具呼叫的結果；請以 model_state 確認模型是否改變"
            outcome = ToolOutcome(False, {"ok": False, "error": error})
            added.append(self._record(call["id"], call["function"]["name"], outcome))
        return added

    def _run_one(self, call: ToolCall, on_event: _Listener) -> ToolOutcome:
        binding = self._toolset.binding(call.name)
        problem = call.arguments_error()
        arguments = None if problem is not None else call.arguments
        self._emit(
            on_event,
            ToolStarted(call.id, call.name, arguments, binding.command if binding is not None else None),
        )
        if binding is None:
            return ToolOutcome(
                False,
                {"ok": False, "error": f"沒有名為 {call.name!r} 的工具。可用工具：{', '.join(self._toolset.names())}"},
            )
        if arguments is None:
            return ToolOutcome(False, {"ok": False, "error": f"工具參數無效，未執行：{problem}"})
        try:
            outcome = self._executor(lambda: run_tool(self._session, self._toolset, call.name, arguments))
        except Exception as exc:  # noqa: BLE001 - the call still needs a result
            _logger.exception("tool %r failed", call.name)
            return ToolOutcome(False, {"ok": False, "error": f"工具執行時發生內部錯誤：{_safe(exc)}"})
        if not isinstance(outcome, ToolOutcome):
            _logger.error("executor returned %s instead of the result of %r", type(outcome).__name__, call.name)
            error = "沒有收到工具的執行結果（執行器沒有回傳）；模型可能已改變，請用 model_state 確認"
            return ToolOutcome(False, {"ok": False, "error": error})
        return outcome
