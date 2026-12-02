from __future__ import annotations

import logging
import subprocess
import sys

LOGGER = logging.getLogger(__name__)
_SHUTDOWN_COMMENT = "Bilibili 直播掉宝助手：所有任务已完成，即将关机"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(args: list[str]) -> bool:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        LOGGER.warning("执行系统命令失败 %s: %s", args[0], exc)
        return False
    if completed.returncode != 0:
        LOGGER.warning(
            "系统命令返回 %s: %s",
            completed.returncode,
            (completed.stderr or completed.stdout or "").strip(),
        )
        return False
    return True


def schedule_shutdown(delay_seconds: int) -> bool:
    """Schedule an OS shutdown; only Windows is supported."""
    if sys.platform != "win32":
        LOGGER.warning("自动关机仅支持 Windows，当前系统: %s", sys.platform)
        return False
    delay = max(0, int(delay_seconds))
    return _run(["shutdown", "/s", "/t", str(delay), "/c", _SHUTDOWN_COMMENT])


def cancel_shutdown() -> bool:
    """Cancel a pending shutdown scheduled by schedule_shutdown()."""
    if sys.platform != "win32":
        return False
    return _run(["shutdown", "/a"])
