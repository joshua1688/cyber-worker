"""网站 → 可注册域名（bilibili.com）→ 网站类型。类型表只放常见网站；认不出的是「其他」，以后可以让用户改、让模型补。"""

from __future__ import annotations

from urllib.parse import urlsplit

SITE_KINDS = ("视频", "社交", "问答社区", "资讯", "购物", "搜索", "音乐", "地图出行", "工具办公", "开发", "其他")

_SECOND = {"com", "net", "org", "gov", "edu", "co", "ac", "or", "ne", "go"}  # com.cn、co.uk 这类二级后缀

KNOWN = {
    "视频": ("bilibili.com", "biliapi.net", "hdslb.com", "bilivideo.com", "bilivideo.cn", "douyin.com", "douyinvod.com",
             "iesdouyin.com", "kuaishou.com", "ixigua.com", "youku.com", "iqiyi.com", "v.qq.com",
             "mgtv.com", "youtube.com", "googlevideo.com", "ytimg.com", "vimeo.com", "twitch.tv", "huya.com",
             "douyu.com", "tiktok.com", "acfun.cn", "mountaintoys.cn"),
    "社交": ("weibo.com", "weibo.cn", "sinaimg.cn", "xiaohongshu.com", "xhscdn.com", "twitter.com", "x.com",
             "twimg.com", "facebook.com", "instagram.com", "threads.net", "reddit.com", "redd.it", "qzone.qq.com",
             "douban.com", "tieba.baidu.com", "mastodon.social", "bsky.app", "linkedin.com"),
    "问答社区": ("zhihu.com", "zhimg.com", "quora.com", "stackoverflow.com", "stackexchange.com", "v2ex.com",
                 "ycombinator.com", "hupu.com", "nga.cn", "tildes.net", "lobste.rs"),
    "资讯": ("toutiao.com", "163.com", "sina.com.cn", "sohu.com", "ifeng.com", "thepaper.cn", "36kr.com", "huxiu.com",
             "bbc.com", "bbc.co.uk", "cnn.com", "nytimes.com", "reuters.com", "theguardian.com", "people.com.cn",
             "xinhuanet.com"),
    "购物": ("taobao.com", "tmall.com", "jd.com", "pinduoduo.com", "yangkeduo.com", "alicdn.com", "amazon.com",
             "ebay.com", "dianping.com", "meituan.com", "xianyu.com", "goofish.com", "vip.com"),
    "搜索": ("baidu.com", "google.com", "bing.com", "so.com", "sogou.com", "duckduckgo.com", "search.brave.com"),
    "音乐": ("music.163.com", "y.qq.com", "kugou.com", "kuwo.cn", "spotify.com", "music.apple.com"),
    "地图出行": ("amap.com", "map.baidu.com", "ctrip.com", "12306.cn", "didiglobal.com"),
    "工具办公": ("feishu.cn", "larksuite.com", "dingtalk.com", "notion.so", "docs.qq.com", "kdocs.cn", "yuque.com",
                 "office.com", "live.com", "outlook.com"),
    "开发": ("github.com", "githubusercontent.com", "gitlab.com", "gitee.com", "npmjs.com", "pypi.org", "csdn.net",
             "juejin.cn", "cnblogs.com", "segmentfault.com", "huggingface.co"),
}


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def site_of(host: str) -> str:
    """可注册域名：www.bilibili.com → bilibili.com，a.b.com.cn → b.com.cn；IP 和 localhost 原样。"""
    host = host.lower().strip(".")
    labels = host.split(".")
    if len(labels) <= 2 or host.replace(".", "").isdigit() or ":" in host:
        return host
    if labels[-2] in _SECOND and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def kind_of_site(host: str) -> str:
    """最长的那个对上的算（music.163.com 是音乐，不是 163.com 的资讯）。"""
    host = host.lower()
    hits = [(len(name), kind) for kind, names in KNOWN.items() for name in names
            if host == name or host.endswith("." + name)]
    return max(hits)[1] if hits else "其他"
