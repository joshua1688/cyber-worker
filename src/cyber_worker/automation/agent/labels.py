"""列画面时写在控件名字前后的标记。只放常量，不引用别的模块：谁都能用。"""

TOGGLE_ON, TOGGLE_OFF = "（已选）", "（没选）"  # 勾选框的状态写在字后面，步骤名和比较时不算
SELECTED_MARK = "（选中）"  # 一排、一列里现在选中的那个
FOLDED, UNFOLDED = "（收着的，点开才看得到里面）", "（展开着）"  # 折叠的一段、菜单按钮
DROPDOWN = "下拉框"  # 列画面时写在下拉框前面
STATES = "(?:" + "|".join((TOGGLE_ON, TOGGLE_OFF, SELECTED_MARK, FOLDED, UNFOLDED)) + ")+$"  # 写在最后的状态（正则）
