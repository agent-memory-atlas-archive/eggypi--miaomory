"""钩子的薄入口：把插件里的 lib/ 加进路径，交给 miaomory_claude.hooks。任何情况下都以退出码 0 退出。"""
import os
import sys

try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
    from miaomory_claude.hooks import main
    code = main(sys.argv[1:])
except BaseException:
    code = 0
sys.exit(0)
