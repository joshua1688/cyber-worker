"""gesture（多指手势、长按拖动）、adjust_picker（滚轮选择器）和 device（设备上的固定动作）：步骤名怎么写、参数怎么交给驱动。"""
from __future__ import annotations

from typing import Any

from cyber_worker.automation.agent.base import LiveError

WAYS = {"up": "上", "down": "下", "left": "左", "right": "右"}
DEVICE_NAMES = {"notifications": "打开通知栏", "quick_settings": "打开快捷设置", "close_panels": "收起通知栏",
                "landscape": "横屏", "portrait": "竖屏", "auto_rotate": "跟着设备转屏"}
ONLY_TOUCH = "只在手机 / 平板上能用；电脑上的窗口用 click、scroll、drag"


def gesture_name(a: dict) -> str:
    kind = a["kind"]
    if kind == "pinch":
        return "双指放大" if a["scale"] > 1 else "双指缩小"
    if kind == "rotate":
        return f"双指{'顺' if a['degrees'] > 0 else '逆'}时针转 {abs(round(a['degrees']))} 度"
    if kind == "multi_swipe":
        return f"{'两三四'[int(a['fingers']) - 2]}指往{WAYS[a['direction']]}划"
    return "长按拖动" if kind == "hold_drag" else "按住一处点另一处"


def picker_name(a: dict) -> str:
    return f"滚轮拨到「{a['value']}」"


def device_name(a: dict) -> str:
    return f"{'重新' if a.get('again') else ''}打开「{a['app']}」" if a["action"] == "open_app" else DEVICE_NAMES[a["action"]]


OLD_PAGE = "（停在上次没关的里面某一页，不是首页；和这件事无关就先按 back 退到首页，别在这页上找）"
NAMES = {"gesture": gesture_name, "device": device_name, "adjust_picker": picker_name}


def _point(driver: Any, seen: dict, name: Any, at: Any) -> tuple[float, float]:
    """编号（或控件上的字）→ 它的中心；没给就按坐标，再没有就是画面正中。"""
    if name:
        ref = next((r for r, t in seen.items() if str(name) in (r, t)), None)
        rect = driver.rect(ref) if ref else None
        if rect is None:
            raise LiveError(f"画面上没有「{seen.get(str(name), name)}」，重新看一下画面")
        return rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    return driver.device_point((at[0] / 1000, at[1] / 1000) if at else (0.5, 0.5))


def perform(tool: str, a: dict, driver: Any, seen: dict) -> str:
    """做一个手势或设备动作。返回要接在这一步后面的话，没有是空的。"""
    if not getattr(driver, "touch", lambda: False)() or not hasattr(driver, "touch_gesture"):
        raise LiveError(f"{tool} {ONLY_TOUCH}")
    if tool == "device":
        app = driver.device_action(a["action"], str(a.get("app") or ""), **({"again": True} if a.get("again") else {}))
        inside = a["action"] == "open_app" and getattr(driver, "pages_open", lambda _app: 1)(app) > 1
        return OLD_PAGE if inside else ""
    if tool == "adjust_picker":
        driver.adjust_picker(_point(driver, seen, a.get("target"), a.get("at")), str(a["value"]))
        return ""
    kind = a["kind"]
    to = _point(driver, seen, a.get("to"), a.get("to_at")) if kind in ("hold_drag", "hold_tap") else None
    driver.touch_gesture(kind, _point(driver, seen, a.get("target"), a.get("at")), to=to,
                         scale=float(a.get("scale") or 2), degrees=float(a.get("degrees") or 90),
                         direction=str(a.get("direction") or "up"), fingers=int(a.get("fingers") or 2),
                         times=int(a.get("times") or 1))
    return ""
