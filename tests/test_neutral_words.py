"""给人看的字用各个系统都说得通的说法：Mac、Windows 是同一套界面。"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent / "src" / "cyber_worker"
ONE_SYSTEM = re.compile(r"访达|程序坞|启动台|废纸篓|菜单栏|任务栏|资源管理器|开始菜单|控制面板|钥匙串|"
                        r"辅助功能|输入监控|完全磁盘|隐私与安全性")


def _strings(path: Path) -> list[str]:
    """程序里的字符串，不算说明文字。"""
    tree = ast.parse(path.read_text("utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and n.body and isinstance(n.body[0], ast.Expr)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def _page(path: Path) -> str:
    """网页里去掉注释剩下的。"""
    text = re.sub(r"/\*.*?\*/|<!--.*?-->", "", path.read_text("utf-8"), flags=re.S)
    return re.sub(r"(?m)(^|\s)//.*$", "", text)


def test_words_people_read_fit_every_system():
    found = [(p.name, m[0]) for p in ROOT.rglob("*.py") for s in _strings(p) for m in ONE_SYSTEM.finditer(s)]
    pages = [p for kind in ("*.js", "*.html", "*.swift") for p in ROOT.rglob(kind)]
    found += [(p.name, m[0]) for p in pages for m in ONE_SYSTEM.finditer(_page(p))]
    assert found == []
