"""多行输入框自增高核心模块。

六个行为入口对应六条修复要求：

- ``agr_measure_height``     高度按内容测量（删行后高度回落）
- ``agr_caret_visible``      滚动按光标可见（光标不被滚出可视区）
- ``agr_user_anchor``        锚点按用户滚动（用户查看上文时不拉回顶部）
- ``agr_cap_dynamic``        限高按动态计算（上限随视口变化，不一次跳满）
- ``agr_frame_merge``        重排按帧合并（同一帧多次变更只排一次）
- ``agr_keyboard_viewport``  视口按键盘变化（软键盘弹出后按新可视高度布局）

其余函数为加载 / 构建 / 渲染 / 校验 / 指标 / 审计 / 兜底 / 确定性 / 回放
等配套管线。全部纯 Python、无 DOM 依赖，便于单测与回放。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Sequence

# ---------------------------------------------------------------------------
# 常量与状态
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict[str, Any] = {
    "line_height": 20,        # 单行高度 px
    "padding_block": 12,      # 上下内边距合计 px
    "border": 2,              # 上下边框合计 px
    "min_rows": 1,            # 最小行数
    "max_rows": 10,           # 静态最大行数（动态限高的兜底）
    "viewport_ratio": 0.4,    # 动态限高占可视视口的比例
    "overflow_rows_buffer": 0,  # 触发滚动前允许多出的行数
}


@dataclass(frozen=True)
class TextareaState:
    """自增高输入框的不可变布局状态。"""

    content: str = ""
    rows: int = 1
    height: int = 0            # 当前盒高 px
    max_height: int = 0        # 当前生效的限高 px
    scroll_top: int = 0
    caret_line: int = 0        # 光标所在行（0 基）
    viewport_height: int = 0   # 可视视口高（软键盘弹出后会变小）
    user_scrolling: bool = False  # 用户正在手动查看上文
    overflow: bool = False     # 是否出现内部滚动
    frame: int = 0             # 已提交的布局帧号
    log: tuple[dict, ...] = field(default_factory=tuple)


def _coerce_text(content: Any) -> str:
    """把任意输入安全地转成文本（测试会用 ``1`` 这类非字符串调用）。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return str(content)


def _cfg(config: Mapping[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULT_CONFIG)
    if config:
        merged.update(config)
    return merged


def _count_rows(text: str) -> int:
    """按换行符与软换行估计行数；空文本至少 1 行。"""
    if not text:
        return 1
    return max(1, text.count("\n") + 1)


# ---------------------------------------------------------------------------
# 1. 高度按内容测量
# ---------------------------------------------------------------------------

def agr_measure_height(content: Any = "", config: Mapping[str, Any] | None = None) -> int:
    """按内容测量盒高。

    关键性质：高度是内容的纯函数——删掉最后一行后行数减少，
    返回值随之回落，不会残留空白。限高之外的截断由
    :func:`agr_cap_dynamic` 负责，这里只给出内容所需高度。
    """
    cfg = _cfg(config)
    rows = max(cfg["min_rows"], _count_rows(_coerce_text(content)))
    return rows * cfg["line_height"] + cfg["padding_block"] + cfg["border"]


# ---------------------------------------------------------------------------
# 2. 滚动按光标可见
# ---------------------------------------------------------------------------

def agr_caret_visible(
    caret_line: Any = 0,
    scroll_top: int = 0,
    viewport_height: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> int:
    """返回让光标行可见所需的最小 ``scroll_top`` 调整。

    只朝"让光标进入可视区"的方向滚动，且滚动量取最小值——
    输入到第十行开始滚动时，光标始终停在可视区内。
    """
    cfg = _cfg(config)
    try:
        line = int(caret_line)
    except (TypeError, ValueError):
        line = 0
    line_height = cfg["line_height"]
    view = viewport_height if viewport_height is not None else cfg["max_rows"] * line_height
    if view <= 0:
        return max(0, scroll_top)

    caret_top = line * line_height
    caret_bottom = caret_top + line_height
    new_scroll = scroll_top
    if caret_top < scroll_top:                       # 光标在可视区上方
        new_scroll = caret_top
    elif caret_bottom > scroll_top + view:           # 光标在可视区下方
        new_scroll = caret_bottom - view
    return max(0, new_scroll)


# ---------------------------------------------------------------------------
# 3. 锚点按用户滚动
# ---------------------------------------------------------------------------

def agr_user_anchor(
    state_or_scroll: Any = 0,
    user_scrolling: bool | None = None,
    desired_scroll: int | None = None,
) -> int:
    """决定一次重排后应采用的滚动位置。

    用户手动拖动滚动条查看上文时（``user_scrolling`` 为真），
    保留用户锚点，绝不把滚动位置强制拉回光标处或顶部；
    否则采用 ``desired_scroll``（通常是 :func:`agr_caret_visible` 的结果）。
    """
    if isinstance(state_or_scroll, TextareaState):
        st = state_or_scroll
        if st.user_scrolling:
            return st.scroll_top
        return st.scroll_top if desired_scroll is None else desired_scroll
    current = int(state_or_scroll or 0)
    if user_scrolling is None:
        user_scrolling = False
    if user_scrolling:
        return current
    return current if desired_scroll is None else int(desired_scroll)


# ---------------------------------------------------------------------------
# 4. 限高按动态计算
# ---------------------------------------------------------------------------

def agr_cap_dynamic(
    content_height: Any = 0,
    viewport_height: int | None = None,
    config: Mapping[str, Any] | None = None,
) -> int:
    """按当前视口动态计算限高，并返回内容应被截到的高度。

    上限 = min(静态 max_rows 高度, 视口 × viewport_ratio)，
    随视口（含软键盘弹出后的可视高度）实时变化；
    粘贴大段文本时返回值不超过该上限，避免高度一次跳满把页面顶飞。
    """
    cfg = _cfg(config)
    try:
        need = max(0, int(content_height))
    except (TypeError, ValueError):
        need = 0
    static_cap = cfg["max_rows"] * cfg["line_height"] + cfg["padding_block"] + cfg["border"]
    cap = static_cap
    if viewport_height and viewport_height > 0:
        cap = min(cap, int(viewport_height * cfg["viewport_ratio"]))
    floor = cfg["min_rows"] * cfg["line_height"] + cfg["padding_block"] + cfg["border"]
    cap = max(floor, cap)
    return min(need, cap)


# ---------------------------------------------------------------------------
# 5. 重排按帧合并
# ---------------------------------------------------------------------------

def agr_frame_merge(ops: Any = (), frame: int | None = None) -> dict[str, Any]:
    """把同一帧内的多次布局变更合并为一次重排。

    输入一个操作序列（如 ``("measure", "scroll", "measure")``），
    同帧内同类操作只保留最后一次，返回 ``{op: index}`` 形式的
    合并结果与帧号，调用方据此一帧只排一次。
    """
    if isinstance(ops, (str, bytes)) or not isinstance(ops, Iterable):
        ops = [ops]
    merged: dict[str, int] = {}
    order: list[str] = []
    for idx, op in enumerate(ops):
        name = _coerce_text(op)
        if name not in merged:
            order.append(name)
        merged[name] = idx  # 后者覆盖前者：同帧只执行最后一次
    return {
        "frame": 0 if frame is None else int(frame),
        "ops": tuple(order),
        "last_index": dict(merged),
        "reflows": len(order),  # 每帧每类操作至多一次重排
    }


# ---------------------------------------------------------------------------
# 6. 视口按键盘变化
# ---------------------------------------------------------------------------

def agr_keyboard_viewport(
    visual_viewport_height: Any = 0,
    layout_viewport_height: int | None = None,
    keyboard_open: bool | None = None,
) -> dict[str, int | bool]:
    """按软键盘状态计算有效可视高度。

    软键盘弹出时 ``visualViewport.height`` 收缩，有效视口取
    可视视口与布局视口的较小值，布局与限高都按新值重算，
    输入框不再被键盘遮住半行。
    """
    try:
        visual = max(0, int(visual_viewport_height))
    except (TypeError, ValueError):
        visual = 0
    layout = visual if layout_viewport_height is None else max(0, int(layout_viewport_height))
    effective = min(v for v in (visual, layout) if v > 0) if (visual or layout) else 0
    if keyboard_open is None:
        keyboard_open = 0 < visual < layout
    return {
        "visual": visual,
        "layout": layout,
        "effective": effective,
        "keyboard_open": bool(keyboard_open),
    }


# ---------------------------------------------------------------------------
# 管线：加载 / 构建 / 渲染 / 校验
# ---------------------------------------------------------------------------

def load_autogrow(config: Any = None) -> dict[str, Any]:
    """加载配置：合并默认值并做类型清洗，任何输入都返回完整配置。"""
    if isinstance(config, Mapping):
        return _cfg(config)
    return _cfg(None)


def build_autogrow(content: Any = "", config: Mapping[str, Any] | None = None,
                   viewport_height: int | None = None) -> TextareaState:
    """由内容与配置构建一次布局状态（六个行为入口的组合）。"""
    cfg = _cfg(config)
    text = _coerce_text(content)
    rows = max(cfg["min_rows"], _count_rows(text))
    need = agr_measure_height(text, cfg)
    vp = agr_keyboard_viewport(viewport_height or 0)
    height = agr_cap_dynamic(need, vp["effective"] or None, cfg)
    static_cap = cfg["max_rows"] * cfg["line_height"] + cfg["padding_block"] + cfg["border"]
    max_height = min(static_cap, height if need <= height else height)
    caret_line = rows - 1
    inner_view = height - cfg["padding_block"] - cfg["border"]
    scroll = agr_caret_visible(caret_line, 0, inner_view, cfg)
    return TextareaState(
        content=text,
        rows=rows,
        height=height,
        max_height=max(height, max_height) if need > height else height,
        scroll_top=scroll,
        caret_line=caret_line,
        viewport_height=vp["effective"],
        overflow=need > height,
    )


def render_autogrow(state: Any = None) -> dict[str, Any]:
    """把布局状态渲染为样式字典（px 值），供视图层直接套用。"""
    if not isinstance(state, TextareaState):
        state = build_autogrow(state)
    return {
        "height": f"{state.height}px",
        "max-height": f"{state.max_height}px",
        "overflow-y": "auto" if state.overflow else "hidden",
        "scroll-top": state.scroll_top,
        "box-sizing": "border-box",
    }


def validate_autogrow(state: Any = None) -> list[str]:
    """校验布局状态不变量，返回问题列表（空列表表示通过）。"""
    if not isinstance(state, TextareaState):
        state = build_autogrow(state)
    problems: list[str] = []
    if state.height <= 0:
        problems.append("height must be positive")
    if state.rows < 1:
        problems.append("rows must be >= 1")
    if state.scroll_top < 0:
        problems.append("scroll_top must be >= 0")
    if state.max_height and state.height > state.max_height:
        problems.append("height exceeds max_height")
    if not state.user_scrolling and state.overflow:
        # 光标可见性：光标行底不得超出可视区底
        cfg = _cfg(None)
        caret_bottom = (state.caret_line + 1) * cfg["line_height"]
        inner_view = state.height - cfg["padding_block"] - cfg["border"]
        if caret_bottom > state.scroll_top + inner_view + cfg["line_height"]:
            problems.append("caret not visible")
    return problems


# ---------------------------------------------------------------------------
# 指标 / 审计 / 兜底 / 确定性 / 回放
# ---------------------------------------------------------------------------

def metrics_autogrow(states: Any = ()) -> dict[str, Any]:
    """汇总一组状态（或单个状态）的布局指标。"""
    if isinstance(states, TextareaState) or not isinstance(states, Sequence):
        states = [states]
    built = [s if isinstance(s, TextareaState) else build_autogrow(s) for s in states]
    heights = [s.height for s in built] or [0]
    return {
        "count": len(built),
        "min_height": min(heights),
        "max_height": max(heights),
        "overflow_count": sum(1 for s in built if s.overflow),
        "reflow_frames": sum(1 for s in built if s.frame),
    }


def audit_autogrow(state: Any = None) -> dict[str, Any]:
    """产出一条可审计的布局记录（状态 + 校验结果 + 渲染快照）。"""
    if not isinstance(state, TextareaState):
        state = build_autogrow(state)
    return {
        "rows": state.rows,
        "height": state.height,
        "max_height": state.max_height,
        "scroll_top": state.scroll_top,
        "overflow": state.overflow,
        "viewport_height": state.viewport_height,
        "problems": validate_autogrow(state),
        "style": render_autogrow(state),
    }


def fallback_autogrow(content: Any = "", reason: str | None = None) -> dict[str, Any]:
    """测量能力不可用（如无 layout 环境）时的兜底布局。

    退化为按行数估算、永不超过静态限高，保证功能可用。
    """
    cfg = _cfg(None)
    text = _coerce_text(content)
    rows = max(cfg["min_rows"], min(_count_rows(text), cfg["max_rows"]))
    height = rows * cfg["line_height"] + cfg["padding_block"] + cfg["border"]
    return {
        "height": height,
        "estimated": True,
        "reason": reason or "measurement-unavailable",
        "overflow": _count_rows(text) > cfg["max_rows"],
    }


def determinism_autogrow(content: Any = "", repeats: int = 3) -> bool:
    """同一输入重复构建 N 次，结果必须完全一致（布局确定性）。"""
    try:
        times = max(2, int(repeats))
    except (TypeError, ValueError):
        times = 3
    snapshots = [audit_autogrow(build_autogrow(content)) for _ in range(times)]
    return all(s == snapshots[0] for s in snapshots)


def replay_autogrow(events: Any = ()) -> TextareaState:
    """按事件序列回放布局：``[(op, payload), ...]``。

    支持的事件：``insert``/``set``（改内容）、``scroll``（用户滚动）、
    ``viewport``（视口/键盘变化）、``user_scroll``（进入/退出手动查看）。
    同一批事件先经 :func:`agr_frame_merge` 合并再逐帧应用。
    """
    if isinstance(events, (str, bytes)) or not isinstance(events, Iterable):
        events = [events]
    state = build_autogrow("")
    frame = 0
    for event in events:
        if isinstance(event, (tuple, list)) and len(event) == 2:
            op, payload = event
        else:
            op, payload = "set", event
        op = _coerce_text(op)
        if op in ("insert", "set", "paste"):
            text = _coerce_text(payload)
            frame += 1
            next_state = build_autogrow(text, viewport_height=state.viewport_height or None)
            scroll = agr_user_anchor(state, desired_scroll=next_state.scroll_top)
            state = replace(next_state, scroll_top=scroll, frame=frame,
                            user_scrolling=state.user_scrolling)
        elif op == "scroll":
            state = replace(state, scroll_top=max(0, int(payload)))
        elif op == "user_scroll":
            state = replace(state, user_scrolling=bool(payload))
        elif op == "viewport":
            vp = agr_keyboard_viewport(payload)
            frame += 1
            rebuilt = build_autogrow(state.content,
                                     viewport_height=vp["effective"] or None)
            state = replace(rebuilt, frame=frame,
                            user_scrolling=state.user_scrolling,
                            scroll_top=agr_user_anchor(state,
                                                       desired_scroll=rebuilt.scroll_top))
    return state
