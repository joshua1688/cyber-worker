"""公开之前抹掉隐私：有固定样子的由程序认，人名群名由模型找，没查成就整段抹掉。"""
from __future__ import annotations

import json
from urllib.parse import unquote

import pytest

from cyber_worker.engine import issue_report, privacy
from cyber_worker.engine.issue_report import FAILED, UNMET, URL_MAX, Failure


class Finds:
    def __init__(self, *items, raw=None):
        self.raw = raw or json.dumps({"items": [{"text": t, "kind": k} for t, k in items]}, ensure_ascii=False)

    def chat(self, messages, **_):
        return self.raw


@pytest.mark.parametrize(("text", "gone", "kind"), [
    ("打 13812345678 找他", "13812345678", "手机号"),
    ("打 138 1234 5678 找他", "138 1234 5678", "手机号"),
    ("写信到 li.si@example.com", "li.si@example.com", "邮箱"),
    ("身份证 110101199003078515", "110101199003078515", "证件号"),
    ("卡号 6222 0212 3456 7890 123", "6222 0212 3456 7890 123", "银行卡号"),
    ("密码是 hunter2abc", "hunter2abc", "密钥"),
    ("Authorization: Bearer abcdefgh12345", "abcdefgh12345", "密钥"),
    ("用 sk-abcdefghijklmnop1234 连", "sk-abcdefghijklmnop1234", "密钥"),
    ("读 /Users/lisi/Documents/合同.pdf 失败", "lisi", "文件路径"),
    (r"读 C:\Users\lisi\a.txt 失败", "lisi", "文件路径"),
    ("打开 https://example.com/u/9527?token=abc", "9527", "密钥"),
    ("打开 https://example.com/u/9527?p=1", "9527", "网址"),
    ("连不上 192.168.1.20:8080", "192.168.1.20", "内网地址"),
    ("身份证 11010119900307 8515", "8515", "证件号"),
    ("护照 E12345678 过期", "E12345678", "证件号"),
    ("车牌京A·12345", "12345", "车牌"),
    ("我在 31.23041, 121.47370", "121.47370", "地点"),
    ("送到徐汇区漕溪北路 88 号 3 单元 502", "502", "地点"),
    ("送到徐汇区漕溪北路 88 号", "徐汇区", "地点"),
    ("到浦东新区世纪大道100号环球金融中心 B2", "环球金融中心", "地点"),
    ("去杭州市滨江区长河路 9 号", "滨江", "地点"),
    ("微信号 是 lin_99", "lin_99", "账号"),
    ("姓名：韩梅梅，提交", "韩梅梅", "姓名"),
    ("问问李大夫", "李大夫", "联系人"),
    ("看看老高发的", "老高", "联系人"),
    ("生日 1992年8月15日", "1992", "生日"),
    ("我是某某公司的，写封信", "某某公司", "单位"),
])
def test_fixed_shapes_are_masked(text, gone, kind):
    got = privacy.flat(privacy.redact(text))
    assert gone not in got and f"[{kind}]" in got


def test_site_name_and_common_controls_stay_readable():
    assert privacy.flat(privacy.redact("打开 https://example.com/a/b")) == "打开 https://example.com[网址]"
    assert privacy.flat(privacy.redact("点「输入框（多行）」、点「发送」")) == "点「输入框（多行）」、点「发送」"


@pytest.mark.parametrize("text", ["让小程序别弹广告", "小时候的照片", "点击位置（300，400）", "总结一下", "打开老板键设置",
                                  "搜 iPhone 17 多少钱"])
def test_ordinary_words_are_left_alone(text):
    assert privacy.flat(privacy.redact(text)) == text


@pytest.mark.parametrize(("text", "said"), [
    ("给张伟说明天别来了，没成", "给[联系人]说[消息内容]"),
    ("回一下张伟，就说合同周五给他", "回一下[联系人]，就说[消息内容]"),
    ("告诉张伟他的快递到了", "告诉[联系人][消息内容]"),
    ("tell 张伟 I'll be late", "tell [联系人] [消息内容]"),
    ("给张伟发消息", "给[联系人]发消息"),
    ("打开「张伟-合同.docx」", "打开[内容]"),
])
def test_what_was_to_be_passed_on_goes_with_the_name(text, said):
    assert privacy.flat(privacy.redact(text, {"张伟": "联系人"})) == said


@pytest.mark.parametrize("text", ["把 6217 0000 1234 5678 901 这张卡绑一下", "用身份证 11010119900307 8515 买一张高铁票",
                                  "我在 31.23041, 121.47370，叫个车"])
def test_the_title_is_cut_after_masking_so_no_half_numbers_get_out(text):
    """先截再抹的话，截成半截的号码认不出来。"""
    r = issue_report.build(Failure(text, FAILED, "失败", version="v1"), Finds())
    assert sum(c.isdigit() for c in privacy.flat(r.title)) == 0


def test_steps_keep_the_words_the_goal_already_shows_and_go_out_as_a_list():
    f = Failure("给我手机装一个闲鱼", FAILED, "程序出了点意外", (("找「闲鱼」的安装包", True), ("装「闲鱼」", False)),
                log="TypeError：x\nautomation/a.py:3 go", version="v1")
    r = issue_report.build(f, Finds())
    assert privacy.flat(r.title) == "[程序出错] 给我手机装一个闲鱼：TypeError（a.go）"
    fields = {k: privacy.flat(v) for k, v in r.fields.items()}
    text = unquote(issue_report.link("a/b", privacy.flat(r.title), fields, "problem.md"))
    assert "1. 找「闲鱼」的安装包\n2. 装「闲鱼」（没成）" in text and "```\nTypeError：x\nautomation/a.py:3 go\n```" in text


def test_quoted_words_and_known_names_are_masked_everywhere():
    got = privacy.flat(privacy.redact("找到「周末徒步群」，张三丰和张三都在", {"张三": "联系人", "张三丰": "联系人"}))
    assert got == "找到[内容]，[联系人]和[联系人]都在"


def test_locked_kinds_never_reach_the_page_and_are_sealed_again_before_sending():
    secret = next(p for p in privacy.redact("密码：hunter2abc") if p.kind)
    assert secret.as_dict() == {"mask": "密钥", "locked": True}
    url = issue_report.link("a/b", "标题", {"note": "我的密码是 hunter2abc", "goal": "身份证 110101199003078515"}, "problem.md")
    assert "hunter2abc" not in url and "110101199003078515" not in url


def test_model_finds_names_and_only_words_really_in_the_text_count():
    got = privacy.find_private(Finds(("王建国", "姓名"), ("没出现过", "姓名"), ("发送", "其他"), ("公司楼下", "乱写")),
                               ["给王建国说我在公司楼下，点发送"])
    assert got == {"王建国": "姓名", "公司楼下": "其他"}


@pytest.mark.parametrize("llm", [None, Finds(raw="不是 JSON"), Finds(raw='{"items": "没有"}')])
def test_unchecked_words_are_masked_whole(llm):
    f = Failure("给王建国说我今晚不回家", FAILED, "王建国的聊天打不开", (("打开王建国的聊天", False),),
                log="KeyError\na/b.py:3 go", version="v1")
    r = issue_report.build(f, llm)
    said = json.dumps([privacy.flat(r.title), *(privacy.flat(p) for p in r.fields.values())], ensure_ascii=False)
    assert not r.checked and "王建国" not in said and "回家" not in said
    assert "打开" in said and "v1" in said and "b.py:3 go" in said and "KeyError（b.go）" in said


def test_report_has_a_fixed_shape():
    f = Failure("给王建国发消息", FAILED, "没找到输入框。换了三种办法", (("打开微信", True), ("点输入框", False)), 3,
                version="v1")
    r = issue_report.build(f, Finds(("王建国", "姓名")))
    assert privacy.flat(r.title) == "[操作没做成] 给[姓名]发消息：没找到输入框"
    assert [x["label"] for x in r.as_dict()["fields"]] == ["想做什么", "预期结果", "实际结果", "做到哪一步", "出现几次",
                                                          "环境"]
    assert privacy.flat(r.fields["steps"]) == "打开微信 → 点输入框（没成）"
    assert issue_report.kind_of(UNMET, "") == "做完但没办成"
    assert issue_report.kind_of(FAILED, "下一步该怎么做没想出来") == "想不出下一步"


@pytest.mark.parametrize("waiting", [False, True])
def test_link_is_short_enough_to_survive_sign_in(waiting):
    long = "字" * 900
    fields = dict.fromkeys(("goal", "result", "steps", "log", "note"), long)
    url = issue_report.link("a/b", long, fields, "problem.md", waiting, waiting)
    assert len(url) <= URL_MAX
    assert "template=problem.md" in url


def test_long_steps_keep_the_last_ones():
    url = issue_report.link("a/b", "t", {"steps": "甲" * 600 + "END", "log": "x"}, "problem.md")
    assert "END" in url


def test_a_report_keeps_chats_nicknames_and_accounts_and_masks_what_matters():
    said = "给老王说我今晚不回家，微信号是 lin_99，电话 13812345678，姓名：韩梅梅"
    r = issue_report.build(Failure(said, FAILED, "没成", version="v1"), Finds())
    got = privacy.flat(r.fields["goal"])
    assert got == "给老王说我今晚不回家，微信号是 lin_99，电话 [手机号]，姓名：[姓名]"


@pytest.mark.parametrize(("text", "kept"), [
    ("读 /Users/lisi/Documents/合同.pdf 失败", None),
    ("打开 https://example.com/u/9527?p=1", None),
    ("连不上 192.168.1.20:8080", None),
    ("打开 https://example.com/a?token=abc123&p=2", "打开 https://example.com/a?token=[密钥]&p=2"),
    ("连 https://lisi:hunter2@example.com/x", "连 https://lisi:[密钥]@example.com/x"),
])
def test_a_report_keeps_paths_and_links_but_not_the_secret_inside(text, kept):
    r = issue_report.build(Failure(text, FAILED, "没成", version="v1"), Finds())
    assert privacy.flat(r.fields["goal"]) == (kept or text)
    assert "hunter2" not in issue_report.link("a/b", "t", {"goal": text}, "problem.md")


def test_a_nickname_the_model_calls_a_real_name_stays():
    got = privacy.find_private(Finds(("老高", "姓名"), ("陈晓东", "姓名")), ["给老高买的药，收件人陈晓东"])
    assert got == {"陈晓东": "姓名"}
