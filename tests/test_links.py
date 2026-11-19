from cyber_worker.engine import choice
from cyber_worker.engine.links import complete_links, find_links
from cyber_worker.engine.planner import only_input

PASTED = "bilibili.com/video/BV1jYYv6VEgs/?spm_id_from=333.337.search-card.all.click"


def test_pasted_link_without_scheme_counts_as_a_link():
    assert complete_links(PASTED) == "https://" + PASTED
    assert only_input(PASTED)
    assert choice.situation_of(PASTED) == choice.SITUATIONS["link"]


def test_fuzzy_links_get_https():
    assert complete_links("www.douyin.com") == "https://www.douyin.com"
    assert complete_links("//b23.tv/abc") == "https://b23.tv/abc"
    assert complete_links("example.com") == "https://example.com"  # 通用顶级域不带路径也认
    assert complete_links("localhost.dev:8080") == "https://localhost.dev:8080"


def test_link_ends_at_chinese_and_trailing_punctuation():
    assert complete_links("看下b23.tv/abc讲啥") == "看下https://b23.tv/abc 讲啥"
    assert complete_links("https://a.com/x讲啥") == "https://a.com/x 讲啥"
    assert find_links("链接（https://a.com/x）。")[0][2] == "https://a.com/x"
    assert find_links("see a.com/x.")[0][2] == "https://a.com/x"
    assert find_links("wiki a.com/f(b)")[0][2] == "https://a.com/f(b)"


def test_files_numbers_and_emails_untouched():
    for text in ("https://www.bilibili.com/video/BV1", "1.5倍速", "改一下 config.toml", "3.14", "发到 me@qq.com",
                 "~/Desktop/a.mp4", "main.py", "readme.md", "v1.2.3"):
        assert complete_links(text) == text
