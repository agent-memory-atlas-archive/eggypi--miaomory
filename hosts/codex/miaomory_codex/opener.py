"""在访达（或 Linux 的文件管理器）里打开记忆文件夹的根目录，让用户直接看到、管理所有记忆 Markdown 文件。"""
import os
from miaomory.oscompat import open_folder

from . import settings

GUIDE = ("里面有：MEMORY.md 是长期索引卡；USER.md 是用户资料；memory/daily/ 是每天的流水和记忆条目；"
         "memory/people/、groups/、orgs/、projects/ 是人物、群组、组织、项目页；dreams/ 是每晚复盘和整体理解；"
         "workspace/memory/forget/ 是忘掉的内容的存档。")


def memory_root() -> str:
    return os.path.join(settings.home(), "memory")


def open_memory_folder(engine=None):
    """返回 (是否打开了, 路径)。测试里用 MIAOMORY_OPEN_CMD 换成一个只记录参数的命令。"""
    eng = engine or settings.engine()
    eng.init_home()
    root = memory_root()
    return open_folder(root, os.environ.get(f"{settings.ENV}_OPEN_CMD")), root
