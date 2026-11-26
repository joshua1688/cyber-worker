from cyber_worker.engine import passages

PAGE = "\n".join(["网站导航 首页 关于 联系我们"] * 10 + ["SQLite 3.54.1 于 2026-10-16 发布，修复了查询优化器的一个问题。"]
                 + ["版权所有 隐私政策 使用条款 友情链接"] * 10 + ["下载页提供 Windows、macOS 和 Linux 的预编译包。"] * 3)


def test_short_pages_are_handed_back_whole():
    assert passages.pick("很短的正文", "任何东西") == ("很短的正文", 0)


def test_only_the_parts_about_what_we_look_for_come_back_in_page_order():
    got, n = passages.pick(PAGE, "SQLite 最新版本 发布日期", budget=200)
    assert n >= 1 and "3.54.1" in got and "网站导航" not in got and len(got) <= 200
    both, _ = passages.pick(PAGE * 3, "SQLite 发布 下载 预编译包", budget=400)
    assert both.index("3.54.1") < both.index("预编译包")  # 按原文先后


def test_chunks_cut_long_lines_at_sentence_ends():
    parts = passages.chunks("一句话。" * 300, size=100)
    assert all(len(p) <= 160 for p in parts) and parts[0].endswith("。")
