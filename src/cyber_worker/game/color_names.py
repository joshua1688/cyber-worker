"""颜色叫什么，给模型看的。"""


def color_name(c):
    """颜色叫什么，给模型看的。"""
    r, g, b = [int(x) for x in c]
    mx, mn = max(r, g, b), min(r, g, b)
    if mx - mn < 30:
        return "白色" if mx > 200 else ("灰色" if mx > 70 else "黑色")
    if r > 200 and g > 180 and b < 120:
        return "黄色"
    if r >= mx and g < 120:
        return "红色"
    if r > 200 and 100 <= g < 180:
        return "橙色"
    if g >= mx:
        return "绿色"
    if b >= mx:
        return "紫色" if r > 120 else "蓝色"
    return "彩色"
