"""按玩法机制分的模板（genre template）+ 一个共用的价值函数（value function）+ 通用搜索。

业界说法：General Video Game AI（GVGAI）/ General Game Playing。每个模板只提供动作空间（action space）
和前向模型（forward model），打分全部走 value.py，同一组权重。
"""
