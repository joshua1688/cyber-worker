"""助手的浏览器：网站临时造的文件框，选文件拖几秒也不能被回收（回收了选好的文件就丢了）。"""
from pathlib import Path


def test_every_tab_keeps_the_file_input_alive():
    swift = Path("src/cyber_worker/studio/cover/browser.swift").read_text("utf-8")
    tab = swift[swift.index("func newTab("):]
    assert "source: KEEP_FILE_INPUT" in tab[:tab.index("let web = PageView(")]


def test_smart_punctuation_is_off_before_the_first_page():
    """开着时网页自己插的「<!-- … -->」会变成「—>」，上传占位就换不成图。"""
    swift = Path("src/cyber_worker/studio/cover/browser.swift").read_text("utf-8")
    assert swift.index('"WebAutomaticDashSubstitutionEnabled"') < swift.index("let browser = Browser()")
