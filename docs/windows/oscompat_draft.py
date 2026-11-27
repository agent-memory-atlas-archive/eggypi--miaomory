"""跨平台的系统操作（Windows 移植草稿，2026-11-24）。

用法：移植时把本文件放到 src/miaomory/oscompat.py，两个适配层（hosts/codex/miaomory_codex、hosts/claude/miaomory_claude）
里直接用 fcntl、os.kill(pid, 0)、start_new_session、os.killpg、signal.alarm、open/xdg-open 的地方，换成这里的函数。
docs/WINDOWS_PORT.md 第 4 节逐处列了要换的位置。

状态：POSIX 分支在 macOS 上跑过（见文件末尾的自测）；Windows 分支只检查过语法，必须在 Windows 上实测。
只用标准库，兼容 Python 3.9。
"""
import os
import subprocess
import sys
import threading
import time

IS_WIN = os.name == "nt"

# ---------------------------------------------------------------- 文件锁（全机只有一个后台进程靠它）
# 两个适配层必须用同一种锁：Windows 上 Codex 版和 Claude Code 版都换成这里的实现，才互相认得。
if IS_WIN:
    import msvcrt

    def try_lock(fd: int) -> bool:
        """对已打开的锁文件加非阻塞排他锁。拿到返回 True。进程退出或句柄关闭时系统自动释放。"""
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # 锁第 0 个字节；超过文件末尾也能锁
            return True
        except OSError:
            return False

    def unlock(fd: int):
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
else:
    import fcntl

    def try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def unlock(fd: int):
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def lock_wait(fd: int, wait: float, step: float = 0.03) -> bool:
    """最多等 wait 秒拿锁（分片协议用）。"""
    t0 = time.time()
    while True:
        if try_lock(fd):
            return True
        if time.time() - t0 > wait:
            return False
        time.sleep(step)


def lock_held(path: str) -> bool:
    """别的进程是不是正占着这把锁（worker_running 用）。试着锁一下马上放掉。"""
    if not os.path.exists(path):
        return False
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        if try_lock(fd):
            unlock(fd)
            return False
        return True
    finally:
        os.close(fd)


# ---------------------------------------------------------------- 进程还在不在
# 千万别在 Windows 上用 os.kill(pid, 0)：Windows 的 os.kill 对 0 号信号会直接结束那个进程。
def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # 拒绝访问：进程在，只是不让看
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 启动子进程
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def spawn_detached(args, *, env=None, cwd=None, out=None):
    """拉起一个和钩子完全分离的后台进程：钩子退出、宿主关掉会话，它都继续跑；不弹黑窗口。

    Windows：宿主可能把钩子放在一个「关掉就全杀」的作业对象里，所以先试 BREAKAWAY，不让脱离就退回不带它的。
    """
    common = dict(stdin=subprocess.DEVNULL, stdout=out or subprocess.DEVNULL, stderr=out or subprocess.DEVNULL,
                  env=env, cwd=cwd, close_fds=True)
    if IS_WIN:
        base = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(args, creationflags=base | CREATE_BREAKAWAY_FROM_JOB, **common)
        except OSError:
            return subprocess.Popen(args, creationflags=base, **common)
    return subprocess.Popen(args, start_new_session=True, **common)


def child_group_kwargs() -> dict:
    """调 codex exec / claude -p 时用：让子进程自成一组，超时能连它的子孙一起结束；Windows 上不弹窗口。"""
    if IS_WIN:
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def kill_tree(p: subprocess.Popen):
    """超时时结束子进程和它拉起的所有子孙。"""
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)
        else:
            import signal
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        p.kill()
    except Exception:
        pass


# ---------------------------------------------------------------- 钩子自限时间
def exit_after(seconds: float):
    """到点直接退出码 0 结束本进程（钩子不能拖住宿主）。POSIX 用 SIGALRM，Windows 用一个守护线程。"""
    if not IS_WIN:
        import signal
        try:
            signal.signal(signal.SIGALRM, lambda *a: os._exit(0))
            signal.alarm(int(seconds))
            return
        except Exception:
            pass
    t = threading.Timer(seconds, lambda: os._exit(0))
    t.daemon = True
    t.start()


# ---------------------------------------------------------------- 编码
def utf8_stdio():
    """钩子和 MCP 服务的第一件事：标准输入输出都按 UTF-8。中文 Windows 默认是 GBK，不改就会读乱宿主给的中文、写不出中文。
    更省事的做法是启动命令里加 `-X utf8`，两者都做也没关系。"""
    for s in (sys.stdin, sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# ---------------------------------------------------------------- 文件和路径
def replace_retry(src: str, dst: str, tries: int = 40, wait: float = 0.05):
    """os.replace 的 Windows 版：目标文件正被别的进程打开时会报 PermissionError，稍等再试。"""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def under(path: str, root: str) -> bool:
    """path 是否就是 root 或在它下面。Windows 不分大小写，盘符和斜杠也要统一。"""
    try:
        a = os.path.normcase(os.path.realpath(path or ""))
        b = os.path.normcase(os.path.realpath(root))
        return a == b or a.startswith(b.rstrip(os.sep) + os.sep)
    except Exception:
        return False


def open_folder(path: str, override_cmd: str = "") -> bool:
    """在访达 / 资源管理器 / 文件管理器里打开文件夹。测试里用 override_cmd（MIAOMORY_OPEN_CMD）换成只记录参数的命令。"""
    try:
        if override_cmd:
            spawn_detached([override_cmd, path])
        elif IS_WIN:
            os.startfile(path)  # noqa: 只有 Windows 有
        elif sys.platform == "darwin":
            spawn_detached(["open", path])
        else:
            spawn_detached(["xdg-open", path])
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 后台调用的环境变量白名单
# 两个适配层的 child_env() 现在只放了 HOME、PATH 这些 POSIX 的。Windows 上少了下面这些，codex、claude、node 会启动失败
# 或找不到登录。Windows 的环境变量名不分大小写，Python 里 os.environ 的键是大写的。
WIN_ENV_KEEP = {
    "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
    "TEMP", "TMP", "PATHEXT", "COMSPEC", "USERNAME", "USERDOMAIN", "COMPUTERNAME", "OS", "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
}


def platform_env_keep() -> set:
    return WIN_ENV_KEEP if IS_WIN else set()


if __name__ == "__main__":  # 自测：python3 docs/windows/oscompat_draft.py
    import tempfile
    d = tempfile.mkdtemp()
    lp = os.path.join(d, "worker.lock")
    fd = os.open(lp, os.O_RDWR | os.O_CREAT, 0o600)
    assert try_lock(fd)
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {os.path.dirname(os.path.abspath(__file__))!r}); "
                        f"import oscompat_draft as c; print(c.lock_held({lp!r}))"], capture_output=True, text=True)
    assert r.stdout.strip() == "True", r.stdout + r.stderr  # 另一个进程看得出锁被占着
    unlock(fd)
    os.close(fd)
    assert not lock_held(lp)
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **child_group_kwargs())
    assert pid_alive(p.pid)
    kill_tree(p)
    p.wait(timeout=10)
    assert not pid_alive(p.pid)
    assert under(os.path.join(d, "a", "b"), d) and not under(d + "x", d)
    src = os.path.join(d, "x.tmp")
    open(src, "w").close()
    replace_retry(src, os.path.join(d, "x"))
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {os.path.dirname(os.path.abspath(__file__))!r}); "
                        "import oscompat_draft as c, time; c.exit_after(1); time.sleep(5); print('没有按时退出')"],
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and "没有按时退出" not in r.stdout
    print("oscompat_draft 自测通过（当前平台：%s）" % ("Windows" if IS_WIN else sys.platform))
