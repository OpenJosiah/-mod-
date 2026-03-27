# -*- coding: utf-8 -*-
"""
一、总体说明
- S1 功能（概述）：补齐 Imports、统一目标函数 Import 的 OuterIndex、Exports[3:] 标准化重命名、修正索引、补齐 NameMap、可备份与目录遍历。
- S2 功能（概述）：重排 Name，采集并回填三类结构引用关系，按规则设置 OuterIndex，支持“索引平移”，末尾进行各类“终态修正”，打印处理报告并落盘。
                 支持部分特例，如 StructType 含 GameplayTag 的结构特例 的CBSD引用。
二、使用方式
- 修改下方【统一配置区】：
  * UNIFIED_ENABLE_DIR_TRAVERSAL：True 开目录递归；False 仅处理 UNIFIED_INPUT_PATH 单文件。
  * UNIFIED_SCAN_DIRS：目录模式下的根目录列表（可多个）。
  * UNIFIED_FILENAME_PREFIXES：前缀过滤（留空表示不过滤）。
  * UNIFIED_WRITE_TO_SOURCE：True 覆盖源文件；False 镜像到 UNIFIED_OUTPUT_DIR（保持相对路径）。
  * 其他：S1 需要的 fc_main_imports.json、namemap_all.txt 路径等。
- 直接运行脚本：对每个目标 JSON，先 S1 处理并写出，再以该结果为输入执行 S2 并写出（路径同策略）。

三、兼容与安全
- 尽量避免破坏原有字段结构与顺序（仅在需要时更新）。
- 对缺失 Import、NameMap 总表缺失等情况保留告警但不中断（与原逻辑一致）。

"""

import json
import os
import re
import bisect
import datetime
from copy import deepcopy
from typing import Any, Dict, List, Tuple, Optional, Set, Union, Iterable, DefaultDict
from pathlib import Path
from collections import defaultdict, Counter

# ======================================================================
# 统一配置区
# ======================================================================

# ---- 扫描清单（可混合：目录或单个 .json 文件）----
UNIFIED_SCAN_DIRS: List[str] = [
    #r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ\Wandering_Sword\Content\JH\Skills\0_Effect\HYTY",
    #r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ\Wandering_Sword\Content\JH\Skills\0_Effect\GE_HYDQ_test.json",
    #r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ\Wandering_Sword\Content\JH\Skills\0_Effect\GE_HYDQ_test4Enemy.json",

    r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ\Wandering_Sword\Content\JH\Skills\Item\AAA_ShangCengXuShi",
]
UNIFIED_FILENAME_PREFIXES: Tuple[str, ...] = ()  # ()/[] 表示不过滤前缀
UNIFIED_PREFIX_CASE_SENSITIVE = True                  # 是否匹配大小写

# ---- 输出策略 ----
UNIFIED_WRITE_TO_SOURCE = True                   # True 覆盖到源文件；False 镜像到输出目录
UNIFIED_OUTPUT_DIR = Path(r"D:\Python\pythonProject1\Files\yijian_mod_creat\outputfiles")
UNIFIED_ENABLE_BACKUP = False                    # 仅在覆盖源文件时有效：.bak

# ---- S1 依赖文件 ----
S1_MAIN_IMPORTS_MAP_PATH = r"D:\Python\pythonProject1\Files\yijian_mod_creat\outputfiles\fc_main_imports.json"
S1_NAMEMAP_TXT = Path(r"D:\Python\pythonProject1\Files\yijian_mod_creat\outputfiles\namemap_all.txt")
# [新增] GA 专用 NameMap 总表 + 开关（默认关闭）
S1_NAMEMAP_GA_TXT = Path(r"D:\Python\pythonProject1\Files\yijian_mod_creat\outputfiles\namemap_all_GA.txt")
S1_ENABLE_GA_NAMEMAP_TABLE = True

S1_TARGET_PREFIXES = ("JHGEExtAct_", "JHExecutionPhase_", "JHGEExtReq_")

# ---- S2 行为开关 ----
S2_ENABLE_SHIFT = True            # 索引平移开关
S2_SHIFT_POSITIONS: List[int] = []  # 如 [1,5,7,-3]：在 1/5/7 前插入新块，删除第 3 块
S2_WRITE_FULL_REPORT = False      # True：为每个文件写完整报告 TXT；False：仅控制台预览前 5 条

# ======================================================================
# 公共 I/O 与路径工具（统一）
# ======================================================================

def _has_allowed_prefix(path: str) -> bool:
    """前缀过滤；若前缀包含 GE，则无 GE 前缀但以 _BD 结尾也视为 GE。"""
    if not UNIFIED_FILENAME_PREFIXES:
        return True

    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)

    def starts_with_any(s: str, prefixes: Tuple[str, ...]) -> bool:
        return any(s.startswith(p) for p in prefixes)

    if UNIFIED_PREFIX_CASE_SENSITIVE:
        # 常规前缀判断
        if starts_with_any(name, UNIFIED_FILENAME_PREFIXES):
            return True
        # 特例：GE 规则——无 GE 前缀但 *_BD 也算 GE
        if "GE" in UNIFIED_FILENAME_PREFIXES and stem.endswith("_BD"):
            return True
        return False
    else:
        lname = name.lower()
        lstem = stem.lower()
        lprefixes = tuple(p.lower() for p in UNIFIED_FILENAME_PREFIXES)
        if starts_with_any(lname, lprefixes):
            return True
        if "ge" in lprefixes and lstem.endswith("_bd"):
            return True
        return False

def _iter_json_files(root_dirs: Iterable[str]) -> Iterable[str]:
    """目录模式：递归 root_dirs 下所有 .json 并按前缀过滤"""
    seen = set()
    for root in root_dirs:
        if not os.path.isdir(root):
            print(f"[跳过] 非目录或不存在：{root}")
            continue
        for dirpath, _, filenames in os.walk(root):
            for fn in filenames:
                if not fn.lower().endswith(".json"):
                    continue
                full = os.path.abspath(os.path.join(dirpath, fn))
                if not _has_allowed_prefix(full):
                    continue
                if full not in seen:
                    seen.add(full)
                    yield full

def _gather_targets() -> List[Tuple[str, str]]:
    """
    混合模式扫描：UNIFIED_SCAN_DIRS 既可放目录也可放单个 .json。
    返回 [(src_path, out_path)]：
      - 覆盖模式：out_path == src_path
      - 镜像模式：
          * 目录项：UNIFIED_OUTPUT_DIR / <相对该目录的路径>
          * 单文件项：UNIFIED_OUTPUT_DIR / <文件名>
    """
    pairs: List[Tuple[str, str]] = []
    if not UNIFIED_SCAN_DIRS:
        print("[错误] UNIFIED_SCAN_DIRS 为空。")
        return pairs

    for entry in UNIFIED_SCAN_DIRS:
        entry = os.path.abspath(entry)
        if os.path.isdir(entry):
            # 目录：递归收集
            for root, _, files in os.walk(entry):
                for fn in files:
                    if not fn.lower().endswith(".json"):
                        continue
                    src = os.path.abspath(os.path.join(root, fn))
                    if not _has_allowed_prefix(src):
                        continue
                    if UNIFIED_WRITE_TO_SOURCE:
                        outp = src
                    else:
                        rel = os.path.relpath(src, start=entry)
                        outp = str(UNIFIED_OUTPUT_DIR / rel)
                    pairs.append((src, outp))
        elif os.path.isfile(entry) and entry.lower().endswith(".json"):
            # 单文件：直接加入
            src = entry
            if not _has_allowed_prefix(src):
                continue
            if UNIFIED_WRITE_TO_SOURCE:
                outp = src
            else:
                outp = str(UNIFIED_OUTPUT_DIR / os.path.basename(src))
            pairs.append((src, outp))
        else:
            print(f"[跳过] 非目录且非 .json 文件：{entry}")

    # 去重保持顺序（同一路径可能因多目录重叠被扫到）
    seen = set()
    uniq_pairs: List[Tuple[str, str]] = []
    for src, outp in pairs:
        if src not in seen:
            seen.add(src)
            uniq_pairs.append((src, outp))
    return uniq_pairs

def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def _save_json(obj: Any, out_path: str) -> None:
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)

def _maybe_backup(src_path: str) -> None:
    if not UNIFIED_WRITE_TO_SOURCE or not UNIFIED_ENABLE_BACKUP:
        return
    try:
        with open(src_path, "r", encoding="utf-8") as fr:
            raw = fr.read()
        with open(src_path + ".bak", "w", encoding="utf-8") as fw:
            fw.write(raw)
        print(f"[备份] 已写入：{src_path}.bak")
    except Exception as e:
        print(f"[警告] 备份失败：{e}；继续处理。")

# ======================================================================
# ----------------------------- S1 工具区 -------------------------------
# ======================================================================

JSONType = Union[dict, list, str, int, float, bool, None]

def s1_get_or_create_imports_list(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    imports = data.get("Imports")
    if not isinstance(imports, list):
        imports = []
        data["Imports"] = imports
    return imports

def s1_get_import_list(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    imports = data.get("Imports")
    if isinstance(imports, list):
        return [x for x in imports if isinstance(x, dict)]
    res: List[Dict[str, Any]] = []
    for v in data.values():
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and str(item.get("$type", "")).startswith("UAssetAPI.Import"):
                    res.append(item)
    return res

def s1_build_import_index_from_list(import_objs: List[Dict[str, Any]]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    for i, imp in enumerate(import_objs):
        name = imp.get("ObjectName")
        if isinstance(name, str) and name:
            mapping[name] = -(i + 1)
    return mapping

def s1_get_exports_list(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    exports = data.get("Exports")
    if isinstance(exports, list):
        return [x for x in exports if isinstance(x, dict)]
    res: List[Dict[str, Any]] = []
    for v in data.values():
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and str(item.get("$type", "")).startswith("UAssetAPI.ExportTypes.NormalExport"):
                    res.append(item)
    return res

def s1_base_from_object_name(obj_name: str) -> str:
    # 链型结构只保留最后一段真函数名：
    # 例如 A.B.C.RealFunc_0 -> RealFunc
    if not isinstance(obj_name, str) or not obj_name:
        return obj_name

    real_name = obj_name.rsplit(".", 1)[-1]
    m = re.match(r"^(.*?)(?:_\d+)?$", real_name)
    return m.group(1) if m else real_name

def s1_export_has_gameplaytag_struct(exp: Dict[str, Any]) -> bool:
    """
    判断一个 Export 是否为 Tag 相关：
    规则：其 Data 中只要存在 StructPropertyData，且 StructType 包含 'GameplayTag'，
    就视为 Tag 相关（如 GameplayTag / GameplayTagContainer）。
    """
    data_list = exp.get("Data")
    if not isinstance(data_list, list):
        return False

    for item in data_list:
        if not isinstance(item, dict):
            continue

        if item.get("$type") != "UAssetAPI.PropertyTypes.Structs.StructPropertyData, UAssetAPI":
            continue

        struct_type = item.get("StructType")
        if isinstance(struct_type, str) and "GameplayTag" in struct_type:
            return True

    return False

def s1_dedupe_export_object_names(exports: List[Dict[str, Any]]) -> List[Tuple[int, str, str]]:
    groups: Dict[str, List[int]] = {}
    for idx, exp in enumerate(exports):
        name = exp.get("ObjectName")
        if not isinstance(name, str) or not name:
            continue
        base = s1_base_from_object_name(name)
        groups.setdefault(base, []).append(idx)

    changes: List[Tuple[int, str, str]] = []
    for base, idx_list in groups.items():
        for order, idx in enumerate(idx_list):
            exp = exports[idx]
            old = exp.get("ObjectName")
            new = f"{base}_{order}"
            if old != new:
                exp["ObjectName"] = new
                changes.append((idx, old, new))
    return changes

def s1_is_target_function_name(name: Optional[str]) -> bool:
    if not isinstance(name, str) or not name:
        return False
    if name == "/Script/JH":
        return False
    core = name[9:] if name.startswith("Default__") else name
    return core.startswith(S1_TARGET_PREFIXES)

def s1_find_jh_package_neg_index(imports: List[Dict[str, Any]]) -> Optional[int]:
    for i, imp in enumerate(imports):
        if imp.get("ObjectName") == "/Script/JH" and imp.get("ClassName") == "Package":
            return -(i + 1)
    return None

def s1_unify_import_outerindex(imports: List[Dict[str, Any]], target_neg_index: int) -> Tuple[int, List[str]]:
    changed = 0
    changed_names: List[str] = []
    for imp in imports:
        name = imp.get("ObjectName")
        if s1_is_target_function_name(name) and imp.get("OuterIndex") != target_neg_index:
            imp["OuterIndex"] = target_neg_index
            changed += 1
            changed_names.append(name)
    return changed, changed_names

def s1_collect_used_main_functions(exports: List[Dict[str, Any]]) -> Set[str]:
    used: Set[str] = set()
    for exp in exports[3:]:
        obj_name = exp.get("ObjectName")
        if not isinstance(obj_name, str) or not obj_name:
            continue
        base = s1_base_from_object_name(obj_name)
        if base.startswith("Default__"):
            base = base[len("Default__"):]
        used.add(base)
    return used

def s1_load_main_imports_map(path: str) -> Dict[str, List[Dict[str, Any]]]:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"找不到主函数 Imports 映射文件：{path}")
    with open(path, "r", encoding="utf-8") as f:
        obj = json.load(f)
    return obj if isinstance(obj, dict) else {}

def s1_append_missing_imports_for_mains(
    data: Dict[str, Any],
    mains: Set[str],
    main_imports_map: Dict[str, List[Dict[str, Any]]]
) -> int:
    imports = s1_get_or_create_imports_list(data)
    exist_names = { imp.get("ObjectName") for imp in imports if isinstance(imp, dict) }
    added = 0
    for m in sorted(mains):
        cands = main_imports_map.get(m)
        if not cands or not isinstance(cands, list):
            continue
        for want in (m, f"Default__{m}"):
            if want in exist_names:
                continue
            found = next((c for c in cands if isinstance(c, dict) and c.get("ObjectName") == want), None)
            if found is None:
                continue
            imports.append(deepcopy(found))
            exist_names.add(want)
            added += 1
    return added

def s1_get_namemap_key_and_list(data: Dict[str, Any]) -> Tuple[str, List[Any]]:
    key = next((k for k in data.keys() if str(k).lower() == "namemap"), None)
    if key is None:
        key = "NameMap"
        data[key] = []
    nm = data.get(key)
    if not isinstance(nm, list):
        nm = []
        data[key] = nm
    return key, nm

def s1_namemap_strings_set(nm: List[Any]) -> set:
    s = set()
    for item in nm:
        if isinstance(item, str):
            s.add(item)
        elif isinstance(item, dict):
            for cand in ("Name", "Value", "String", "Text"):
                val = item.get(cand)
                if isinstance(val, str):
                    s.add(val); break
    return s

def s1_ensure_strings_in_namemap(data: Dict[str, Any], strings: List[str]) -> int:
    _, nm = s1_get_namemap_key_and_list(data)
    exist = s1_namemap_strings_set(nm)
    added = 0
    for s in strings:
        if s and s not in exist:
            nm.append(s)
            exist.add(s)
            added += 1
    return added

def s1_canon_property(s: str) -> str:
    if not isinstance(s, str): return s
    s = s.strip()
    return re.sub(r'PropertyData$', 'Property', s) if s else s

_s1_prop_token_re = re.compile(r'[A-Za-z_][A-Za-z0-9_]*Property(?:Data)?')

def s1_extract_property_like_tokens(text: str) -> Set[str]:
    if not isinstance(text, str): return set()
    return set(_s1_prop_token_re.findall(text))

def s1_collect_all_strings(obj: JSONType) -> Set[str]:
    found: Set[str] = set()
    def _walk(o: JSONType):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(k, str): found.add(k)
                _walk(v)
        elif isinstance(o, list):
            for x in o: _walk(x)
        elif isinstance(o, str):
            found.add(o)
    _walk(obj)
    return found

def s1_load_lines(path: Path) -> List[str]:
    lines: List[str] = []
    with path.open("r", encoding="utf-8") as f:
        for ln in f:
            s = ln.rstrip("\n\r")
            if s.strip():
                lines.append(s)
    return lines

def s1_is_ga_file(src_path: Optional[str]) -> bool:
    """GA 文件判定：文件名（不含路径）以 'GA' 开头。"""
    if not src_path:
        return False
    base = os.path.basename(src_path)
    stem, _ = os.path.splitext(base)
    return stem.startswith("GA")

def s1_process_data_inplace(data: Dict[str, Any], src_path: Optional[str] = None) -> List[str]:
    """
    按原 S1 逻辑就地处理 data；返回日志行（打印友好）。
    """
    logs: List[str] = []
    exports = s1_get_exports_list(data)
    if not exports:
        raise RuntimeError("未能在 JSON 中找到任何 Exports。")

    # (1) 识别主函数
    used_mains = s1_collect_used_main_functions(exports)
    logs.append(f"[S1/扫描] 本文件用到的主函数种类：{len(used_mains)}")

    # (2) 从映射补齐缺失 Imports（主库→Default）
    try:
        main_imports_map = s1_load_main_imports_map(S1_MAIN_IMPORTS_MAP_PATH)
    except FileNotFoundError as e:
        main_imports_map = {}
        logs.append(f"[S1/警告] {e}；跳过 Import 补齐。")

    if main_imports_map:
        added = s1_append_missing_imports_for_mains(data, used_mains, main_imports_map)
        logs.append(f"[S1/Imports] 补齐缺失 Import 条数：{added}")

    # (3) 重建 Import 索引
    import_list = s1_get_or_create_imports_list(data)
    if not import_list:
        raise RuntimeError("未能在 JSON 中找到任何 Imports，无法建立索引。")
    import_idx = s1_build_import_index_from_list(import_list)

    # (4) 统一 OuterIndex -> /Script/JH（若存在）
    jh_pkg_neg = s1_find_jh_package_neg_index(import_list)
    if jh_pkg_neg is not None:
        changed, _ = s1_unify_import_outerindex(import_list, jh_pkg_neg)
        logs.append(f"[S1/Import] 归一 OuterIndex：{changed} 条 → {jh_pkg_neg}")
    else:
        logs.append("[S1/Import] 未找到 '/Script/JH' 的 Package Import，跳过 OuterIndex 归一。")

    # (5) Exports[3:] 同名标准化
    rename_changes = s1_dedupe_export_object_names(exports[3:])
    if rename_changes:
        logs.append(f"[S1/Rename] 重命名 {len(rename_changes)} 条（base_i）")

    # (6) 修正 Exports[3:] 索引
    missing_records: List[str] = []
    for i in range(3, len(exports)):
        exp = exports[i]
        obj_name = exp.get("ObjectName")
        if not isinstance(obj_name, str) or not obj_name:
            continue

        base = s1_base_from_object_name(obj_name)
        non_default = base
        default_name = f"Default__{base}"
        # --- 特例：结构中含 GameplayTag / GameplayTagContainer 的函数 ---
        # 若该 Export 的 Data 中存在 StructPropertyData，且 StructType 包含 'GameplayTag'，
        # 则其 CreateBeforeSerializationDependencies 必须引用 Import: GameplayTag
        if s1_export_has_gameplaytag_struct(exp):
            gt_idx = import_idx.get("GameplayTag")
            if gt_idx is None:
                raise RuntimeError(
                    f"缺少 Import 'GameplayTag'：{non_default} 需要其作为 CreateBeforeSerializationDependencies"
                )
            exp["CreateBeforeSerializationDependencies"] = [gt_idx]

        idx_class = import_idx.get(non_default)
        idx_template = import_idx.get(default_name)

        if idx_class is None or idx_template is None:
            lack = []
            if idx_class is None:    lack.append(non_default)
            if idx_template is None: lack.append(default_name)
            missing_records.append(
                f"Exports[{i}] ObjectName='{obj_name}' 缺少 Imports: {', '.join(lack)}"
            )
            continue

        exp["SerializationBeforeCreateDependencies"] = [idx_class, idx_template]
        exp["ClassIndex"]   = idx_class
        exp["TemplateIndex"]= idx_template

    if missing_records:
        logs.append("[S1/警告] 存在缺失 Imports 的 Exports：")
        logs.extend(["  - " + x for x in missing_records])

    # (7) 最后补齐 NameMap
    nm_from_imports: List[str] = []
    for imp in import_list:
        on = imp.get("ObjectName");    cp = imp.get("ClassPackage");    cn = imp.get("ClassName")
        if isinstance(on, str) and on: nm_from_imports.append(on)
        if isinstance(cp, str) and cp: nm_from_imports.append(cp)
        if isinstance(cn, str) and cn: nm_from_imports.append(cn)
    added1 = s1_ensure_strings_in_namemap(data, nm_from_imports)

    # [新增] GA 文件可选使用 GA 总表；默认关闭时仍沿用原总表，保证行为不变
    table_path = S1_NAMEMAP_TXT
    if S1_ENABLE_GA_NAMEMAP_TABLE and s1_is_ga_file(src_path):
        table_path = S1_NAMEMAP_GA_TXT

    try:
        nm_lines = s1_load_lines(table_path)
    except Exception as e:
        nm_lines = []
        logs.append(f"[S1/NameMap] 加载总表失败（{e}），跳过总表对比。")

    all_json_strings: Set[str] = s1_collect_all_strings(data)
    all_json_canon: Set[str] = set()
    for s in all_json_strings:
        all_json_canon.add(s1_canon_property(s))
        for tok in s1_extract_property_like_tokens(s):
            all_json_canon.add(s1_canon_property(tok))

    _, nm_list = s1_get_namemap_key_and_list(data)
    existing_exact: Set[str] = {s for s in nm_list if isinstance(s, str)}
    existing_canon: Set[str] = {s1_canon_property(s) for s in existing_exact}

    to_add_from_table: List[str] = []
    for s in nm_lines:
        cs = s1_canon_property(s)
        if cs in all_json_canon and cs not in existing_canon:
            to_add_from_table.append(s)
            existing_canon.add(cs)

    added2 = s1_ensure_strings_in_namemap(data, to_add_from_table)
    logs.append(f"[S1/NameMap] 追加 from imports: {added1}；from total table: {added2}")

    return logs

# ======================================================================
# ----------------------------- S2 工具区 -------------------------------
# ======================================================================

REF_ARRAY_NAMES = {"ExecutionPhases", "If_Req", "Then_Act", "Else_Act", "Requirements"}
S2_WARNINGS: List[str] = []

def s2_is_positive_int_no_bool(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x > 0

def s2_dedup_keep_order(nums: List[int]) -> List[int]:
    seen: Set[int] = set(); out: List[int] = []
    for n in nums:
        if n not in seen:
            seen.add(n); out.append(n)
    return out

def s2_ensure_list_field(obj: Dict[str, Any], key: str) -> List[Any]:
    if key not in obj or not isinstance(obj[key], list):
        obj[key] = []
    return obj[key]

def s2__fmt_list(nums: List[int]) -> str:
    return "[" + ", ".join(str(n) for n in nums) + "]" if nums else "[]"

def s2__center_arrow_line(old_line: str, new_line: str, left_pad: int = 2) -> str:
    width = max(len(old_line), len(new_line))
    pad = " " * left_pad
    arrow_pos = max(0, (width // 2) - 1)
    return pad + (" " * arrow_pos) + "↓"

def s2__renumber_object_array_names(entry: Dict[str, Any]) -> int:
    if not (isinstance(entry, dict) and entry.get("$type","").endswith("ArrayPropertyData, UAssetAPI")):
        return 0
    if entry.get("ArrayType") != "ObjectProperty":
        return 0
    vals = entry.get("Value")
    if not isinstance(vals, list):
        return 0
    changed = 0
    for i, objp in enumerate(vals):
        if isinstance(objp, dict):
            old = objp.get("Name")
            new = str(i)
            if old != new:
                objp["Name"] = new
                changed += 1
    return changed

def s2__renumber_in_jhextend(exp1: Dict[str, Any]) -> Tuple[int, int]:
    data = exp1.get("Data", [])
    if not isinstance(data, list):
        return 0, 0
    arrs = 0; changed = 0
    for entry in data:
        if not (isinstance(entry, dict)
                and entry.get("$type","").endswith("ArrayPropertyData, UAssetAPI")
                and entry.get("ArrayType") == "StructProperty"
                and entry.get("Name") == "JHExtendSettings"):
            continue
        structs = entry.get("Value", [])
        if not isinstance(structs, list):
            continue
        for s in structs:
            if not (isinstance(s, dict) and s.get("$type","").endswith("StructPropertyData, UAssetAPI")):
                continue
            inner_vals = s.get("Value", [])
            if not isinstance(inner_vals, list):
                continue
            for inner in inner_vals:
                if not (isinstance(inner, dict)
                        and inner.get("$type","").endswith("ArrayPropertyData, UAssetAPI")
                        and inner.get("ArrayType") == "ObjectProperty"
                        and inner.get("Name") in {"Requirements", "Actions"}):
                    continue
                arrs += 1
                changed += s2__renumber_object_array_names(inner)
    return arrs, changed

def s2__renumber_in_three_structs(exports: List[Any], start_idx: int = 1) -> Tuple[int, int]:
    total = len(exports)
    arrs = 0; changed = 0
    for idx in range(start_idx, total):
        exp = exports[idx]
        data = exp.get("Data", [])
        if not isinstance(data, list):
            continue
        for entry in data:
            if not (isinstance(entry, dict)
                    and entry.get("$type","").endswith("ArrayPropertyData, UAssetAPI")
                    and entry.get("ArrayType") == "ObjectProperty"
                    and entry.get("Name") in REF_ARRAY_NAMES):
                continue
            arrs += 1
            changed += s2__renumber_object_array_names(entry)
    return arrs, changed

def s2__renumber_buffids_anywhere(exports: List[Any]) -> Tuple[int, int]:
    arrs = 0
    changed = 0
    for exp in exports:
        data = exp.get("Data", [])
        if not isinstance(data, list):
            continue
        for entry in data:
            if not (isinstance(entry, dict)
                    and isinstance(entry.get("$type", ""), str)
                    and entry.get("$type").endswith("ArrayPropertyData, UAssetAPI")
                    and entry.get("ArrayType") == "IntProperty"
                    and entry.get("Name") == "BuffIds"):
                continue
            vals = entry.get("Value")
            if not isinstance(vals, list):
                continue
            arrs += 1
            for i, intp in enumerate(vals):
                if isinstance(intp, dict):
                    old = intp.get("Name")
                    new = str(i)
                    if old != new:
                        intp["Name"] = new
                        changed += 1
    return arrs, changed

def s2__normalize_shift_positions(raw: List[int]) -> Tuple[List[int], List[int]]:
    inserts = sorted([p for p in raw if isinstance(p, int) and p > 0 and p >= 1])
    deletes = sorted({-p for p in raw if isinstance(p, int) and p < 0 and -p >= 1})
    return inserts, deletes

def s2__build_shift_func(raw_positions: List[int]):
    if not raw_positions:
        return (lambda v: v, lambda v: False)
    inserts, deletes = s2__normalize_shift_positions(raw_positions)
    def count_le(arr, x): return bisect.bisect_right(arr, x)
    def count_lt(arr, x): return bisect.bisect_left(arr, x)
    deleted_set = set(deletes)
    def shift(v: int) -> int:
        if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
            return v
        inc = count_le(inserts, v)     # p <= v
        dec = count_lt(deletes, v)     # d <  v
        return v + inc - dec
    def hit_deleted(v: int) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and v in deleted_set
    return shift, hit_deleted

def s2__compute_inserted_final_positions(raw_positions: List[int]) -> Set[int]:
    if not raw_positions:
        return set()
    inserts = [p for p in raw_positions if isinstance(p, int) and p > 0 and p >= 1]
    if not inserts:
        return set()
    counts = Counter(inserts)
    inserted_final: Set[int] = set()
    offset = 0
    for p in sorted(counts.keys()):
        c = counts[p]
        start = p + offset
        for k in range(c):
            inserted_final.add(start + k)
        offset += c
    return inserted_final

def s2_collect_export1_numbers(exp1: Dict[str, Any]) -> List[int]:
    nums: List[int] = []
    data = exp1.get("Data", [])
    if not isinstance(data, list): return nums
    for entry in data:
        if not isinstance(entry, dict): continue
        t = entry.get("$type", "")
        if t.endswith("ObjectPropertyData, UAssetAPI") and entry.get("Name") == "UIData":
            v = entry.get("Value")
            if s2_is_positive_int_no_bool(v): nums.append(v)
            continue
        if t.endswith("ArrayPropertyData, UAssetAPI") and entry.get("ArrayType")=="StructProperty" and entry.get("Name")=="JHExtendSettings":
            structs = entry.get("Value", [])
            if not isinstance(structs, list): continue
            for s in structs:
                if not (isinstance(s, dict) and s.get("$type","").endswith("StructPropertyData, UAssetAPI")): continue
                inner_vals = s.get("Value", [])
                if not isinstance(inner_vals, list): continue
                for inner in inner_vals:
                    if not isinstance(inner, dict): continue
                    t2 = inner.get("$type","")
                    if t2.endswith("ArrayPropertyData, UAssetAPI") and inner.get("ArrayType")=="ObjectProperty" and inner.get("Name") in {"Requirements","Actions"}:
                        objs = inner.get("Value", [])
                        if not isinstance(objs, list): continue
                        for objp in objs:
                            if isinstance(objp, dict):
                                v2 = objp.get("Value")
                                if s2_is_positive_int_no_bool(v2): nums.append(v2)
    return s2_dedup_keep_order(nums)

def s2_collect_jhext_numbers_only(exp1: Dict[str, Any]) -> List[int]:
    nums: List[int] = []
    data = exp1.get("Data", [])
    if not isinstance(data, list):
        return nums
    for entry in data:
        if not (isinstance(entry, dict)
                and entry.get("$type","").endswith("ArrayPropertyData, UAssetAPI")
                and entry.get("ArrayType") == "StructProperty"
                and entry.get("Name") == "JHExtendSettings"):
            continue
        structs = entry.get("Value", [])
        if not isinstance(structs, list):
            continue
        for s in structs:
            if not (isinstance(s, dict) and s.get("$type","").endswith("StructPropertyData, UAssetAPI")):
                continue
            inner_vals = s.get("Value", [])
            if not isinstance(inner_vals, list):
                continue
            for inner in inner_vals:
                if not (isinstance(inner, dict)
                        and inner.get("$type","").endswith("ArrayPropertyData, UAssetAPI")
                        and inner.get("ArrayType") == "ObjectProperty"
                        and inner.get("Name") in {"Requirements","Actions"}):
                    continue
                objs = inner.get("Value", [])
                if not isinstance(objs, list):
                    continue
                for objp in objs:
                    if isinstance(objp, dict):
                        v = objp.get("Value")
                        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                            nums.append(v)
    return s2_dedup_keep_order(nums)

def s2_collect_ui_data_target(exp1: Dict[str, Any]) -> Optional[int]:
    data = exp1.get("Data", [])
    if not isinstance(data, list):
        return None
    for entry in data:
        if not isinstance(entry, dict):
            continue
        t = entry.get("$type", "")
        if t.endswith("ObjectPropertyData, UAssetAPI") and entry.get("Name") == "UIData":
            v = entry.get("Value")
            if s2_is_positive_int_no_bool(v):
                return v
            return None
    return None

def s2_find_ref_indices_in_export(export_obj: Dict[str, Any]) -> List[int]:
    refs: List[int] = []
    data = export_obj.get("Data", [])
    if not isinstance(data, list): return refs
    for entry in data:
        if not isinstance(entry, dict): continue
        t = entry.get("$type", "")
        if not (isinstance(t, str) and t.endswith("ArrayPropertyData, UAssetAPI")): continue
        if entry.get("ArrayType") != "ObjectProperty": continue
        if entry.get("Name") not in REF_ARRAY_NAMES: continue
        values = entry.get("Value", [])
        if not isinstance(values, list): continue
        for obj_prop in values:
            if isinstance(obj_prop, dict):
                v = obj_prop.get("Value")
                if s2_is_positive_int_no_bool(v): refs.append(v)
    return s2_dedup_keep_order(refs)

def s2_find_self_references(exports: List[Any], start_idx: int = 2) -> List[int]:
    """
    检测三类结构中的自指：
    若 export#N 的三类结构引用里包含 N，则记为自指。
    返回所有发生自指的 export 序号列表（去重、升序）。
    """
    hits: List[int] = []
    total = len(exports)

    for idx in range(start_idx, total):
        export_no = idx + 1
        refs = s2_find_ref_indices_in_export(exports[idx])
        if export_no in refs:
            hits.append(export_no)

    return sorted(set(hits))

def s2_find_recursive_parent_self_refs(exports: List[Any], start_idx: int = 2) -> List[int]:
    """
    检测“母结构递归型自指”：
    若 export#P 经由三类结构引用链（长度 >= 2）可再次回到 export#P，
    则认为 export#P 存在母结构自指。

    例如：
      P -> C1 -> P
      P -> C1 -> C2 -> P
      P -> C1 -> C2 -> C3 -> P
    都算命中。

    直接自指（P -> P）不在这里处理，交由 s2_find_self_references()。
    返回所有命中的母结构 export 序号（去重、升序）。
    """
    total = len(exports)
    ref_map: Dict[int, List[int]] = {}

    # 先缓存每个 export 的三类结构引用
    for idx in range(start_idx, total):
        export_no = idx + 1
        ref_map[export_no] = s2_find_ref_indices_in_export(exports[idx])

    hits: List[int] = []

    for parent_no in sorted(ref_map.keys()):
        direct_children = [x for x in ref_map[parent_no] if x != parent_no]

        # 没有子结构，或只有直接自指，不需要继续
        if not direct_children:
            continue

        visited: Set[int] = set()
        stack: List[int] = list(direct_children)

        found = False
        while stack:
            cur = stack.pop()

            if cur == parent_no:
                found = True
                break

            if cur in visited:
                continue
            visited.add(cur)

            # 只有出现在 ref_map 中的节点，才算“可继续按三类结构展开”
            # 不在 ref_map 中，说明它不属于可继续遍历的三类结构节点，停止这条链
            next_refs = ref_map.get(cur, [])
            for nxt in next_refs:
                if nxt == parent_no:
                    found = True
                    break
                if nxt not in visited and nxt in ref_map:
                    stack.append(nxt)

            if found:
                break

        if found:
            hits.append(parent_no)

    return sorted(set(hits))

def s2_apply_shift_in_jhextend(exp1: Dict[str, Any], shift, hit_deleted) -> Tuple[int, List[int]]:
    data = exp1.get("Data", [])
    if not isinstance(data, list): return 0, []
    changed = 0; dangling: List[int] = []
    for entry in data:
        if not (isinstance(entry, dict) and entry.get("$type","").endswith("ArrayPropertyData, UAssetAPI")): continue
        if entry.get("ArrayType")!="StructProperty" or entry.get("Name")!="JHExtendSettings": continue
        structs = entry.get("Value", [])
        if not isinstance(structs, list): continue
        for s in structs:
            if not (isinstance(s, dict) and s.get("$type","").endswith("StructPropertyData, UAssetAPI")): continue
            inner_vals = s.get("Value", [])
            if not isinstance(inner_vals, list): continue
            for inner in inner_vals:
                if not (isinstance(inner, dict) and inner.get("$type","").endswith("ArrayPropertyData, UAssetAPI")): continue
                if inner.get("ArrayType")!="ObjectProperty" or inner.get("Name") not in {"Requirements","Actions"}: continue
                objs = inner.get("Value", [])
                if not isinstance(objs, list): continue
                for objp in objs:
                    if isinstance(objp, dict) and s2_is_positive_int_no_bool(objp.get("Value")):
                        old = objp["Value"]
                        if hit_deleted(old):
                            objp["Value"] = 0
                            dangling.append(old)
                            S2_WARNINGS.append(f"[平移] JHExtendSettings 引用命中已删除位置 {old} → 置0")
                        else:
                            newv = shift(old)
                            if newv != old:
                                objp["Value"] = newv; changed += 1
    return changed, dangling

def s2_apply_shift_in_ui_data(exp1: Dict[str, Any], shift, hit_deleted) -> Tuple[bool, Optional[int]]:
    data = exp1.get("Data", [])
    if not isinstance(data, list): return False, None
    for entry in data:
        if not (isinstance(entry, dict) and entry.get("$type","").endswith("ObjectPropertyData, UAssetAPI") and entry.get("Name")=="UIData"):
            continue
        v = entry.get("Value")
        if not s2_is_positive_int_no_bool(v):
            return False, None
        if hit_deleted(v):
            S2_WARNINGS.append(f"[平移] UIData 引用命中已删除位置 {v} → 置0")
            entry["Value"] = 0
            return True, v
        newv = shift(v)
        if newv != v:
            entry["Value"] = newv
            return True, None
        return False, None
    return False, None

def s2_apply_shift_in_three_structs(exports: List[Any], shift, hit_deleted, start_idx: int = 2, skip_export_nos: Optional[Set[int]] = None) -> Tuple[int, List[Tuple[int,int]]]:
    changed = 0; hits: List[Tuple[int,int]] = []
    total = len(exports)
    skip_export_nos = skip_export_nos or set()

    for idx in range(start_idx, total):
        exp_no = idx + 1
        if exp_no in skip_export_nos:
            continue
        exp = exports[idx]
        data = exp.get("Data", [])
        if not isinstance(data, list):
            continue
        for entry in data:
            if not (isinstance(entry, dict) and entry.get("$type","").endswith("ArrayPropertyData, UAssetAPI")):
                continue
            if entry.get("ArrayType")!="ObjectProperty" or entry.get("Name") not in REF_ARRAY_NAMES:
                continue
            vals = entry.get("Value", [])
            if not isinstance(vals, list):
                continue
            for objp in vals:
                if isinstance(objp, dict) and s2_is_positive_int_no_bool(objp.get("Value")):
                    old = objp["Value"]
                    if hit_deleted(old):
                        objp["Value"] = 0
                        hits.append((exp_no, old))
                        S2_WARNINGS.append(f"[平移] export#{exp_no} 的三类结构引用命中已删除位置 {old} → 置0")
                    else:
                        newv = shift(old)
                        if newv != old:
                            objp["Value"] = newv; changed += 1
    return changed, hits

def s2_process_data_inplace(doc: Dict[str, Any]) -> Tuple[List[str], List[str], List[int], List[int]]:
    """
    返回：(lines, backfill_blocks, self_ref_exports, recursive_parent_self_ref_exports)
    """
    lines: List[str] = []
    backfill_blocks: List[str] = []

    exports = doc.get("Exports") or doc.get("exports")
    if not isinstance(exports, list) or len(exports) < 2:
        lines.append("警告：Exports 不足 2 项，未处理。")
        return lines, backfill_blocks, [], []

    total = len(exports)

    # 0) Name 重排（最先）
    jh_cnt, jh_changes = s2__renumber_in_jhextend(exports[1])
    tri_cnt, tri_changes = s2__renumber_in_three_structs(exports, start_idx=1)
    lines.append(f"[重排] 规范 Name 序号：JHExtendSettings 数组={jh_cnt}，改名={jh_changes}；三类结构数组={tri_cnt}，改名={tri_changes}")
    buf_cnt, buf_changes = s2__renumber_buffids_anywhere(exports)
    lines.append(f"[重排] BuffIds 数组={buf_cnt}，改名={buf_changes}")

    # 1) 可选：索引平移
    if S2_ENABLE_SHIFT and S2_SHIFT_POSITIONS:
        shift, hit_deleted = s2__build_shift_func(S2_SHIFT_POSITIONS)
        skip_exports = s2__compute_inserted_final_positions(S2_SHIFT_POSITIONS)
        c_ui, _ = s2_apply_shift_in_ui_data(exports[1], shift, hit_deleted)
        c1, d1 = s2_apply_shift_in_jhextend(exports[1], shift, hit_deleted)
        c2, d2 = s2_apply_shift_in_three_structs(exports, shift, hit_deleted, 2, skip_export_nos=skip_exports)
        inserts, deletes = s2__normalize_shift_positions(S2_SHIFT_POSITIONS)
        lines.append(f"[平移] 启用。插入位点={inserts}；删除位点={deletes}；UIData改动={int(c_ui)}；JHExt改动={c1}；三类结构改动={c2}；跳过新块={sorted(skip_exports)}")
        if d1 or d2:
            preview = d2[:10]
            lines.append(f"[提示] 命中删除位置：JHExt={d1}；三类前10={preview}（总计{len(d2)}）")
    else:
        lines.append("[平移] 关闭。按原逻辑执行")

    # 2) 汇总 outgoing 与 referenced_by
    outgoing_refs: Dict[int, List[int]] = {}
    referenced_by: DefaultDict[int, List[int]] = defaultdict(list)

    for idx in range(2, total):
        export_no = idx + 1
        refs = s2_find_ref_indices_in_export(exports[idx])
        if refs:
            outgoing_refs[export_no] = refs
            for r in refs:
                lst = referenced_by[r]
                if export_no not in lst:
                    lst.append(export_no)
    # 2B) 检测三类结构自指
    self_ref_exports = s2_find_self_references(exports, start_idx=2)
    # 2C) 检测递归型母结构自指（母 -> 子 -> ... -> 母）
    recursive_parent_self_ref_exports = s2_find_recursive_parent_self_refs(exports, start_idx=2)

    # 3) export[1]：CBSD 清理并覆盖
    exp1 = exports[1]
    jhext_only_set = set(s2_collect_jhext_numbers_only(exp1))
    collected = s2_collect_export1_numbers(exp1)
    collected_sorted = sorted(collected)
    cbsd = s2_ensure_list_field(exp1, "CreateBeforeSerializationDependencies")
    before_cbsd = list(cbsd)
    tail_non_pos = [x for x in cbsd if not s2_is_positive_int_no_bool(x)]
    exp1["CreateBeforeSerializationDependencies"] = list(collected_sorted) + tail_non_pos

    lines.append(f"[export#2] JHExtendSettings 正数(升序)：{s2__fmt_list(collected_sorted)}")
    old_line = f"旧: {s2__fmt_list(before_cbsd)}"
    new_line = f"新: {s2__fmt_list(exp1['CreateBeforeSerializationDependencies'])}"
    lines.append("[export#2] CBSD 清理并覆盖:")
    lines.append("  " + old_line)
    lines.append(s2__center_arrow_line(old_line, new_line, left_pad=2))
    lines.append("  " + new_line)

    # 4a) 覆盖引用者 CBSD
    for export_no, refs in outgoing_refs.items():
        exp = exports[export_no - 1]
        before = list(exp.get("CreateBeforeSerializationDependencies", [])) if isinstance(exp.get("CreateBeforeSerializationDependencies"), list) else []
        exp["CreateBeforeSerializationDependencies"] = list(refs)
        block = []
        block.append(f" - 修改引用者 export#{export_no}:")
        block.append(f"     CBSD      {s2__fmt_list(before)} -> {s2__fmt_list(refs)}")
        lines.append("\n".join(block))

    # 4b) 覆盖被引用者 SBS / CBC / OuterIndex
    for target_no, referrers in referenced_by.items():
        if not (1 <= target_no <= total):
            lines.append(f"  - 警告：被引用目标越界 target_no={target_no}/{total}")
            continue
        tgt = exports[target_no - 1]

        s_before = list(tgt.get("SerializationBeforeSerializationDependencies", [])) if isinstance(tgt.get("SerializationBeforeSerializationDependencies"), list) else []
        c_before = list(tgt.get("CreateBeforeCreateDependencies", [])) if isinstance(tgt.get("CreateBeforeCreateDependencies"), list) else []
        oi_before = tgt.get("OuterIndex", None)

        ref_after = list(referrers)
        tgt["SerializationBeforeSerializationDependencies"] = ref_after
        tgt["CreateBeforeCreateDependencies"] = ref_after
        uniq = s2_dedup_keep_order(ref_after)
        tgt["OuterIndex"] = uniq[0] if len(uniq) == 1 else 2

        oi_before_str = f"[{oi_before}]" if oi_before is not None else "[]"
        oi_after_str = f"[{tgt.get('OuterIndex')}]"

        block = []
        block.append(f" - 回填到被引用 export#{target_no}:")
        block.append(f"     SBS        {s2__fmt_list(s_before)} -> {s2__fmt_list(tgt['SerializationBeforeSerializationDependencies'])}")
        block.append(f"     CBC        {s2__fmt_list(c_before)} -> {s2__fmt_list(tgt['CreateBeforeCreateDependencies'])}")
        block.append(f"     OuterIndex {oi_before_str} -> {oi_after_str}")
        backfill_blocks.append('\n'.join(block))

    # 5) 终态修正（命中 JHExt 且被三类引用）
    hits = sorted(set(referenced_by.keys()) & set(jhext_only_set))
    for tno in hits:
        if not (1 <= tno <= total):
            lines.append(f"  - 警告：命中JHExt但目标越界 target_no={tno}/{total}")
            continue
        tgt = exports[tno - 1]
        s_before = list(tgt.get("SerializationBeforeSerializationDependencies", [])) if isinstance(tgt.get("SerializationBeforeSerializationDependencies"), list) else []
        c_before = list(tgt.get("CreateBeforeCreateDependencies", [])) if isinstance(tgt.get("CreateBeforeCreateDependencies"), list) else []
        oi_before = tgt.get("OuterIndex", None)

        s_after = list(s_before)
        c_after = list(c_before)
        if 2 not in s_after: s_after.append(2)
        if 2 not in c_after: c_after.append(2)

        tgt["SerializationBeforeSerializationDependencies"] = s_after
        tgt["CreateBeforeCreateDependencies"] = c_after
        tgt["OuterIndex"] = 2

        if s_after != s_before or c_after != c_before or oi_before != 2:
            oi_before_str = f"[{oi_before}]" if oi_before is not None else "[]"
            block = []
            block.append(f" - 终态修正 export#{tno}（命中JHExt，强制含2 & OI=2）:")
            block.append(f"     SBS        {s2__fmt_list(s_before)} -> {s2__fmt_list(s_after)}")
            block.append(f"     CBC        {s2__fmt_list(c_before)} -> {s2__fmt_list(c_after)}")
            block.append(f"     OuterIndex {oi_before_str} -> [2]")
            backfill_blocks.append('\n'.join(block))

    # 5B) UIData 终态修正
    ui_target = s2_collect_ui_data_target(exports[1])
    if ui_target is not None and 1 <= ui_target <= total:
        tgt = exports[ui_target - 1]
        s_before = list(tgt.get("SerializationBeforeSerializationDependencies", [])) if isinstance(tgt.get("SerializationBeforeSerializationDependencies"), list) else []
        c_before = list(tgt.get("CreateBeforeCreateDependencies", [])) if isinstance(tgt.get("CreateBeforeCreateDependencies"), list) else []
        oi_before = tgt.get("OuterIndex", None)

        need_fix = (s_before != [2]) or (c_before != [2]) or (oi_before != 2)
        if need_fix:
            tgt["SerializationBeforeSerializationDependencies"] = [2]
            tgt["CreateBeforeCreateDependencies"] = [2]
            tgt["OuterIndex"] = 2

            oi_before_str = f"[{oi_before}]" if oi_before is not None else "[]"
            block = []
            block.append(f" - 终态修正 export#{ui_target}（UIData 引用，设为[2] & OI=2）:")
            block.append(f"     SBS        {s2__fmt_list(s_before)} -> [2]")
            block.append(f"     CBC        {s2__fmt_list(c_before)} -> [2]")
            block.append(f"     OuterIndex {oi_before_str} -> [2]")
            backfill_blocks.append('\n'.join(block))

    # 6) JHEx-only（且不被三类引用，且不是 UIData 指向）
    refed_set = set(referenced_by.keys())
    ui_exclude = {ui_target} if (ui_target is not None) else set()
    jhex_only_targets = sorted((set(jhext_only_set) - refed_set) - ui_exclude)
    for tno in jhex_only_targets:
        if not (2 <= tno <= total):
            continue
        tgt = exports[tno - 1]

        s_before = list(tgt.get("SerializationBeforeSerializationDependencies", [])) if isinstance(tgt.get("SerializationBeforeSerializationDependencies"), list) else []
        c_before = list(tgt.get("CreateBeforeCreateDependencies", [])) if isinstance(tgt.get("CreateBeforeCreateDependencies"), list) else []
        oi_before = tgt.get("OuterIndex", None)

        s_after = [2]; c_after = [2]
        tgt["SerializationBeforeSerializationDependencies"] = s_after
        tgt["CreateBeforeCreateDependencies"] = c_after
        tgt["OuterIndex"] = 2

        oi_before_str = f"[{oi_before}]" if oi_before is not None else "[]"
        block = []
        block.append(f" - 终态修正 export#{tno}（仅JHExt，设为[2] & OI=2）:")
        block.append(f"     SBS        {s2__fmt_list(s_before)} -> {s2__fmt_list(s_after)}")
        block.append(f"     CBC        {s2__fmt_list(c_before)} -> {s2__fmt_list(c_after)}")
        block.append(f"     OuterIndex {oi_before_str} -> [2]")
        backfill_blocks.append('\n'.join(block))

    # 7) 弃用统计
    all_candidates = set(range(3, total + 1))
    deprecated = sorted(all_candidates - refed_set - set(jhext_only_set) - ui_exclude)
    if deprecated:
        lines.append(f"[弃用] 未被三类引用且不在JHExt（从export#3起）：{deprecated}")

    return lines, backfill_blocks, self_ref_exports, recursive_parent_self_ref_exports

def s2_write_full_report_if_needed(all_lines: List[str], out_dir: str) -> str:
    try:
        os.makedirs(out_dir, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join(out_dir, f"report_{ts}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(all_lines))
        return path
    except Exception as e:
        print(f"[写报告失败] {e}")
        return ""

# ======================================================================
# 主流程：统一输入/输出，逐文件执行 S1 → S2
# ======================================================================

def process_one_file_unified(src_path: str, out_path: str) -> None:
    print(f"\n[处理] {src_path}")
    # 读取源
    data = _load_json(src_path)

    # 备份（如开启且覆盖）
    if out_path == src_path:
        _maybe_backup(src_path)

    # ---------- S1 ----------
    s1_logs = s1_process_data_inplace(data, src_path=src_path)

    # 先按策略写出 S1 结果（S2 将以此为输入继续加工）
    s1_out_path = out_path
    _save_json(data, s1_out_path)
    print(f"[S1] 已写回：{s1_out_path}")

    # --- 先打印 S1 报告 ---
    print("=== S1 处理报告 ===")
    for ln in s1_logs:
        print(ln)

    # 与 S2 开头之间空一行（满足“换行 1 次”）
    print()

    # ---------- S2 ----------
    S2_WARNINGS.clear()
    doc = _load_json(s1_out_path)  # 以 S1 结果为输入
    lines, backfills, self_ref_exports, recursive_parent_self_ref_exports = s2_process_data_inplace(doc)

    # --- 再打印 S2 报告 ---
    print("=== S2 处理报告 ===")
    for ln in lines:
        print(ln)
    if backfills:
        print(f"[回填统计] 共 {len(backfills)} 个（仅显示前 3 个）")
        for blk in backfills[:3]:   # 只预览前 3 个
            print(blk)
    else:
        print("[回填统计] 0 个")

    print("\n=== S2 警告汇总 ===")
    has_warning = False

    if S2_WARNINGS:
        has_warning = True
        for w in S2_WARNINGS:
            print(w)

    if self_ref_exports:
        has_warning = True
        print(f"[自指警告] 文件存在三类结构直接自指：{src_path}")
        print(f"[自指警告] 直接自指导出序号：{self_ref_exports}")

    if recursive_parent_self_ref_exports:
        has_warning = True
        print(f"[递归自指警告] 文件存在母结构递归型自指：{src_path}")
        print(f"[递归自指警告] 命中的母结构序号：{recursive_parent_self_ref_exports}")

    if not has_warning:
        print("无警告")

    # 可选：写完整报告（S1→S2 顺序；完整报告仍可包含全部回填）
    if S2_WRITE_FULL_REPORT:
        all_lines = []
        all_lines.append("=== S1 处理报告 ===")
        all_lines.extend(s1_logs)
        all_lines.append("=== S2 处理报告 ===")
        all_lines.extend(lines)
        if backfills:
            all_lines.append(f"[回填统计] 共 {len(backfills)} 个")
            all_lines.extend(backfills)  # 完整报告保留全部，如需也改成前3个可把这一行切片为 [:3]
        all_lines.append("\n=== 警告汇总 ===")
        has_warning_in_report = False

        if S2_WARNINGS:
            has_warning_in_report = True
            all_lines.extend(S2_WARNINGS)

        if self_ref_exports:
            has_warning_in_report = True
            all_lines.append(f"[自指警告] 文件存在三类结构自指：{src_path}")
            all_lines.append(f"[自指警告] 自指导出序号：{self_ref_exports}")

        if recursive_parent_self_ref_exports:
            has_warning_in_report = True
            all_lines.append(f"[递归自指警告] 文件存在母结构递归型自指：{src_path}")
            all_lines.append(f"[递归自指警告] 命中的母结构序号：{recursive_parent_self_ref_exports}")

        if not has_warning_in_report:
            all_lines.append("无警告")
        report_path = s2_write_full_report_if_needed(all_lines, str(UNIFIED_OUTPUT_DIR))
        if report_path:
            print(f"\n[已写入完整报告] {report_path}")

    # 最终写出（S2 结果）
    final_out = out_path
    _save_json(doc, final_out)
    print(f"[完成] 已写回：{final_out}")

def main():
    pairs = _gather_targets()
    if not pairs:
        print("[错误] 未找到可处理的 JSON。")
        return

    print(f"[模式] 混合扫描（目录/单文件），本次处理 {len(pairs)} 个文件。")
    for i, (src, outp) in enumerate(pairs, 1):
        print("\n" + "=" * 80)
        print(f"[{i}/{len(pairs)}] {src} -> {outp}")
        process_one_file_unified(src, outp)
    print("\n[完成] 所有文件已处理。")

if __name__ == "__main__":
    main()