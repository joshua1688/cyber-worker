"""设置 › 功能组件：按功能列出要在这台电脑上装的东西（小模型、资源包、移动设备要的投屏工具），下载 / 停下 / 删掉。
助手做事时问过你再下的，也走同一个模型架子（infra/models.Shelf），所以这里看得到它正在下。"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request

from cyber_worker.automation.io.android.adb import device_labels
from cyber_worker.infra.resources import merge
from cyber_worker.infra.speech.voice_service import supported
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/models")


@dataclass(frozen=True)
class Feature:
    id: str
    icon: str
    title: str
    text: str           # 一句话：能干什么
    keys: tuple[str, ...]  # 要哪几个模型（infra/models.MODELS）
    source: str = "models"  # models = 模型架子；mobile = 移动设备组件（infra/mobile.MobileKit）
    note: str = ""          # 下载前要知道的一句（许可）
    packs: tuple[str, ...] = ()  # 还要哪几个资源包（infra/resources.PACKS：表情包图片等，不在代码仓库里）
    needs: tuple[str, ...] = ()  # 依赖别的行的模型：下载时缺了一起下，大小不算这一行，删这一行也不删它

    @property
    def all_keys(self) -> tuple[str, ...]:
        return self.keys + self.needs


FEATURES = (  # 从上到下按用得多少（重要程度）排
    Feature("video", "🎬", "视频分析", "切分镜头、转文字、分出谁在说话", ("shots", "speakers"), needs=("speech",)),
    Feature("speech", "🎙️", "语音识别", "把语音消息、录音里说的话转成文字", ("speech",)),
    Feature("voice", "🔊", "语音播报", "把助手的想法念出来", ("voice",)),
    Feature("whole", "✂️", "认整体", "认出画面上一样东西的完整轮廓", ("sam3",)),
    Feature("see", "🖼️", "以图搜图", "看出两张图是不是同样的内容", ("dino",)),
    Feature("look", "🔍", "文字搜图", "在分析过的视频里，用一句话描述找画面", ("clip",)),
    Feature("stickers", "😏", "发表情包", "按聊天的意思挑表情包", ("bge",), packs=("stickers",)),
    Feature("mobile", "📱", "移动设备", "让助手操作接在电脑上的手机、平板", ("scrcpy",), "mobile"),
)


def _shelf(request: Request):
    shelf = getattr(studio(request), "models", None)
    if shelf is None:
        raise HTTPException(503, "模型架子还没准备好，过一会儿再试")
    return shelf


def _kit(request: Request):
    kit = getattr(studio(request), "mobile", None)
    if kit is None:
        raise HTTPException(503, "移动设备组件还没准备好，过一会儿再试")
    return kit


def _source(request: Request, f: Feature):
    return _kit(request) if f.source == "mobile" else _shelf(request)


def _connected(row: dict, request: Request) -> dict:
    """移动设备装好后：接着的是什么设备（插拔时 DeviceWatch 推 mobile 事件，页面再来问）；没接是空的。
    waiting = 插上了但设备上还没点「允许 USB 调试」。"""
    if row.get("state") == "ok":
        watch = getattr(studio(request), "device_watch", None)
        row["device"] = watch.label if watch is not None else "、".join(device_labels())
        row["waiting"] = bool(watch is not None and watch.waiting)
    return row


def _packs(request: Request):
    return getattr(studio(request), "packs", None)


def _feature(fid: str) -> Feature:
    for f in FEATURES:
        if f.id == fid:
            return f
    raise HTTPException(404, "没有这个功能")


def _row(source, f: Feature, packs=None) -> dict:
    state = source.status(f.all_keys)  # 依赖缺了这一行就不算下好（要再点下载补上）
    if f.needs:
        state["size"] = source.status(f.keys)["size"]  # 只写自己那部分大小，共用的算在它自己那一行
    if f.packs and packs is not None:
        state = merge(state, packs.status(f.packs))
    return {"id": f.id, "icon": f.icon, "title": f.title, "text": f.text, "note": f.note, **state}


@router.get("")
def list_models(request: Request):
    shelf, packs, kit = _shelf(request), _packs(request), getattr(studio(request), "mobile", None)
    rows = [_connected(_row(kit, f), request) if f.source == "mobile" else _row(shelf, f, packs) for f in FEATURES
            if (f.source != "mobile" or kit is not None) and (f.id != "voice" or supported())]
    used = shelf.used() + (packs.used() if packs is not None else 0) + (kit.used() if kit is not None else 0)
    return {"features": rows, "used": used}


@router.post("/{fid}")
def download(fid: str, request: Request):
    f = _feature(fid)
    source, packs = _source(request, f), _packs(request)
    source.start(f.all_keys)
    if f.packs and packs is not None:
        packs.start(f.packs)
    return _row(source, f, packs)


@router.post("/{fid}/cancel")
def cancel(fid: str, request: Request):
    f = _feature(fid)
    source, packs = _source(request, f), _packs(request)
    source.cancel(f.all_keys)
    if f.packs and packs is not None:
        packs.cancel(f.packs)
    return _row(source, f, packs)


@router.delete("/{fid}")
def remove(fid: str, request: Request):
    f = _feature(fid)
    if f.source == "mobile":
        kit = _kit(request)
        kit.remove(f.keys)
        return _row(kit, f)
    shelf = _shelf(request)
    if f.id == "voice":  # 正在用的合成进程先关掉
        studio(request).voice.close()
    shelf.remove(f.keys)  # 只删自己的；依赖（视频分析要的语音识别）在它自己那一行删，删了视频分析变回「下载」
    packs = _packs(request)
    if f.packs and packs is not None:
        packs.remove(f.packs)
    return _row(shelf, f, packs)
