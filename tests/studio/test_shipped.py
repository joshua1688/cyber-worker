"""自带的工作流跟着软件更新：没改过的换新版，改过的不动，用户设的自动运行带过去。"""
from __future__ import annotations

import pytest

from cyber_worker.automation.schema import Workflow
from cyber_worker.studio import shipped

TEXT = "name: 点赞\nwindow: {app: Safari, width: 800, height: 600}\nsteps:\n# 说明\n- {id: s01, action: end, reason: %s}\n"


@pytest.fixture
def at(tmp_path):
    src = tmp_path / "builtin/github/workflows/点赞.yaml"
    src.parent.mkdir(parents=True)
    src.write_text(TEXT % "一版")
    dest = tmp_path / "lib/github/workflows/点赞.yaml"
    return src, dest, lambda: shipped.install(tmp_path / "builtin", tmp_path / "lib", tmp_path / "originals")


def reason(path):
    return Workflow.load(path).steps[0].reason


def test_an_untouched_one_follows_the_new_version(at):
    src, dest, install = at
    assert install() == [dest] and install() == []
    src.write_text(TEXT % "二版")
    assert install() == [dest] and reason(dest) == "二版" and install() == []
    src.write_text(TEXT % "三版")  # 换过一次以后还能接着换
    assert install() == [dest] and reason(dest) == "三版"


def test_running_it_or_saving_it_unchanged_is_not_an_edit(at):
    src, dest, install = at
    install()
    w = Workflow.load(dest)
    w.misses, w.missed_at = 2, "2027-01-01T00:00:00"
    w.dump(dest)  # 写法全变了（注释没了、字段换行），内容没变
    src.write_text(TEXT % "二版")
    assert install() == [dest] and reason(dest) == "二版" and Workflow.load(dest).misses == 0


def test_the_users_schedule_is_carried_over(at):
    src, dest, install = at
    install()
    w = Workflow.load(dest)
    w.auto = Workflow.model_fields["auto"].annotation.__args__[0]()
    w.dump(dest)
    src.write_text(TEXT % "二版")
    install()
    assert reason(dest) == "二版" and Workflow.load(dest).auto == w.auto


def test_an_edited_one_is_left_alone_until_it_is_changed_back(at):
    src, dest, install = at
    install()
    first = dest.read_text()
    for mine in (TEXT % "我改的", "写坏了: ["):
        dest.write_text(mine)
        src.write_text(TEXT % "二版")
        assert install() == [] and dest.read_text() == mine
    dest.write_text(first)
    assert install() == [dest] and reason(dest) == "二版"


def test_one_installed_before_originals_were_kept(at, tmp_path):
    src, dest, install = at
    dest.parent.mkdir(parents=True)
    dest.write_text(TEXT % "一版")  # 和现在自带的一样：记下原样，以后跟着换
    assert install() == []
    src.write_text(TEXT % "二版")
    assert install() == [dest]


def test_a_deleted_one_comes_back(at):
    _, dest, install = at
    install()
    dest.unlink()
    assert install() == [dest]


def test_its_anchors_and_pictures_come_along(at):
    src, dest, install = at
    install()  # 以前装的只有主文件：下次启动补齐
    for name, data in (("点赞.pages.yaml", "pages: {}"), ("点赞.png", "图"), ("点赞.anchors/甲.png", "锚点"),
                       ("点赞二.png", "别的")):
        (src.parent / name).parent.mkdir(exist_ok=True)
        (src.parent / name).write_text(data)
    assert install() == [dest] and install() == []
    assert (dest.parent / "点赞.anchors/甲.png").read_text() == "锚点" and not (dest.parent / "点赞二.png").exists()
    (src.parent / "点赞.png").write_text("新图")
    assert install() == [dest] and (dest.parent / "点赞.png").read_text() == "新图"
    (dest.parent / "点赞.anchors/甲.png").write_text("用户重新截的")
    (src.parent / "点赞.png").write_text("又一张")
    assert install() == [] and (dest.parent / "点赞.png").read_text() == "新图"
