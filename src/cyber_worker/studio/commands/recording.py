"""助手的录像（视频页第二栏）和剪好的视频（第三栏）：在文件夹里显示、删、导出分享、核对剪了哪里。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, page_command, route

RID = {"type": "string", "description": "录像的编号（页面上用的）"}
EID = {"type": "string", "description": "剪好的视频的编号（页面上用的）"}


def _changed(ctx) -> None:
    ctx.st.hub.publish({"type": "recording_saved"})  # 视频页跟着刷新


@command("recording.reveal", "在文件夹里显示一段录像（不写 = 打开录像文件夹；path = 导出的那个文件）", params={
    "properties": {"id": RID, "path": {"type": "string", "description": "分享导出的文件"}}})
def reveal(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import recordings
    if a.get("path"):
        route(recordings.reveal_file, ctx.request, recordings.RevealFileBody(path=a["path"]))
    else:
        route(recordings.reveal_route, ctx.request, recordings.RevealBody(id=a.get("id") or None))
    return Done([], "在文件夹里打开了")


@command("recording.delete", "删掉一段录像（连同过程记录）。删了找不回来", risk="delete", params={
    "properties": {"id": RID}, "required": ["id"]})
def delete(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import recordings
    route(recordings.delete, ctx.request, a["id"])
    _changed(ctx)
    return Done([], "已删除这段录像")


@command("recording.export", "把一段录像导出成带水印的视频（整局 / 最后 30 秒 / 精彩时刻），放进导出文件夹", params={
    "properties": {"id": RID,
                   "clip": {"type": "string", "enum": ["all", "last", "highlight"],
                            "enumNames": ["整局", "最后 30 秒", "精彩时刻"]},
                   "height": {"type": "integer", "enum": [1080, 720], "enumNames": ["1080p", "720p"]}},
    "required": ["id"]})
def export(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import recordings
    got = route(recordings.export_route, ctx.request, recordings.ExportBody(
        id=a["id"], clip=a.get("clip") or "all", height=a.get("height") or 1080))
    return Done([], f"已导出「{got['name']}」：{got['path']}", data=got)


page_command("recording.share", "打开一段录像的分享窗口（选片段和清晰度再导出）", page="videos", params={
    "properties": {"id": RID}, "required": ["id"]})


@command("edit.reveal", "在文件夹里显示一个剪好的视频（不写 = 打开「剪好的视频」文件夹）", params={
    "properties": {"id": EID}})
def reveal_edit(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import edited_videos
    route(edited_videos.reveal_route, ctx.request, edited_videos.RevealBody(id=a.get("id") or None))
    return Done([], "在文件夹里打开了")


@command("edit.delete", "删掉一个剪好的视频（挪进废纸篓，原片不动）", risk="delete", params={
    "properties": {"id": EID}, "required": ["id"]})
def delete_edit(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import edited_videos
    route(edited_videos.delete, ctx.request, a["id"])
    ctx.st.hub.publish({"type": "edits"})
    return Done([], "已删除剪好的视频（原片没动）")


page_command("edit.review", "打开「核对剪了哪里」：剪后 / 原片对照、每一处剪了什么", page="", params={
    "properties": {"id": EID}, "required": ["id"]})
