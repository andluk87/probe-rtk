"""Compatibility launcher for pre-clone3 Linux kernels with older Docker."""

import ctypes
import errno
import os
import re
import sys
import threading


def deny_clone3():
    # Stack an additional deny rule. Existing Docker restrictions still apply.
    # ENOSYS is the standard response on kernels predating clone3 (Linux 5.3).
    lib = ctypes.CDLL("libseccomp.so.2")
    ctx_type = ctypes.c_void_p
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctx_type
    lib.seccomp_release.argtypes = [ctx_type]
    lib.seccomp_release.restype = None
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [
        ctx_type,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    lib.seccomp_load.argtypes = [ctx_type]
    number = lib.seccomp_syscall_resolve_name(b"clone3")
    if number < 0:
        raise RuntimeError("libseccomp внутри образа не знает clone3")
    ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW in the extra layer only
    if not ctx:
        raise RuntimeError("Ошибка инициализации libseccomp")
    try:
        rc = lib.seccomp_rule_add(ctx, 0x00050000 | errno.ENOSYS, number, 0)
        if not rc:
            rc = lib.seccomp_load(ctx)
        if rc:
            raise OSError(-rc, os.strerror(-rc))
    finally:
        lib.seccomp_release(ctx)


def check_thread():
    worker = threading.Thread()
    worker.start()
    worker.join()


def check():
    import agent  # Check the same imports as production before testing threads.

    try:
        check_thread()
    except RuntimeError as exc:
        kernel = re.match(r"(\d+)\.(\d+)", os.uname().release)
        if (
            not kernel
            or tuple(map(int, kernel.groups())) >= (5, 3)
            or str(exc) != "can't start new thread"
        ):
            raise
        print(
            "Поток не запустился. Проверка совместимости с ядром " + os.uname().release,
            file=sys.stderr,
        )
        deny_clone3()
        check_thread()
        return "legacy"
    return "native"


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        print(check())
    else:
        deny_clone3()
        check_thread()
        print("Совместимость со старым ядром включена", flush=True)
        os.execv(sys.executable, [sys.executable, "-u", "/app/agent.py"])
