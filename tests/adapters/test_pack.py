"""平台包导出 / 导入的格式与安全校验（不涉及 studio）。"""

import io
import json
import zipfile

import numpy as np
import pytest
import yaml
from helpers import pattern

from cyber_worker.adapters.pack import (
    MANIFEST,
    PackError,
    export_pack,
    read_pack,
    unpack,
)
from cyber_worker.automation.anchors import add_anchor, save_target_crop
from cyber_worker.automation.schema import Click, TypeText, Window, Workflow
from cyber_worker.automation.screenshot.storage import write_image


def make_platform(root):
    """一个带参考截图、页面锚点、按图找目标的 qq 平台目录。"""
    tpl = root / "qq" / "workflows"
    tpl.mkdir(parents=True)
    path = tpl / "聊天.yaml"
    Workflow(
        name="聊天", platform="qq", reference="聊天.png",
        window=Window(app="QQ", width=320, height=740),
        windows={"w2": Window(app="QQ", title="My Sky", width=680, height=613)},
        steps=[Click(id="s01", x=10, y=10), TypeText(id="s02", text="hi", expected_page="页面1")],
    ).dump(path)
    write_image(tpl / "聊天.png", np.zeros((20, 20, 3), np.uint8))
    frame = np.zeros((200, 200, 3), np.uint8)
    frame[40:72, 50:82] = pattern(32, 32)
    add_anchor(path, "页面1", (50, 40, 32, 32), frame, 1.0)
    workflow = Workflow.load(path)
    workflow.steps[0].target = save_target_crop(path, "s01", frame[40:72, 50:82], (50, 40, 32, 32), 1.0)
    workflow.dump(path)
    return root / "qq"


def make_zip(files: dict[str, bytes | str], manifest: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if manifest is not False:
            z.writestr(MANIFEST, json.dumps(manifest or {"format": 1, "platform": "qq"}))
        for name, content in files.items():
            z.writestr(name, content)
    return buf.getvalue()


WORKFLOW = yaml.safe_dump({"name": "m", "window": {"app": "QQ", "width": 10, "height": 10}, "steps": []})


def test_old_pack_with_templates_dir_still_imports(tmp_path):
    """「宏」改叫「流程」以前导出的包：工作流在 templates/ 下，清单里叫 macros，导入后放进 workflows/。"""
    manifest = {"format": 1, "platform": "qq", "macros": [{"file": "templates/m.yaml", "name": "m"}]}
    got = unpack(make_zip({"templates/m.yaml": WORKFLOW}, manifest), tmp_path / "dst")
    assert [(m.file, m.name) for m in got.workflows] == [("workflows/m.yaml", "m")]
    assert Workflow.load(tmp_path / "dst" / "workflows" / "m.yaml").name == "m"


def test_round_trip_keeps_workflow_anchors_and_targets(tmp_path):
    src = make_platform(tmp_path / "src")
    manifest = unpack(export_pack(src), tmp_path / "dst")

    assert manifest.platform == "qq"
    assert manifest.apps == ["QQ"]
    assert [m.name for m in manifest.workflows] == ["聊天"]
    tpl = tmp_path / "dst" / "workflows"
    workflow = Workflow.load(tpl / "聊天.yaml")
    assert [s.id for s in workflow.steps] == ["s01", "s02"]
    assert (tpl / workflow.steps[0].target.image).exists()
    assert (tpl / "聊天.anchors" / "页面1_1.png").exists()
    assert (tpl / "聊天.pages.yaml").exists()


def test_export_keeps_screenshots_unless_turned_off(tmp_path):
    """默认带上录制截图，导入的人能看到每一步在哪操作；设置里关掉时图和引用都去掉。"""
    src = make_platform(tmp_path / "src")
    with zipfile.ZipFile(io.BytesIO(export_pack(src))) as z:
        assert "workflows/聊天.png" in z.namelist()
        assert yaml.safe_load(z.read("workflows/聊天.yaml"))["reference"] == "聊天.png"
    with zipfile.ZipFile(io.BytesIO(export_pack(src, screenshots=False))) as z:
        names = z.namelist()
        raw = yaml.safe_load(z.read("workflows/聊天.yaml"))
    assert "workflows/聊天.png" not in names
    assert "reference" not in raw


@pytest.mark.parametrize("name", ["../evil.yaml", "/abs.yaml", "workflows/../../x.png", "C:/x.png",
                                  "workflows\\x.png", "./workflows/a.yaml"])
def test_rejects_unsafe_paths(name):
    with pytest.raises(PackError):
        read_pack(make_zip({"workflows/m.yaml": WORKFLOW, name: WORKFLOW}))


def test_rejects_garbage_and_missing_manifest():
    with pytest.raises(PackError, match="不是有效"):
        read_pack(b"not a zip")
    with pytest.raises(PackError, match="manifest"):
        read_pack(make_zip({"workflows/m.yaml": WORKFLOW}, manifest=False))


@pytest.mark.parametrize("files", [
    {"workflows/m.yaml": WORKFLOW, "workflows/run.exe": b"MZ"},  # 不支持的类型
    {"workflows/m.yaml": WORKFLOW, "workflows/a.png": b"not png"},  # 冒充 png
    {"workflows/m.yaml": "steps: [1, 2"},  # 坏 yaml
    {"workflows/m.yaml": yaml.safe_dump({"name": "m"})},  # 不是工作流
    {"workflows/m.yaml": yaml.safe_dump({**yaml.safe_load(WORKFLOW), "pages": "../../../secret.yaml"})},
    {"workflows/m.pages.yaml": yaml.safe_dump(
        {"pages": {"p": {"anchors": [{"image": "../../x.png", "x": 0, "y": 0, "w": 4, "h": 4}]}}}),
     "workflows/m.yaml": WORKFLOW},
    {"pages.yaml": "{}"},  # 没有工作流
])
def test_rejects_bad_files(files):
    with pytest.raises(PackError):
        read_pack(make_zip(files))


@pytest.mark.parametrize("manifest", [{"format": 99, "platform": "qq"}, {"format": 1, "platform": "../x"},
                                      {"format": 1, "platform": ".."}, {"platform": "qq"}])
def test_rejects_bad_manifest(manifest):
    with pytest.raises(PackError):
        read_pack(make_zip({"workflows/m.yaml": WORKFLOW}, manifest))


def test_bad_pack_writes_nothing(tmp_path):
    with pytest.raises(PackError):
        unpack(make_zip({"workflows/m.yaml": WORKFLOW, "workflows/bad.png": b"x"}), tmp_path / "dst")
    assert not (tmp_path / "dst").exists()
