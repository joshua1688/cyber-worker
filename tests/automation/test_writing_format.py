"""写富文本时点格式按钮：看不出变化不等于没点上；自己的浏览器不用在画面外垫一下。"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent import click_notes


def test_a_format_button_while_writing_counts_as_pressed():
    assert click_notes.writing(SimpleNamespace(still_writing=lambda: True))
    assert not click_notes.writing(SimpleNamespace(still_writing=lambda: False))
    assert not click_notes.writing(SimpleNamespace())


def test_only_other_programs_need_the_primer():
    pytest.importorskip("Quartz")
    from cyber_worker.automation.io.mac.app_input import InputMixin
    from cyber_worker.automation.io.mac.web import OWN_BROWSER

    needs = InputMixin._needs_primer
    assert not needs(SimpleNamespace(_now={"bundle": OWN_BROWSER}))
    assert needs(SimpleNamespace(_now={"bundle": "com.google.Chrome"}))


def test_the_browser_page_takes_the_first_click():
    swift = Path("src/cyber_worker/studio/cover/browser.swift").read_text("utf-8")
    assert "acceptsFirstMouse" in swift and "let web = PageView(" in swift
