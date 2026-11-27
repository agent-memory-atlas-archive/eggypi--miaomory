"""评测里跑出成绩的记忆代码，原样搬来。

newmem.py、newmem_opt.py 和评测代码里的同名文件相比，只改了模块导入的写法
（`import llm` → `from . import llm` 等），测试 tests/unit/test_vendored.py 逐行核对这一点。
llm.py 不是评测里的那个：它只保留 chat_json 和 extract_json 的行为，把请求转给宿主提供的 BackgroundModel。
"""
