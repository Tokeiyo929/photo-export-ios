"""在一批电脑暂存原片中按像素去重，再按月移动原始文件。"""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
import os
import re
import shutil

from pe_common import ensure_utf8_stdout, is_link, numbered, publish_file, sha256_file

IMAGES = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".avif"}
VIDEOS = {".mov", ".mp4", ".m4v"}
SIDECARS = {".aae", ".xmp"}


def source_assets(root: Path):
    def walk_error(error):
        raise error

    for folder, dirs, files in os.walk(root, onerror=walk_error):
        parent = Path(folder)
        dirs[:] = sorted(name for name in dirs if not name.startswith(".") and not is_link(parent / name))
        by_stem = defaultdict(list)
        for name in sorted(files):
            path = parent / name
            if not name.startswith(".") and path.suffix.lower() in IMAGES | VIDEOS | SIDECARS:
                if is_link(path) or not path.is_file():
                    raise OSError(f"源文件不是普通文件：{path}")
                by_stem[path.stem.casefold()].append(path)
        for paths in by_stem.values():
            stills = [p for p in paths if p.suffix.lower() in IMAGES]
            movies = [p for p in paths if p.suffix.lower() == ".mov"]
            standalone = [p for p in paths if p.suffix.lower() in {".mp4", ".m4v"}]
            extras = [p for p in paths if p.suffix.lower() in SIDECARS]
            if len(stills) == 1 and len(movies) <= 1 and len({p.suffix.lower() for p in extras}) == len(extras):
                yield stills[0], [*stills, *movies, *extras]
                for path in standalone:
                    yield None, [path]
            else:
                # 配对不明确时整组保留，避免删除任何可能属于原图的资源。
                active = [*stills, *movies, *standalone]
                if active:
                    yield None, paths


def image_details(path: Path):
    from PIL import Image, ImageOps
    with Image.open(path) as image:
        exif = image.getexif()
        capture = exif.get_ifd(34665).get(36867) or exif.get(306)
        if (getattr(image, "n_frames", 1) != 1 or image.info.get("bit_depth", 8) != 8
                or image.info.get("aux") or image.info.get("depth_images")
                or image.mode not in {"RGB", "RGBA", "L", "LA", "P", "1"}):
            return capture, None
        profile = sha256(image.info.get("icc_profile") or b"").digest()
        pixels = ImageOps.exif_transpose(image).convert("RGBA")
        return capture, (pixels.size, profile, sha256(pixels.tobytes()).digest())


def month_for(path: Path, capture, source: Path) -> str:
    # iPhone App 暂存区的日期已按原片元数据确定。
    year, day = path.parent.parent.name, path.parent.name
    if path.parent != source and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and day[:4] == year:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%Y_%m")
    if capture:
        try:
            return datetime.strptime(capture[:10], "%Y:%m:%d").strftime("%Y_%m")
        except (ValueError, TypeError):
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y_%m")


def plan(source: Path):
    from pillow_heif import register_heif_opener
    register_heif_opener()

    def inspect(asset):
        still, paths = asset
        capture, signature = None, None
        if still is not None:
            try:
                capture, signature = image_details(still)
            except (OSError, ValueError, SyntaxError, RuntimeError) as error:
                print(f"保留无法完成像素比对的原片：{still.relative_to(source)}（{error}）")
        month = month_for(still or paths[0], capture, source)
        return month, still, paths, signature

    with ThreadPoolExecutor(max_workers=4) as pool:
        inspected = list(pool.map(inspect, source_assets(source)))

    # 先处理完整 Live Photo，单独的静态副本才能让位给完整的一套。
    inspected.sort(key=lambda asset: (-len(asset[2]), str(asset[2][0]).casefold()))
    seen = defaultdict(list)
    keep, duplicate = [], []
    incomplete = 0
    for month, still, paths, signature in inspected:
        if signature is None:
            incomplete += still is not None or any(p.suffix.lower() in IMAGES for p in paths)
        else:
            companions = {p.suffix.lower(): p for p in paths if p != still}
            # 仅在静态像素相同后读取配套文件，避免为所有 MOV 预先计算哈希。
            for retained in seen[signature]:
                if all(ext in retained and sha256_file(path) == sha256_file(retained[ext])
                       for ext, path in companions.items()):
                    duplicate.extend(paths)
                    break
            else:
                seen[signature].append(companions)
                keep.append((month, paths))
            continue
        keep.append((month, paths))
    return keep, duplicate, incomplete


def targets_for(folder: Path, asset: list[Path], filenames):
    bases = [(path, folder / path.name) for path in asset]
    occupied_numbers = {0}
    for _, base in bases:
        pattern = re.compile(re.escape(base.stem) + r" \(([1-9]\d*)\)" + re.escape(base.suffix), re.IGNORECASE)
        for filename in filenames.get(base.suffix.casefold(), ()):
            if match := pattern.fullmatch(filename):
                occupied_numbers.add(int(match[1]))
    for number in sorted(occupied_numbers):
        candidates = [(source, numbered(base, number)) for source, base in bases]
        occupied = [(source, target) for source, target in candidates if target.exists() or is_link(target)]
        if occupied and all(not is_link(target) and target.is_file() and target.stat().st_size == source.stat().st_size
                            and sha256_file(target) == sha256_file(source) for source, target in occupied):
            return [target for _, target in candidates]
    number = 0
    while number in occupied_numbers and any(numbered(base, number).exists() or is_link(numbered(base, number))
                                             for _, base in bases):
        number += 1
    return [numbered(base, number) for _, base in bases]


def verified_copy(source: Path, target: Path):
    source_state = source.stat()
    expected = sha256_file(source)
    if not target.exists():
        with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as temporary:
            part = Path(temporary.name)
            try:
                with source.open("rb") as original:
                    shutil.copyfileobj(original, temporary, 1024 * 1024)
                temporary.close()
                shutil.copystat(source, part)
                if part.stat().st_size != source_state.st_size or sha256_file(part) != expected:
                    raise OSError(f"写入后校验失败：{target}")
                publish_file(part, target)
            finally:
                temporary.close()
                part.unlink(missing_ok=True)
    elif is_link(target) or sha256_file(target) != expected:
        raise OSError(f"目标同名文件内容不同：{target}")
    current = source.stat()
    if (current.st_size, current.st_mtime_ns) != (source_state.st_size, source_state.st_mtime_ns):
        raise OSError(f"源文件在移动期间发生变化：{source}")
    return source_state.st_size, source_state.st_mtime_ns


def apply(source: Path, destination: Path, keep, duplicate):
    if duplicate:
        from send2trash import send2trash
    destination.mkdir(parents=True, exist_ok=True)
    for month, _ in keep:
        folder = destination / month
        if folder.exists() and (is_link(folder) or not folder.is_dir()):
            raise OSError(f"目标月份路径不可用：{folder}")
    if duplicate:
        send2trash([str(path) for path in duplicate])
        if any(path.exists() for path in duplicate):
            raise OSError("有重复文件未成功移入回收站")
    month_files = {}
    for month, paths in keep:
        folder = destination / month
        folder.mkdir(exist_ok=True)
        if month not in month_files:
            index = defaultdict(set)
            for path in folder.iterdir():
                if path.stem.endswith(")"):
                    index[path.suffix.casefold()].add(path.name)
            month_files[month] = index
        index = month_files[month]
        targets = targets_for(folder, paths, index)
        # 整套文件都写入并验证后再移除源文件，失败重跑仍可按原文件名配对。
        originals = [(path, verified_copy(path, target)) for path, target in zip(paths, targets)]
        for path, expected in originals:
            current = path.stat()
            if is_link(path) or (current.st_size, current.st_mtime_ns) != expected:
                raise OSError(f"源文件在移除前发生变化：{path}")
        for path, _ in originals:
            path.unlink()
        for target in targets:
            if target.stem.endswith(")"):
                index[target.suffix.casefold()].add(target.name)
    if any(source_assets(source)):
        raise OSError("源目录仍有媒体文件，请检查是否有导出任务正在写入")


def inventory(source: Path):
    return {path: (state.st_size, state.st_mtime_ns)
            for _, paths in source_assets(source) for path in paths if (state := path.stat())}


def main():
    ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=r"E:\projects\PhotoExport", type=Path)
    parser.add_argument("--dest", default=r"F:\Photo", type=Path)
    parser.add_argument("--apply", action="store_true", help="执行归档；省略时只统计")
    args = parser.parse_args()
    try:
        source, dest = args.source.resolve(strict=True), args.dest.resolve()
        if not source.is_dir() or dest.is_relative_to(source) or source.is_relative_to(dest):
            raise ValueError("源目录与目标目录必须独立")
        before = inventory(source)
        keep, duplicate, incomplete = plan(source)
        retained_count = sum(len(paths) for _, paths in keep)
        print(f"源文件 {retained_count + len(duplicate)} 个，重复 {len(duplicate)} 个，归档 {retained_count} 个")
        if incomplete:
            print(f"另有 {incomplete} 项无法安全做完整像素比较，将保留原件")
        if args.apply and (keep or duplicate):
            if inventory(source) != before:
                raise RuntimeError("源目录在查重期间发生变化，请等导出结束后重新运行")
            apply(source, dest, keep, duplicate)
            print(f"归档完成：{dest}")
        return 0
    except (OSError, RuntimeError, ValueError, ImportError) as error:
        print(f"归档失败：{error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
