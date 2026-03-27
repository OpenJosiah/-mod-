# -*- coding: utf-8 -*-
"""
功能：
将主文件夹、副文件夹及其子文件夹的所有uasset文件另存为Json。
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor, as_completed

# ===== 必填路径 =====
EXE   = Path(r"D:\Program Files (x86)\Microsoft Visual Studio\works\UAssetDumpJson\UAssetDumpJson\UAssetDumpJson\bin\Release\net8.0\UAssetDumpJson.exe")
USMAP = Path(r"D:\Unreal_tools\Mappings.usmap")

# ===== 是否调用 usmap（总开关）=====
USE_USMAP = False

# ===== 收集目标（统一入口）=====
# 在这里同时填“目录”和“单个 .uasset 文件”都行；可混填、可多项
TARGETS = [
    #Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_1\Wandering_Sword\Content\JH\Skills"),

    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_1\Wandering_Sword\Content\JH\Tables"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_2\Wandering_Sword\Content\JH\Tables"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ_And_FuLong\Wandering_Sword\Content\JH\Tables"),

    #Path(r"D:\Unreal_tools\original_files\Wandering_Sword\Content\JH\Core"),
    #Path(r"D:\Unreal_tools\original_files\Wandering_Sword\Content\JH\Skills"),
    #Path(r"D:\Unreal_tools\original_files\Wandering_Sword\Content\JH\Tables"),

    #Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_1\Wandering_Sword\Content\JH\Skills\JH_N_NuoYi"),
]

# ===== 跳过策略与并行 =====
SKIP_POLICY = "exists"   # "exists": 跳过已有json | "mtime": uasset/uexp 新于 json 时重跑 | "none": 全部重跑
MAX_WORKERS = 8
ONLY_WITH_UEXP = True  # True 仅处理存在 .uexp 的 .uasset；False 时单独 .uasset 也处理

WRITE_ERROR_LOG = False
ERROR_LOG_PATH = Path.cwd() / f"uasset2json_errors_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

# 临时 usmap 目录（并发时为每个任务准备独立文件，避免锁 usmap）
TEMP_DIR = Path(tempfile.gettempdir()) / "uasset_usmap_cache"
TEMP_DIR.mkdir(parents=True, exist_ok=True)


def run_utf8(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", check=False)
    except UnicodeDecodeError:
        p = subprocess.run(cmd, capture_output=True)
        p.stdout = p.stdout.decode("utf-8", "replace")
        p.stderr = p.stderr.decode("utf-8", "replace")
        return p


def make_task_usmap(base_usmap: Path) -> Path:
    """为当前任务准备独立的 usmap：优先硬链接，失败则复制。"""
    dst = TEMP_DIR / f"Mappings_{uuid4().hex}.usmap"
    try:
        os.link(base_usmap, dst)
    except OSError:
        shutil.copy2(base_usmap, dst)
    return dst


def need_process(uasset: Path) -> (bool, str):
    """按 SKIP_POLICY 判定是否处理。"""
    json_path = uasset.with_suffix(".json")
    if SKIP_POLICY == "none":
        return True, ""
    if not json_path.exists():
        return True, ""
    if SKIP_POLICY == "exists":
        return False, f"SKIP exists: {json_path}"
    if SKIP_POLICY == "mtime":
        src_m = uasset.stat().st_mtime
        ue = uasset.with_suffix(".uexp")
        if ue.exists():
            src_m = max(src_m, ue.stat().st_mtime)
        return (src_m > json_path.stat().st_mtime, "SKIP up-to-date: " + str(json_path))
    return True, ""


def try_convert(uasset: Path, use_usmap: bool, local_usmap: Path | None) -> tuple[bool, str, str]:
    """执行一次转换；返回 (ok, brief, detail)。"""
    cmd = [str(EXE), str(uasset)]
    if use_usmap and local_usmap is not None:
        cmd += ["--usmap", str(local_usmap)]
    proc = run_utf8(cmd)
    json_path = uasset.with_suffix(".json")
    ok = (proc.returncode == 0) and json_path.exists()
    if ok:
        return True, f"OK ({'usmap' if use_usmap else 'no-usmap'}): {uasset}", ""
    else:
        detail = [f"ERR ({'usmap' if use_usmap else 'no-usmap'}): {uasset} (code={proc.returncode})"]
        if proc.stdout:
            detail += ["--- STDOUT ---", proc.stdout.strip()]
        if proc.stderr:
            detail += ["--- STDERR ---", proc.stderr.strip()]
        return False, f"ERR ({'usmap' if use_usmap else 'no-usmap'}): {uasset}", "\n".join(detail)


def convert_one(uasset: Path):
    """根据 USE_USMAP 开关决定是否带 usmap；若开启则先带 usmap，失败再回退无 usmap。"""
    need, why = need_process(uasset)
    if not need:
        return True, why, ""

    if ONLY_WITH_UEXP and not uasset.with_suffix(".uexp").exists():
        return True, f"SKIP no .uexp: {uasset}", ""

    if not uasset.exists():
        return False, f"ERR: not found {uasset}", f"ERR: {uasset} (not found)"

    # --- 不使用 usmap：直接裸跑一次 ---
    if not USE_USMAP:
        ok2, brief2, detail2 = try_convert(uasset, use_usmap=False, local_usmap=None)
        if ok2:
            return True, brief2, ""
        else:
            return False, brief2, detail2

    # --- 使用 usmap：优先带 usmap，失败再回退 ---
    local_usmap = None
    if USMAP.exists():
        try:
            local_usmap = make_task_usmap(USMAP)
        except Exception:
            local_usmap = None

    try:
        if local_usmap is not None:
            ok, brief, detail = try_convert(uasset, use_usmap=True, local_usmap=local_usmap)
            if ok:
                return True, brief, ""
            first_fail_detail = detail
        else:
            first_fail_detail = "WARN: usmap missing or failed to prepare; skip first attempt."

        # 回退：不带 usmap 再试一次
        ok2, brief2, detail2 = try_convert(uasset, use_usmap=False, local_usmap=None)
        if ok2:
            return True, brief2, ""
        else:
            merged = []
            if first_fail_detail:
                merged.append(first_fail_detail)
            merged.append(detail2)
            return False, brief2, "\n\n---- FALLBACK MERGE ----\n\n".join(merged)
    finally:
        try:
            if local_usmap and local_usmap.exists():
                local_usmap.unlink()
        except Exception:
            pass


def iter_uassets_from_target(target: Path) -> set[Path]:
    """
    target 可为：
      - 目录：递归收集 *.uasset
      - 文件：仅当为 .uasset（或无后缀但同名 .uasset 存在）时收集
    """
    files: set[Path] = set()
    try:
        p = Path(target)

        # 目录：递归找 .uasset
        if p.exists() and p.is_dir():
            files |= {q.resolve() for q in p.rglob("*.uasset")}
            return files

        # 文件：允许省略后缀的“完整无后缀路径”
        cand_list = []
        if p.suffix.lower() == ".uasset":
            cand_list.append(p)
        else:
            cand_list.append(p)  # 可能是“完整无后缀路径”
            cand_list.append(p.with_suffix(".uasset"))

        for c in cand_list:
            if c.suffix.lower() == ".uasset" and c.exists() and c.is_file():
                files.add(c.resolve())
                break
    except Exception:
        pass
    return files


def collect_files() -> list[Path]:
    """从 TARGETS 统一收集 .uasset，去重并排序。"""
    files: set[Path] = set()
    for t in TARGETS:
        files |= iter_uassets_from_target(Path(t))
    return sorted(files)


def main():
    # 基本检查
    missing = []
    if not EXE.exists():
        missing.append(f"转换器不存在: {EXE}")
    if missing:
        print("初始化失败：\n" + "\n".join(missing))
        return

    files = collect_files()
    total = len(files)
    if total == 0:
        print("没有发现 .uasset 文件。")
        return

    workers = (total if MAX_WORKERS in (None, 0) else MAX_WORKERS)

    successes = failures = 0
    skipped_info = []
    error_details = []
    error_files = []  # 收集失败的 uasset 路径
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(convert_one, f): f for f in files}
        for fut in as_completed(futures):
            ok, brief, detail = fut.result()
            if brief.startswith("SKIP"):
                skipped_info.append(brief)
                continue
            if ok:
                successes += 1
            else:
                failures += 1
                error_details.append(detail)
                error_files.append(futures[fut])

    skipped = len(skipped_info)
    print(f"完成：成功 {successes} / 失败 {failures} / 跳过 {skipped} / 共 {total}")
    if skipped:
        print("跳过（最多10条）：")
        for s in skipped_info[:10]:
            print("  " + s)
    if failures:
        print("失败（最多10条）：")
        for d in error_details[:10]:
            print("  " + d.splitlines()[0])

        # 显式打印失败文件路径（最多10条）
        print("错误文件（最多10条）：")
        for p in error_files[:10]:
            print("  " + str(p))

        if WRITE_ERROR_LOG:
            ERROR_LOG_PATH.write_text("\n\n====\n\n".join(error_details), encoding="utf-8")
            print(f"失败详情日志：{ERROR_LOG_PATH}")


if __name__ == "__main__":
    main()
