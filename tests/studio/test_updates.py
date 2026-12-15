import urllib.error

import pytest

from cyber_worker.studio import updates


def test_newer_compares_numbers():
    assert updates.newer("v0.2.0", "0.1.9")
    assert updates.newer("0.10.0", "0.9.3")
    assert not updates.newer("0.1.0", "0.1.0")


def test_latest_reads_the_github_release():
    got = {"tag_name": "v0.2.0", "html_url": "https://github.com/x/releases/tag/v0.2.0",
           "body": "## 改了什么\n- 助手能打**麻将**了\n- 设置页更短\n",
           "assets": [{"name": "app-0.2.0.exe", "browser_download_url": "w"},
                      {"name": "app-0.2.0.dmg", "browser_download_url": "m"}]}
    r = updates.latest("0.1.0", fetch=lambda _u: got)
    assert r.version == "0.2.0" and r.notes == ["助手能打麻将了", "设置页更短"]
    assert updates.asset_for(got["assets"], "darwin") == "m" and updates.asset_for(got["assets"], "win32") == "w"
    assert updates.latest("0.2.0", fetch=lambda _u: got) is None


def test_no_release_yet_is_up_to_date_and_offline_says_so():
    def none(_u):
        raise urllib.error.HTTPError("u", 404, "nf", {}, None)

    def off(_u):
        raise OSError("down")
    assert updates.latest("0.1.0", fetch=none) is None
    with pytest.raises(updates.UpdateUnavailable):
        updates.latest("0.1.0", fetch=off)
