# -*- coding: utf-8 -*-
"""pull.py（极简版）：手机「导入」文件夹 → 电脑。数据线 usbmuxd/house_arrest 整容器直拉，
不依赖手机 App 配合（不用开 App，没有清单/账本/index.txt/传送带）。

来源目录（整树镜像到 --dest，同大小文件自动跳过，可反复重跑续传）：
  Documents/导入                     → dest 根（主通道：文件 App → 我的 iPhone/照片无损导出/导入）
  Documents/Inbox                    → dest/Inbox/（分享扩展的系统落点）
  Library/…/PhotoExport/photos       → dest/photos/（旧版 App 暂存区里还没拉走的照片，一次性救援）

依赖：
  pip install pymobiledevice3
Windows 驱动：装 iTunes 或「Apple 设备」App（提供 usbmuxd/Apple Mobile Device Service）。

用法：
  python pc/pull.py --list
  python pc/pull.py --dest E:\\projects\\PhotoExport
  python pc/pull.py --dest E:\\projects\\PhotoExport --wifi   # WiFi 直传（App 内置局域网服务）
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import pe_common  # noqa: E402

DEFAULT_BUNDLE = "com.tokeiyo929.photoexport"

# App 内部文件区前缀（v3+ 布局）：暂存区 photos/ 的救援来源
APP_SUPPORT = "Library/Application Support/PhotoExport"

# 上次解析成功的完整 bundle id 缓存（与脚本同目录）：枚举服务再抽风也能续命
CACHE_NAME = ".resolved-app.txt"


def cache_path() -> Path:
    return Path(__file__).resolve().parent / CACHE_NAME


def read_cache() -> str:
    try:
        return cache_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def write_cache(bundle: str) -> None:
    try:
        cache_path().write_text(bundle + "\n", encoding="utf-8")
    except OSError:
        pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="数据线拉取 App 导出的原片并校验哈希")
    parser.add_argument("--list", action="store_true", help="列出已连接设备")
    parser.add_argument("--udid", help="设备 serial（多台时用 --list 查看）")
    parser.add_argument("--wifi", nargs="?", const="discover", metavar="URL",
                        help="WiFi 直传：不带值=Bonjour 自动搜索同一网络里的手机 App（推荐）；"
                             "也可手填 App 首页显示的地址（如 http://192.168.1.5:8765）。"
                             "台式机没网卡时：手机开个人热点+数据线连电脑，用 App 列出的 172.20.10.x 地址")
    parser.add_argument("--app", default=DEFAULT_BUNDLE, help=f"App bundle id（默认 {DEFAULT_BUNDLE}）")
    parser.add_argument("--dest", help="拉取目标目录")
    parser.add_argument("--zip", action="store_true", help="校验通过后打仅存储 ZIP")
    parser.add_argument("--fast-resume", action="store_true",
                        help="续跑时同大小文件不重算哈希（快，但少一道证明）")
    parser.add_argument("--compare-orphans", action="store_true",
                        help="（已废弃，忽略。极简版拉全部来源）")
    return parser.parse_args()


async def list_devices() -> int:
    try:
        from pymobiledevice3 import usbmux
        from pymobiledevice3.lockdown import create_using_usbmux
    except ImportError:
        pe_common.log("缺少依赖：pip install pymobiledevice3")
        return 2
    devices = await usbmux.list_devices()  # v11+ 全线 async API
    if not devices:
        pe_common.log("未发现设备：插数据线、解锁手机、信任电脑；Windows 需装 iTunes/Apple 设备 App 的驱动。")
        return 1
    for device in devices:
        try:
            lockdown = await create_using_usbmux(serial=device.serial)
            info = lockdown.short_info
            pe_common.log(f"serial={device.serial}  名称={info.get('DeviceName', '?')}  "
                          f"系统={info.get('ProductVersion', '?')}  型号={info.get('ProductType', '?')}")
            await lockdown.close()
        except Exception as error:  # 设备可能锁着配对
            pe_common.log(f"serial={device.serial}  （读取信息失败：{error}）")
    return 0


# MARK: WiFi 直传模式（App 内置局域网 HTTP 服务）。
# 背景：iOS 27 上数据线 AFC 通道对本 App 服务了错误的容器视图（按名读永远
# OBJECT_NOT_FOUND）；WiFi 拉取（LocalSend 同款模式）是可靠通道。台式机没无线
# 网卡时走「手机个人热点 + 数据线」的 USB 网卡（172.20.10.x），一根线全搞定。


def _http_get(url: str, timeout: int = 30) -> bytes:
    import urllib.request
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return response.read()
        except Exception as error:  # 连接抖动重试（与 AFC 同样待遇）
            last_error = error
            if attempt < 2:
                time.sleep(1.5)
    assert last_error is not None
    raise last_error


def _http_download(url: str, target: Path, timeout: int = 60) -> bool:
    """流式下载到 <target>.part 再原子改名：中断不产生半截假文件。
    有遗留 .part 就带 Range 头续传（成熟文件服务器 GCDWebServer 同款）；
    服务器回 200 不认 Range 就整个重下。返回是否发生了续传。"""
    import shutil
    import urllib.error
    import urllib.request
    part = target.with_name(target.name + ".part")
    resumed = False
    for attempt in range(2):
        headers: dict[str, str] = {}
        resumed = attempt == 0 and part.exists() and part.stat().st_size > 0
        if resumed:
            headers["Range"] = f"bytes={part.stat().st_size}-"
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if status == 206 and resumed:
                    with open(part, "ab") as handle:  # 从断点接着写
                        shutil.copyfileobj(response, handle, length=1024 * 1024)
                else:
                    resumed = False
                    with open(part, "wb") as handle:  # 服务器不支持 Range，从头来
                        shutil.copyfileobj(response, handle, length=1024 * 1024)
            break
        except urllib.error.HTTPError as error:
            if error.code == 416 and attempt == 0 and part.exists():
                part.unlink()  # 断点越界（服务器端文件变了）→ 清掉重来
                continue
            raise
    part.replace(target)
    return resumed


def _wifi_discover(timeout_seconds: float = 10.0) -> str:
    """Bonjour 自动发现 App 的 WiFi 服务（_photoexport._tcp.），返回 base URL。
    成熟工具（LocalSend/GCDWebServer）同款思路：手机广播，电脑浏览，免手打 IP。
    找到一台→直接用；多台/零台→打日志提示手打地址。"""
    import socket
    import time
    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError:
        pe_common.log("自动发现缺依赖：pip install zeroconf（或手打 --wifi http://IP:8765）")
        return ""
    found: dict[str, str] = {}

    class _Listener:
        def add_service(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=3000)
            if info and info.addresses:
                ip = socket.inet_ntoa(info.addresses[0])
                found[name] = f"http://{ip}:{info.port}"

        def update_service(self, *args):
            pass

        def remove_service(self, *args):
            pass

    pe_common.log(f"正在自动搜索同一网络里的手机 App（Bonjour _photoexport._tcp.，最多 {int(timeout_seconds)} 秒）…")
    zc = Zeroconf()
    try:
        ServiceBrowser(zc, "_photoexport._tcp.", _Listener())
        deadline = time.time() + timeout_seconds
        while time.time() < deadline and not found:
            time.sleep(0.3)
        time.sleep(1.0)  # 再攒一秒，多台手机时能凑齐
    finally:
        zc.close()
    if not found:
        pe_common.log("没搜到。检查：①App 首页已点「开启 WiFi 传图」②手机和电脑同一网络"
                      "（部分路由器隔离组播，那就手打 --wifi http://IP:8765）")
        return ""
    if len(found) > 1:
        pe_common.log("搜到多台，请手打对应地址：")
        for name, url in sorted(found.items()):
            pe_common.log(f"  {name} -> {url}")
        return ""
    url = next(iter(found.values()))
    pe_common.log(f"已发现手机：{url}")
    return url


def index_by_basename(rows) -> dict:
    """清单行按文件名（basename）索引；同名多行（跨年份重名/实况视频对）保留全部。"""
    index: dict[str, list] = {}
    for r in rows:
        index.setdefault(Path(r.relative_path).name, []).append(r)
    return index


def compare_baseline_rows(listing_kind: str, rows, report: list) -> list:
    """原图对照的哈希基线行。manifest 模式用手机端哈希；
    index 模式（v4 无手机端基线）用本次拉取现算留档的哈希（PASS/SKIP-VERIFIED 行）。"""
    if listing_kind == "manifest":
        return pe_common.last_wins(rows)
    return [pe_common.ManifestRow(relative_path=r["relative_path"], sha256=r["actual_sha256"])
            for r in report if r["result"] in ("PASS", "SKIP-VERIFIED")]


def short_afc_error(error: Exception) -> str:
    """AFC 错误缩写：抽出「(AFC status XXX)」段；其余错误保留完整文本——
    本地 OSError 的 WinError 码在前、出事路径在后，砍哪头都丢关键信息。"""
    text = str(error)
    marker = "(AFC status "
    if marker in text:
        return text[text.index(marker) + 1:].rstrip(")")
    return text if len(text) <= 300 else text[:300] + "…"


# Windows 文件名禁用字符（iOS 容器里合法，落盘必炸：App 时间戳名 21:27:58 里的冒号）
WIN_ILLEGAL = re.compile(r'[\\/:*?"<>|]')


def safe_name(name: str) -> str:
    """手机文件名 → 本地合法名：禁用字符换 _、去结尾的点/空格。手机端原名不动。"""
    cleaned = WIN_ILLEGAL.sub("_", name).rstrip(" .")
    return cleaned or "_"


def is_transient_error(error: Exception) -> bool:
    """通道类错误才值得重开连接重试；本地文件系统错误（WinError/权限）重试无效。"""
    text = str(error).lower()
    return any(k in text for k in ("terminated", "connection", "closed", "reset",
                                   "timed out", "timeout", "eof", "afc status"))


def wifi_pull(args: argparse.Namespace) -> int:
    base = (args.wifi or "").strip()
    if not base or base.lower() in ("discover", "auto"):
        base = _wifi_discover()
        if not base:
            return 2
    base = base.rstrip("/")
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    pe_common.log(f"WiFi 直传：{base}")

    # 1) 清单
    try:
        manifest_bytes = _http_get(base + "/manifest.csv")
    except Exception as error:
        pe_common.log(f"拉取 manifest.csv 失败：{error}")
        pe_common.log("确认：①App 首页已点「开启 WiFi 传图」②地址与 App 显示一致 ③手机和电脑同一网络"
                      "（台式机可用手机个人热点+数据线的 172.20.10.x 地址）")
        return 2
    rows, malformed = pe_common.parse_manifest_bytes(manifest_bytes)
    # 清单落盘到 --dest：无损证明链的根（verify.py 复验、查某张照片的哈希都靠它）
    (dest / pe_common.MANIFEST_NAME).write_bytes(manifest_bytes)
    expected = pe_common.pullable_rows(rows)
    pulled_note = ""
    if any(r.status == "PULLED" for r in pe_common.last_wins(rows)):
        pulled_note = "（PULLED 的已拉取清理，跳过）"
    pe_common.log(f"清单：待拉取 {len(expected)} 个文件{pulled_note}"
                  + (f"，损坏行 {malformed}" if malformed else ""))

    # 2) 诊断日志顺带拉回（不参与校验）：App 收缩后日志归 logs/，兼容旧版根目录
    for diag in ("logs/export-log.txt", "logs/export-log.old.txt",
                 "export-log.txt", "export-log.old.txt"):
        try:
            data = _http_get(base + "/" + diag)
        except Exception:
            continue
        target = dest / f"device-{diag}"
        target.write_bytes(data)
        pe_common.log(f"已拉回诊断日志：{target}（{pe_common.bytes_str(len(data))}）")

    # 3) 逐文件拉取 + 校验（续跑语义与数据线模式一致）
    report: list[dict] = []
    summary = pe_common.VerifySummary()
    done = 0
    for row in expected:
        done += 1
        rel = row.relative_path
        target = pe_common.local_path(dest, rel)
        prefix = f"[{done}/{len(expected)}]"
        # 续跑：本地已有且大小一致（--fast-resume 直接认；默认再验哈希）
        if target.exists() and target.stat().st_size == row.size:
            if args.fast_resume:
                summary.skipped_verified += 1
                summary.total_bytes += row.size
                report.append(pe_common._report_row(rel, row.sha256, "(fast-resume)", row.size,
                                                    "SKIP-VERIFIED", "同大小，未重算哈希"))
                pe_common.log(f"{prefix} SKIP  {rel}")
                continue
            if pe_common.sha256_file(target) == row.sha256:
                summary.skipped_verified += 1
                summary.total_bytes += row.size
                report.append(pe_common._report_row(rel, row.sha256, row.sha256, row.size,
                                                    "SKIP-VERIFIED", "已存在且哈希一致"))
                pe_common.log(f"{prefix} SKIP  {rel}")
                continue
        url = base + "/file/" + urllib.parse.quote(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            resumed = _http_download(url, target)
        except Exception as error:
            summary.failed += 1
            report.append(pe_common._report_row(rel, row.sha256, "", 0, "ERROR", f"WiFi 拉取失败：{error}"))
            pe_common.log(f"{prefix} ERROR {rel} —— {error}")
            continue
        actual_sha = pe_common.sha256_file(target)
        actual_size = target.stat().st_size
        if actual_size != row.size or actual_sha != row.sha256:
            summary.failed += 1
            report.append(pe_common._report_row(rel, row.sha256, actual_sha, actual_size, "FAIL",
                                                "拉取后哈希不一致"))
            pe_common.log(f"{prefix} FAIL  {rel}")
        else:
            summary.passed += 1
            summary.total_bytes += actual_size
            report.append(pe_common._report_row(rel, row.sha256, actual_sha, actual_size, "PASS",
                                                "断点续传" if resumed else ""))
            pe_common.log(f"{prefix} PASS  {rel}  ({pe_common.bytes_str(actual_size)})"
                          + ("  [续传]" if resumed else ""))

    # 4) 报告与总结
    report_path = pe_common.default_report_path(dest)
    pe_common.write_report(report, report_path)
    pe_common.log(f"报告：{report_path}")
    pe_common.log(f"结果：PASS {summary.passed} · 已验证跳过 {summary.skipped_verified} · "
                  f"FAIL {summary.failed} · 总量 {pe_common.bytes_str(summary.total_bytes)}")

    # 5) 护甲 ZIP
    if args.zip:
        if summary.failed:
            pe_common.log("有 FAIL 项，跳过打包（先解决失败再 --zip）。")
        else:
            zip_path = dest.parent / f"照片导出-{pe_common.stamp()}.zip"
            count, zipped = pe_common.make_store_zip(dest, zip_path)
            pe_common.log(f"仅存储 ZIP：{zip_path}（{count} 个文件，{pe_common.bytes_str(zipped)}，字节未动）")
    return 0 if summary.ok else 1



async def amain(args: argparse.Namespace) -> int:
    """极简拉取：house_arrest 整容器视图里「列目录 + 按名下载」，不需要 App 配合。

    背景（2026-12 砍 v4 传送带）：旧流程要 App 写 index.txt 当枚举替代，路径推导
    一处错（VendContainer 根当 Documents 根用）就全线 OBJECT_NOT_FOUND，排查链过长。
    iOS 27 真机实测：整容器视图下 listdir 可用（Documents 能列出 ['logs','photos','导入']），
    按名读是 v1-v3 时代就验证过的老路——所以直接逛目录拉文件，清单/账本全砍。
    """
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.house_arrest import HouseArrestService
    from pymobiledevice3.services.installation_proxy import InstallationProxyService

    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)

    pe_common.log(f"连接设备（{args.udid or '第一台'}）…")
    lockdown = await create_using_usbmux(serial=args.udid)
    pe_common.log(f"已连接：{lockdown.short_info.get('DeviceName', '?')} "
                  f"iOS {lockdown.short_info.get('ProductVersion', '?')}")
    pe_common.log("枚举已装 App（解析重签后缀，个别系统这步要几秒）…")

    # 解析实际 bundle id：Sideloadly 免签重签会在原 id 后追加团队后缀
    # （如 com.tokeiyo929.photoexport.FBTKZ8C6QB），先精确匹配再前缀匹配。
    # 枚举连接常被系统掐断（Connection was terminated abruptly）：
    # 每次尝试新建独立 lockdown 会话（被掐过的旧会话可能已坏），共 5 次、间隔 2s；
    # 全失败则退回上次解析成功的缓存 id（.resolved-app.txt，与脚本同目录）。
    bundle = args.app
    installed = None
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            enum_lockdown = await create_using_usbmux(serial=args.udid)
            try:
                installed = await InstallationProxyService(enum_lockdown).get_apps()
            finally:
                await enum_lockdown.close()
            break
        except Exception as error:
            last_error = error
            if attempt < 4:
                await asyncio.sleep(2)
    if installed is None:
        cached = read_cache()
        if cached:
            pe_common.log(f"枚举已装 App 失败（重试 5 次均失败），改用上次解析成功的缓存 App id：{cached}")
            pe_common.log(f"（枚举错误：{last_error}）")
            bundle = cached
        else:
            pe_common.log(f"枚举已装 App 失败（重试 5 次均失败，按原名尝试）：{last_error}")
    elif bundle not in installed:
        candidates = sorted(b for b in installed
                            if b == args.app or b.startswith(args.app + "."))
        if len(candidates) == 1:
            bundle = candidates[0]
            pe_common.log(f"App 已重签名，实际 bundle id：{bundle}")
        elif len(candidates) > 1:
            pe_common.log("找到多个匹配的 App，请用 --app 指定其一：")
            for b in candidates:
                pe_common.log(f"  {b}")
            return 2
    if installed is not None and bundle != args.app:
        write_cache(bundle)

    pe_common.log(f"打开 App 沙盒（house_arrest，整容器视图）：{bundle}")
    try:
        house = await HouseArrestService.create(lockdown, bundle, documents_only=False)
    except Exception:
        if bundle != args.app:
            # 缓存的后缀可能已过期（换签名团队重装后缀会变）：清掉让下次重新枚举
            cache_path().unlink(missing_ok=True)
            pe_common.log(f"用 {bundle} 打不开沙盒，已清缓存（重跑本命令会重新枚举）。")
        raise

    # 三个来源目录，整树镜像到 dest：
    #   Documents/导入 = 主通道（文件 App 存进来，文件 App 里看得见）
    #   Documents/Inbox = 分享扩展的系统落点
    #   App Support/photos = 旧版暂存区残留（v4 传送带时代搬进去的照片，一次性救援）
    sources = [
        ("Documents/导入", dest),
        ("Documents/Inbox", dest / "Inbox"),
        (APP_SUPPORT + "/photos", dest / "photos"),
    ]

    async def pull_tree(afc_dir: str, local_dir: Path) -> tuple[int, int, int]:
        """递归下载一棵 AFC 目录树。返回 (新拉文件数, 同大小跳过数, 新拉字节)。"""
        n_new = n_skip = n_bytes = 0
        for name in await house.listdir(afc_dir):
            if name.startswith("."):
                continue
            afc_path = f"{afc_dir}/{name}"
            safe = safe_name(name)
            local_path = local_dir / safe
            if safe != name:
                pe_common.log(f"  改名避开 Windows 禁用字符：{name} → {safe}")
            if await house.isdir(afc_path):
                sub_new, sub_skip, sub_bytes = await pull_tree(afc_path, local_path)
                n_new += sub_new
                n_skip += sub_skip
                n_bytes += sub_bytes
            else:
                if local_path.exists():
                    try:
                        size = (await house.stat(afc_path)).get("st_size", 0)
                        if size and local_path.stat().st_size == size:
                            n_skip += 1
                            continue
                    except Exception:
                        pass  # 拿不到大小就整文件重拉：宁可重复，不可遗漏
                local_path.parent.mkdir(parents=True, exist_ok=True)
                # 传完整文件路径而非目录：pull 收到目录时会用 AFC 原名拼本地名，
                # 把上面的 safe_name 改名整个绕过去（冒号文件名当场炸 Windows）。
                await house.pull(afc_path, str(local_path))  # 流式落盘，不整文件吃内存
                size = local_path.stat().st_size
                n_new += 1
                n_bytes += size
                pe_common.log(f"  ↓ {afc_path}（{pe_common.bytes_str(size)}）")
        return n_new, n_skip, n_bytes

    total_new = total_skip = total_bytes = 0
    failed_sources: list[str] = []
    for afc_root, local_root in sources:
        try:
            for attempt in range(3):
                try:
                    n_new, n_skip, n_bytes = await pull_tree(afc_root, local_root)
                    break
                except Exception as error:
                    err = short_afc_error(error)
                    if ("OBJECT_NOT_FOUND" in err or not is_transient_error(error)
                            or attempt == 2):
                        raise
                    # 通道瞬断（锁屏/USB 抖动/iOS 掐连接，Connection was terminated
                    # abruptly 一类）：重开独立 lockdown+house_arrest 会话再试。
                    # 已传完的文件下一轮按同大小跳过，天然续传。
                    pe_common.log(f"{afc_root}：连接中断（{err}），重开通道重试（第 {attempt + 1} 次）…")
                    await asyncio.sleep(2)
                    for closer in (house, lockdown):
                        try:
                            await closer.close()
                        except Exception:
                            pass
                    lockdown = await create_using_usbmux(serial=args.udid)
                    house = await HouseArrestService.create(lockdown, bundle, documents_only=False)
        except Exception as error:
            err = short_afc_error(error)
            if "OBJECT_NOT_FOUND" in err:
                pe_common.log(f"{afc_root}：不存在（没有这类文件，跳过）")
                continue
            if is_transient_error(error):
                pe_common.log(f"{afc_root}：读取失败 → {err}（重开通道重试 2 次仍失败）")
                pe_common.log("  若每次都在进度 0%/0.0 字节即断：手机在锁屏（元数据能读，受保护文件读不了）"
                              "——解锁手机并保持亮屏，重跑即可。")
            else:
                pe_common.log(f"{afc_root}：拉取失败 → {err}")
                pe_common.log("  （非通道问题，重试无效；文件名/权限类本地错误把本行整段反馈）")
            failed_sources.append(afc_root)
            continue
        if n_new or n_skip:
            pe_common.log(f"{afc_root} → {local_root}：新拉 {n_new} 个 · 同大小跳过 {n_skip} 个")
        total_new += n_new
        total_skip += n_skip
        total_bytes += n_bytes

    if failed_sources:
        pe_common.log(f"未完成：{'、'.join(failed_sources)}（重试后仍失败，原因见上方逐项报错）。")
        pe_common.log("保持手机解锁亮屏（自动锁屏会掐断连接），直接重跑即可续传；"
                      "半截文件会自动重传覆盖，不会误当成拉完。")
        return 2
    if total_new == 0 and total_skip == 0:
        pe_common.log("手机上没有要拉的新文件（导入/Inbox/暂存区都没有可拉的新东西）。")
        pe_common.log("操作：相册选片 → 分享 → 存储到文件 → 我的 iPhone/照片无损导出/导入，然后重跑本命令。")
        return 0
    pe_common.log(f"完成：新拉 {total_new} 个 · 已拉过跳过 {total_skip} 个 · "
                  f"共 {pe_common.bytes_str(total_bytes)} → {dest}")
    return 0


def main() -> int:
    pe_common.ensure_utf8_stdout()
    args = parse_args()
    if args.list:
        return asyncio.run(list_devices())
    if not args.dest:
        pe_common.log("需要 --dest 目标目录（或用 --list 先看设备）。")
        return 2
    if args.wifi is not None:  # 空串也算 WiFi 模式（拉取.bat 回车=自动发现）
        return wifi_pull(args)
    try:
        return asyncio.run(amain(args))
    except KeyboardInterrupt:
        pe_common.log("\n已中断。重跑同一命令会续跑（同大小文件自动跳过）。")
        return 130
    except Exception as error:
        pe_common.log(f"失败：{error}")
        pe_common.log("排查：①数据线已连且信任了电脑 ②装了 iTunes/Apple 设备驱动 ③试 --list 看设备")
        return 2


if __name__ == "__main__":
    sys.exit(main())
