# -*- coding: utf-8 -*-
"""
功能：
删除给定根目录及其子文件夹的 .bak 和 .json 文件（以及可选的 .uasset / .uexp 文件）。
"""

import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# ===== 需要处理的所有根目录（不再区分主/副） =====
ROOT_DIRS: list[Path] = [
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_1\Wandering_Sword\Content\JH\Skills"),

    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_1\Wandering_Sword\Content\JH\Tables"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_2\Wandering_Sword\Content\JH\Maps"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_2\Wandering_Sword\Content\JH\Tables"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ_And_FuLong\Wandering_Sword\Content\JH\Maps"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ_And_FuLong\Wandering_Sword\Content\JH\Skills"),
    Path(r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ_And_FuLong\Wandering_Sword\Content\JH\Tables"),
]

# 始终删除 .bak；是否删除 .json
DELETE_JSON = True
# 是否删除 .uasset 与 .uexp 文件
DELETE_UASSET_AND_UEXP = False

# 可选：演练模式（不真正删除）
DRY_RUN = False

# 并行删除
PARALLEL_ENABLED = True                # True 并行；False 顺序
MAX_WORKERS = min(8, (os.cpu_count() or 4) * 2)  # 并发上限（可按机器调）

def should_delete(p: Path) -> bool:
    """是否需要删除该文件：.bak 一律删除；.json 取决于 DELETE_JSON；.uasset/.uexp 取决于 DELETE_UASSET_AND_UEXP。"""
    try:
        if not p.is_file():
            return False
        ext = p.suffix.casefold()
        if ext == ".bak":
            return True
        if ext == ".json":
            return DELETE_JSON
        if ext in (".uasset", ".uexp"):
            return DELETE_UASSET_AND_UEXP
        return False
    except Exception:
        return False

def iter_files_recursive(root: Path):
    """递归产出 root 下的所有文件路径。"""
    for p in root.rglob("*"):
        if p.is_file():
            yield p

def collect_targets() -> list[Path]:
    """汇总 ROOT_DIRS 中所有需删除的文件（去重）。"""
    # 校验 & 归一化
    roots: list[Path] = []
    for d in ROOT_DIRS:
        d = Path(d)
        if not d.exists() or not d.is_dir():
            raise FileNotFoundError(f"路径不存在或不是文件夹：{d}")
        roots.append(d)

    seen: set[Path] = set()
    candidates: list[Path] = []
    for root in roots:
        for p in iter_files_recursive(root):
            rp = p.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            if should_delete(rp):
                candidates.append(rp)
    return candidates

def delete_one(p: Path) -> tuple[bool, int, int, str]:
    """
    删除单个文件。
    返回：(ok, bytes, err_flag, msg)
      ok: 是否删除成功（或 DRY_RUN 视作成功）
      bytes: 文件大小（删除前统计）
      err_flag: 是否产生错误（1/0）
      msg: 打印信息（供顺序模式或必要时调试输出）
    """
    try:
        size = p.stat().st_size
    except Exception as e:
        return (False, 0, 1, f"[错误] 读取大小失败：{p} —— {e}")

    if DRY_RUN:
        return (True, size, 0, f"[DRY-RUN] 将删除：{p}")

    try:
        p.unlink()
        return (True, size, 0, f"已删除：{p}")
    except Exception as e:
        return (False, 0, 1, f"[错误] 无法删除：{p} —— {e}")

def main():
    targets = collect_targets()
    total = 0
    total_bytes = 0
    errors = 0

    if not targets:
        print("没有匹配到需要删除的文件。")
    else:
        if PARALLEL_ENABLED:
            # 并行删除（默认不逐条打印；如需可打印 msg）
            workers = max(1, MAX_WORKERS)
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(delete_one, p) for p in targets]
                for fut in as_completed(futs):
                    ok, size, err, _msg = fut.result()
                    total += 1 if (ok or err) else 0
                    total_bytes += size if ok else 0
                    errors += err
        else:
            # 顺序删除（逐条打印）
            for p in targets:
                ok, size, err, msg = delete_one(p)
                print(msg)
                total += 1 if (ok or err) else 0
                total_bytes += size if ok else 0
                errors += err

    mb = total_bytes / (1024 * 1024) if total_bytes else 0.0
    mode = "演练(DRY-RUN)" if DRY_RUN else "实际删除"

    print("-" * 60)
    print(f"模式：{mode}")
    print("处理根目录：")
    for d in ROOT_DIRS:
        print(f"  - {d}")
    print(f"DELETE_JSON：{DELETE_JSON}")
    print(f"DELETE_UASSET_AND_UEXP：{DELETE_UASSET_AND_UEXP}")
    print(f"并行删除：{PARALLEL_ENABLED}（MAX_WORKERS={MAX_WORKERS}）")
    print(f"共匹配并{'计划' if DRY_RUN else '成功/尝试'}删除文件数：{len(targets)}")
    print(f"成功删除文件数：{total - errors}")
    print(f"累计字节：{total_bytes}  (~{mb:.2f} MB)")
    print(f"错误数：{errors}")

if __name__ == "__main__":
    main()
