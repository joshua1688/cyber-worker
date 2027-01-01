"""系统权限给用户看的叫法和怎么打开：各个系统叫法不同，这里用都说得通的，和桌面应用「权限」页（cover/desktop/app.js）一致。"""

CONTROL = "键鼠控制"
SCREEN = "屏幕录制"
FILES = "文件访问"


def how_to_open(name: str, then: str = "再试一次") -> str:
    return f"到赛博打工人窗口的「权限」里打开「{name}」，{then}"
