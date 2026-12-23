"""拉取 iPhone App 容器中的照片和视频。"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime
import os
from pathlib import Path, PureWindowsPath
from dataclasses import dataclass, field
import re
import sys
from tempfile import NamedTemporaryFile

import pe_common
from pe_common import is_link, numbered, publish_file

DEFAULT_BUNDLE = "com.tokeiyo929.photoexport"
CACHE = Path(__file__).with_name(".resolved-app.txt")
SOURCES = (
    ("Documents/导入", "."),
    ("Documents/Inbox", "Inbox"),
    ("Library/Application Support/PhotoExport/photos", "photos"),
    ("Documents/photos", "photos"),
)
CHUNK_SIZE = 4 * 1024 * 1024
WIN_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(name: str) -> str:
    cleaned = WIN_ILLEGAL.sub("_", name).rstrip(" .") or "_"
    return "_" + cleaned if PureWindowsPath(cleaned).is_reserved() else cleaned


def local_names(names):
    """名字转义后仍保持一对一，并预留原本合法的名字。"""
    used = set()
    names = sorted(names, key=lambda name: (safe_name(name) != name, name.casefold(), name))
    for name in names:
        path = Path(safe_name(name))
        number = 0
        while numbered(path, number).name.casefold() in used:
            number += 1
        local = numbered(path, number).name
        used.add(local.casefold())
        yield name, local


def file_target(base: Path, size: int, modified: datetime) -> tuple[Path, bool]:
    number = 0
    while True:
        path = numbered(base, number)
        if is_link(path):
            raise OSError(f"本地路径是符号链接：{path}")
        if not path.exists():
            return path, False
        if path.is_file():
            state = path.stat()
            # FAT 文件系统的时间精度不同，保留一秒以内的舍入余量。
            if state.st_size == size and abs(state.st_mtime - modified.timestamp()) < 1:
                return path, True
        number += 1


async def download(house, remote: str, target: Path, size: int, modified: datetime) -> None:
    """流式写入同目录临时文件，核对长度后才公布正式文件名。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as temporary:
        part = Path(temporary.name)
        try:
            handle = await house.fopen(remote)
            try:
                remaining = size
                while remaining:
                    chunk = await house.fread(handle, min(remaining, CHUNK_SIZE))
                    if not chunk or len(chunk) > remaining:
                        raise OSError(f"设备文件长度与目录记录不一致：{remote}")
                    temporary.write(chunk)
                    remaining -= len(chunk)
            finally:
                with suppress(Exception):
                    await house.fclose(handle)
            temporary.close()
            stamp = modified.timestamp()
            os.utime(part, (stamp, stamp))
            publish_file(part, target)
        finally:
            temporary.close()
            part.unlink(missing_ok=True)


@dataclass
class PullStats:
    copied: int = 0
    skipped: int = 0
    bytes: int = 0
    counted: set[str] = field(default_factory=set)


async def pull_tree(house, remote_dir: str, local_dir: Path, names, stats: PullStats) -> None:
    if is_link(local_dir) or (local_dir.exists() and not local_dir.is_dir()):
        raise OSError(f"本地目录不可用：{local_dir}")
    for name, local in local_names(name for name in names if not name.startswith(".")):
        remote = f"{remote_dir}/{name}"
        path = local_dir / local
        entry = await house.stat(remote)
        kind = entry["st_ifmt"]
        if kind == "S_IFDIR":
            await pull_tree(house, remote, path, await house.listdir(remote), stats)
        elif kind == "S_IFREG":
            size, modified = entry["st_size"], entry["st_mtime"]
            target, exists = file_target(path, size, modified)
            if exists:
                if remote not in stats.counted:
                    stats.skipped += 1
                    stats.counted.add(remote)
                continue
            await download(house, remote, target, size, modified)
            stats.counted.add(remote)
            stats.copied += 1
            stats.bytes += size
            pe_common.log(f"  ↓ {remote} → {target.name}（{pe_common.bytes_str(size)}）")
        else:
            pe_common.log(f"  跳过非普通文件：{remote}（{kind}）")

@asynccontextmanager
async def device_session(udid):
    from pymobiledevice3.lockdown import create_using_usbmux
    lockdown = await create_using_usbmux(serial=udid)
    try:
        yield lockdown
    finally:
        with suppress(Exception):
            await lockdown.close()


async def list_devices() -> int:
    from pymobiledevice3 import usbmux
    devices = await usbmux.list_devices()
    if not devices:
        pe_common.log("未发现设备。请连接数据线、解锁手机并信任电脑。Windows 需要 Apple 设备或 iTunes 驱动。")
        return 1
    for device in devices:
        try:
            async with device_session(device.serial) as lockdown:
                info = lockdown.short_info
                pe_common.log(f"serial={device.serial}  名称={info.get('DeviceName', '?')}  系统={info.get('ProductVersion', '?')}")
        except Exception as error:
            pe_common.log(f"serial={device.serial}  读取设备信息失败：{error}")
    return 0


async def resolve_bundle(udid, requested: str) -> str:
    from pymobiledevice3.services.installation_proxy import InstallationProxyService
    if requested != DEFAULT_BUNDLE:
        return requested
    try:
        cached = CACHE.read_text(encoding="utf-8").strip()
    except OSError:
        cached = ""
    for attempt in range(3):
        try:
            async with device_session(udid) as lockdown:
                service = InstallationProxyService(lockdown)
                try:
                    installed = await service.get_apps()
                finally:
                    with suppress(Exception):
                        await service.close()
            break
        except Exception as error:
            if cached.startswith(requested + "."):
                pe_common.log(f"读取已安装 App 失败，尝试上次的 App ID：{cached}")
                return cached
            if attempt == 2:
                pe_common.log(f"读取已安装 App 失败，尝试默认 App ID：{error}")
                return requested
            await asyncio.sleep(2)
    if requested in installed:
        return requested
    matches = sorted(bundle for bundle in installed if bundle.startswith(requested + "."))
    if len(matches) != 1:
        raise RuntimeError(f"需要用 --app 指定已安装 App 的完整 ID（候选：{', '.join(matches) or '无'}）")
    with suppress(OSError):
        CACHE.write_text(matches[0] + "\n", encoding="utf-8")
    return matches[0]


def short_afc_error(error: Exception) -> str:
    text = str(error)
    marker = "(AFC status "
    return text[text.index(marker)+1:] if marker in text else text[:300]


def is_transient_error(error: Exception) -> bool:
    if isinstance(error, (ConnectionError, TimeoutError, EOFError)):
        return True
    if isinstance(error, OSError):
        return False
    return any(word in str(error).lower() for word in ("connection", "terminated", "closed", "reset", "timed out", "timeout", "eof", "afc status internal_error"))


async def amain(args: argparse.Namespace) -> int:
    from pymobiledevice3.services.afc import AfcError, AfcException
    from pymobiledevice3.services.house_arrest import HouseArrestService
    dest = args.dest.resolve()
    pe_common.log(f"电脑拉取目录：{dest}")
    bundle = await resolve_bundle(args.udid, args.app)
    pe_common.log(f"读取 iPhone 文件容器：{bundle}")
    pending = list(SOURCES)
    failed = []
    stats = PullStats()
    for attempt in range(3):
        try:
            async with device_session(args.udid) as lockdown:
                house = await HouseArrestService.create(lockdown, bundle, documents_only=False)
                try:
                    while pending:
                        remote, local = pending[0]
                        try:
                            names = await house.listdir(remote)
                        except AfcException as error:
                            if error.status != AfcError.OBJECT_NOT_FOUND:
                                raise
                            pending.pop(0)
                            continue
                        try:
                            await pull_tree(house, remote, dest / local, names, stats)
                        except Exception as error:
                            if is_transient_error(error):
                                raise
                            pe_common.log(f"{remote} 拉取失败：{short_afc_error(error)}")
                            failed.append(remote)
                        pending.pop(0)
                finally:
                    with suppress(Exception):
                        await house.close()
            break
        except Exception as error:
            if not is_transient_error(error) or attempt == 2:
                if bundle != args.app and not is_transient_error(error):
                    with suppress(OSError):
                        CACHE.unlink(missing_ok=True)
                raise
            pe_common.log(f"连接中断，重新打开通道继续：{short_afc_error(error)}")
            await asyncio.sleep(2)
    if failed:
        pe_common.log(f"以下来源未完整拉取：{'、'.join(failed)}")
        return 2
    pe_common.log(f"完成：本轮新拉 {stats.copied} 个 · 已存在 {stats.skipped} 个 · 新拉 {pe_common.bytes_str(stats.bytes)} → {dest}")
    return 0


def main() -> int:
    pe_common.ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="通过数据线拉取 iPhone 导出的照片")
    parser.add_argument("--list", action="store_true", help="列出已连接设备")
    parser.add_argument("--udid", help="使用指定设备")
    parser.add_argument("--app", default=DEFAULT_BUNDLE, help="指定重签名后的完整 App ID")
    parser.add_argument("--dest", type=Path, default=pe_common.DEFAULT_PULL_DIR,
                        help="电脑拉取目录（默认：%(default)s）")
    args = parser.parse_args()
    try:
        return asyncio.run(list_devices() if args.list else amain(args))
    except KeyboardInterrupt:
        pe_common.log("已中断。重新执行同一条命令可跳过此前拉完的文件。")
        return 130
    except ImportError as error:
        pe_common.log(f"缺少拉取依赖：{error}。请安装 pc/requirements.txt。")
    except Exception as error:
        pe_common.log(f"拉取失败：{error}。请检查数据线和手机解锁状态，再用 --list 确认设备。")
    return 2


if __name__ == "__main__":
    sys.exit(main())
