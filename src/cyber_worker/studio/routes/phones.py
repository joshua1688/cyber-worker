"""连过这台电脑的手机（助手窗 ⋯ › 连手机 里的清单）。出二维码、移除走命令（commands/phone.py）。"""
from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/phones")


@router.get("")
def phones(request: Request):
    return [{"id": p.id, "name": p.name, "seen_at": p.seen_at} for p in request.app.state.studio.phones.book.all()]
