"""MCP 服务的薄入口：把插件里的 lib/ 加进路径，交给 miaomory_claude.mcp_server。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
from miaomory_claude.mcp_server import main  # noqa: E402

sys.exit(main())
