"""Operating-system primitives shared by both host adapters."""
import os
import subprocess
import shutil
import tempfile
from pathlib import Path
from contextlib import contextmanager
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
        except PermissionError:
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
                           stderr=subprocess.DEVNULL, timeout=15, creationflags=CREATE_NO_WINDOW)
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
            if not IS_WIN or i == tries - 1:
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
            spawn_detached(command_prefix(override_cmd) + [path])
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



@contextmanager
def atomic_text(path):
    """Write a private sibling and publish it only after a successful close."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".miaomory-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yield stream
        replace_retry(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def windows_binary(name, override=None):
    """Resolve native installs and the executable shipped inside npm packages."""
    direct = Path(override).expanduser() if override else None
    if direct and direct.suffix.lower() not in (".ps1", ".bat", ".cmd"):
        return str(direct) if direct.is_file() else None
    native = shutil.which(name + ".exe")
    if not direct and native:
        return native
    shim = direct or shutil.which(name + ".cmd")
    local = Path.home() / ".local" / "bin" / (name + ".exe")
    if not direct and local.is_file():
        return str(local)
    roots = [Path(shim).parent] if shim else []
    if not direct and os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "npm")
    for root in roots:
        if name == "claude":
            candidate = root / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
            if candidate.is_file():
                return str(candidate)
        else:
            package = root / "node_modules/@openai/codex/node_modules/@openai"
            for candidate in package.glob("codex-win32-*/vendor/*/bin/codex.exe"):
                if candidate.is_file():
                    return str(candidate)
    return None


def command_prefix(path):
    """Use Python explicitly for script overrides on Windows."""
    if IS_WIN:
        if Path(path).suffix.lower() == ".py":
            return [sys.executable, "-X", "utf8", path]
        if not Path(path).suffix and os.path.isfile(path):
            with open(path, "rb") as stream:
                first = stream.readline(128)
            if first.startswith(b"#!") and b"python" in first:
                return [sys.executable, "-X", "utf8", path]
    return [path]
