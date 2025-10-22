# -*- coding: utf-8 -*-
"""
功能：从“文件夹1”搬运到“文件夹2_1/2_2”的同名文件，并同步补齐 NameMap 头部条目。
支持“整合形式”输入
"""
from __future__ import annotations
import json
import os
import re
import math
import subprocess
from pathlib import Path
from typing import List, Dict, Any, Tuple, Iterable, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

# 1) 基础路径（源）
SRC_DIR  = r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_XTZH\Wandering_Sword\Content\JH\Tables"

# 可选的目标路径1
DST_DIR1 = r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_1\Wandering_Sword\Content\JH\Tables"
# 可选的目标路径2（与目标1可以相同）
USE_DST2 = True
DST_DIR2 = r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_2\Wandering_Sword\Content\JH\Tables"

# 2) 文件扩展名（所有表统一使用）
FILE_EXT  = ".json"

# 3) 分流输入：ID_INPUT1 -> 写入 DST_DIR1；ID_INPUT2 -> 写入 DST_DIR2
#    仅支持“整合形式”（dict）。即使只有一个文件也写成 {"buffs":"[...]"}。
ID_INPUT1: Dict[str, str] = {
    "buffs":  "[9990-]",
    "skills": "[999-]",
}

ID_INPUT2: Dict[str, str] = {
    #"items":           "[1000248-]",
    #"NPCs":            "[20259105]",
    #"Quests":          "[2591003]",
    #"RandActionPools": "[2025994-]",
}
# 3.5) 屏蔽区（对各文件独立）：最终参与的 ID = 输入区 − 屏蔽区
EXCLUDE_INPUT1: Dict[str, str] = {
    "buffs":  "[]",
    "skills": "[]",
}
EXCLUDE_INPUT2: Dict[str, str] = {
    "items":           "[1000248-3008095]",
    "NPCs":            "[]",
    "Quests":          "[]",
    "RandActionPools": "[]",
}

# 4) 重复策略（写入目标同名文件前检查是否已有同 ID）
OVERWRITE_IF_DUP = True    # True：覆盖写入；False：跳过该重复项，不写入

# 5) 是否在全部写入完成后，就地把刚写入的 .json 转为 .uasset
# 并行策略核心配置
MAX_CONVERT_WORKERS: int | None = None  # None=自动

CONVERT_TO_UASSET = True  # True=转换；False=不转换（默认）
EXE = Path(r"D:\Unreal_tools\UAssetGUI.exe")
# 记录本轮写过的目标 JSON 文件（去重后批量转换）
_WRITTEN_JSONS: List[str] = []  # NEW

# 6) 备份开关：对目标文件写入前进行 .bak 备份
MAKE_BACKUP = False

# 7) 严格路径检查：若 Export/Table/Data 路径不符则报错
STRICT_SCHEMA = True

# ====================== 工具函数 ======================
# ==== 控制台颜色（仅用于转换结果的提示字样/文件名）====
ANSI_YELLOW = "\033[33m"
ANSI_RESET  = "\033[0m"

def _yellow(s: str) -> str:
    return f"{ANSI_YELLOW}{s}{ANSI_RESET}"

def run_utf8(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", check=False)
    except UnicodeDecodeError:
        p = subprocess.run(cmd, capture_output=True)
        p.stdout = p.stdout.decode("utf-8", "replace"); p.stderr = p.stderr.decode("utf-8", "replace")
        return p

def _fix_trailing_commas(text: str) -> str:
    """删除 JSON 中出现在 ] 或 } 之前的多余逗号（不进入字符串）。"""
    out = []
    i, n = 0, len(text)
    in_str = False
    esc = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue

        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue

        if ch == ',':
            # 前瞻：跳过空白，看下一个是不是 ] 或 }
            j = i + 1
            while j < n and text[j] in ' \t\r\n':
                j += 1
            if j < n and text[j] in '}]':
                # 跳过这个逗号（不写入 out）
                i += 1
                continue

        out.append(ch)
        i += 1
    return ''.join(out)

def read_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        s = f.read()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        # 回退：清理尾逗号后再试一次
        s2 = _fix_trailing_commas(s)
        try:
            data = json.loads(s2)
            print(f"[警告] {path} 含非法尾逗号，已自动修正后解析。")
            return data
        except Exception:
            # 二次失败则抛出原错误，便于你按行列去修
            raise

def write_json(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def ensure_backup(path: str) -> None:
    if not MAKE_BACKUP:
        return
    if os.path.exists(path):
        bak = path + ".bak"
        with open(path, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())

def get_table_data(root: dict) -> list:
    """
    兼容两种常见结构：
    A) Exports[0]["Table"][0]["Data"]   （Table 是列表）
    B) Exports[0]["Table"]["Data"]      （Table 是字典）
    同时对 Data 键名做宽松兜底（Data / Rows / Items）。
    """
    try:
        exports = root["Exports"]
        if not isinstance(exports, list) or not exports:
            raise RuntimeError("Exports 不是非空列表")

        table_node = exports[0].get("Table")
        if table_node is None:
            raise RuntimeError("缺少键 Table")

        if isinstance(table_node, list):
            if not table_node:
                raise RuntimeError("Table 是空列表")
            table_node = table_node[0]
            if not isinstance(table_node, dict):
                raise RuntimeError("Table[0] 不是字典")
        elif not isinstance(table_node, dict):
            raise RuntimeError("Table 既不是列表也不是字典")

        data = (
            table_node.get("Data")
            or table_node.get("Rows")
            or table_node.get("Items")
        )
        if not isinstance(data, list):
            raise RuntimeError("未找到 Data（或同义键）列表")

        return data

    except Exception as e:
        if STRICT_SCHEMA:
            raise RuntimeError(f"未找到 Exports/Table/Data 路径或结构异常：{e}")
        return []

def get_namemap(root: Dict[str, Any]) -> List[str]:
    nm = root.get("NameMap")
    if isinstance(nm, list):
        return nm
    # 宽松别名兜底
    for alt in ("Names", "NameList"):
        nm = root.get(alt)
        if isinstance(nm, list):
            return nm
    if STRICT_SCHEMA:
        raise RuntimeError("未找到 NameMap（或不是列表）")
    return []

def set_namemap(root: Dict[str, Any], nm: List[str]) -> None:
    root["NameMap"] = nm

def item_id_str(item: Dict[str, Any]) -> str:
    # Buff/Skill 代码段的 ID 存在 item["Name"]，为字符串
    return str(item.get("Name"))

def find_slice_by_id_bounds(
    data: List[Dict[str, Any]],
    start_id: Optional[str],
    end_id: Optional[str]
) -> List[Dict[str, Any]]:
    """
    片段模式（含半开端）：
    - start_id/end_id 任意一端可为 None：
        start_id=None 表示表头；end_id=None 表示表尾
    - 若指定的一端在表中找不到，则按表头/表尾兜底（容错）
    - 若两端都 None：返回空列表（没有约束就不选）
    - 若 start 在 end 之后，会自动互换
    """
    if start_id is None and end_id is None:
        return []

    # 找 start 索引
    if start_id is None:
        s_idx = 0
    else:
        s_idx = None
        for i, it in enumerate(data):
            if item_id_str(it) == start_id:
                s_idx = i
                break
        if s_idx is None:
            s_idx = 0  # 容错兜底：没找到就从表头

    # 找 end 索引
    if end_id is None:
        e_idx = len(data) - 1
    else:
        e_idx = None
        for i, it in enumerate(data):
            if item_id_str(it) == end_id:
                e_idx = i
                break
        if e_idx is None:
            e_idx = len(data) - 1  # 容错兜底：没找到就到表尾

    if s_idx > e_idx:
        s_idx, e_idx = e_idx, s_idx

    return data[s_idx:e_idx+1]

def _inject_blank_line_for_items_json(path: str) -> None:
    """把 NameMap 里作为元素的 '\\r\\n' / '\\n' / '\\r' 删除，并在 JSON 文本中留下**恰好一行**空白（只用于 items），同时统一空行后的缩进为两个空格。"""
    try:
        txt = Path(path).read_text(encoding="utf-8")

        # 中间情形：逗号后留一空行，并把下一项缩进设为两个 Tab
        txt = re.sub(
            r',\s*"(?:\\r\\n|\\n|\\r)"\s*,\s*\r?\n[ \t]*',
            ',\n\n\t\t',  # ← 两个 Tab
            txt
        )

        # 开头情形：方括号后留一空行，并把第一项缩进设为两个 Tab
        txt = re.sub(
            r'\[\s*"(?:\\r\\n|\\n|\\r)"\s*,\s*\r?\n[ \t]*',
            '[\n\n\t\t',  # ← 两个 Tab
            txt
        )

        # 结尾情形：
        # ..., "\r\n" ] -> 结尾前留一行空白（无需固定缩进）
        txt = re.sub(
            r',\s*"(?:\\r\\n|\\n|\\r)"\s*\]',
            '\n\n]',
            txt
        )

        # 收尾：把**两行及以上**连续空白统统压成**恰好一行**空白
        txt = re.sub(r'(?:\r?\n[ \t]*){3,}', '\n\n', txt)

        Path(path).write_text(txt, encoding="utf-8")
    except Exception:
        pass

def parse_list_expr_to_ops(expr: str):
    """
    将形如 "[999,2593001,999-2025999,999-, -2025999]" 解析为操作序列：
    - {'type':'id','value':'999'}
    - {'type':'slice','start':'999','end':'2025999'}
    - {'type':'slice','start':'999','end':None}
    - {'type':'slice','start':None,'end':'2025999'}
    注意：不做数值展开，'a-b' 被视为“片段遍历”（含半开端）。
    """
    s = expr.strip()
    if not (s.startswith("[") and s.endswith("]")):
        raise ValueError("列表模式需以 [ ] 包裹")
    inner = s[1:-1].strip()
    if not inner:
        return []

    ops = []
    parts = [t.strip() for t in inner.split(",") if t.strip()]
    for p in parts:
        if "-" in p:
            a, b = [q.strip() for q in p.split("-", 1)]
            a_val = None if a == "" else a
            b_val = None if b == "" else b
            # 校验数字（允许 None）
            if a_val is not None and not a_val.isdigit():
                raise ValueError(f"范围 '{p}' 左端 '{a_val}' 不是纯数字")
            if b_val is not None and not b_val.isdigit():
                raise ValueError(f"范围 '{p}' 右端 '{b_val}' 不是纯数字")
            # 若两端都为数字且 a>b，交换
            if a_val is not None and b_val is not None and int(a_val) > int(b_val):
                a_val, b_val = b_val, a_val
            ops.append({"type": "slice", "start": a_val, "end": b_val})
        else:
            if not p.isdigit():
                raise ValueError(f"ID '{p}' 不是纯数字")
            ops.append({"type": "id", "value": p})
    return ops

def _expand_ids_for_namemap(src_data: List[Dict[str, Any]], expr: str) -> List[str]:
    """
    仅用于 NameMap：
    - 若是“列表/混合”表达式（如 "[a,b,c-d]"），严格按**输入顺序**依次遍历并收集真实存在的ID（保序去重）。
    - 若是“区间/单值”表达式（如 "A-B"、"A-"、"-B"、"A"），按源表顺序做过滤，与原逻辑一致。
    """
    s = (expr or "").strip()
    if not s:
        return []

    # 统一成列表语法便于模式判定（不改变原有表达式能力）
    expr_norm = s if (s.startswith("[") and s.endswith("]")) else s

    # 根据已有判定规则选择路径
    try:
        mode = id_input_mode(expr_norm)
    except Exception:
        # 回退：无法识别时返回空
        return []

    # —— 列表/混合：按输入顺序遍历 —— #
    if mode == "list":
        ops = parse_list_expr_to_ops(expr_norm)
        if not ops:
            return []
        items = collect_items_by_ops(src_data, ops)  # 已按“输入顺序”拼接 + 保序去重
        out: List[str] = []
        seen = set()
        for it in items:
            iid = item_id_str(it)
            if iid and iid not in seen:
                seen.add(iid)
                out.append(iid)
        return out

    # —— 区间 或 单值：沿用原先“按源表顺序的过滤语义” —— #
    # 为了保持你现有写法兼容性，这里复用解析器，构造成离散集 + 区间过滤器
    # 注意：此分支与原版行为一致（只是在函数内实现方式更直观）
    if not (expr_norm.startswith("[") and expr_norm.endswith("]")):
        expr_norm = f"[{expr_norm}]"
    ops = parse_list_expr_to_ops(expr_norm)

    discrete = {op["value"] for op in ops if op["type"] == "id"}
    ranges: List[Tuple[Optional[int], Optional[int]]] = []
    for op in ops:
        if op["type"] == "slice":
            a = int(op["start"]) if op.get("start") and op["start"].isdigit() else None
            b = int(op["end"])   if op.get("end")   and op["end"].isdigit()   else None
            if a is not None and b is not None and a > b:
                a, b = b, a
            ranges.append((a, b))

    def _hit(id_str: str) -> bool:
        if id_str in discrete:
            return True
        if id_str.isdigit():
            x = int(id_str)
            for a, b in ranges:
                if (a is None or x >= a) and (b is None or x <= b):
                    return True
        return False

    out: List[str] = []
    seen = set()
    for it in src_data:                 # ← 按源表顺序扫描（保持你原有区间语义）
        iid = item_id_str(it)
        if iid and _hit(iid) and iid not in seen:
            seen.add(iid)
            out.append(iid)
    return out

def _build_exclude_checker(expr: str):
    """把屏蔽表达式编译成 is_excluded(id_str)->bool；空或[]恒返回 False。"""
    s = (expr or "").strip()
    if not s or s == "[]":
        return lambda _id: False

    ops = parse_list_expr_to_ops(s)
    discrete = {op["value"] for op in ops if op["type"] == "id"}
    ranges: List[Tuple[Optional[int], Optional[int]]] = []
    for op in ops:
        if op["type"] == "slice":
            a = int(op["start"]) if op.get("start") and op["start"].isdigit() else None
            b = int(op["end"])   if op.get("end")   and op["end"].isdigit()   else None
            ranges.append((a, b))

    def _is_excluded(id_str: str) -> bool:
        if id_str in discrete:
            return True
        if not id_str.isdigit():
            return False
        x = int(id_str)
        for a, b in ranges:
            if (a is None or x >= a) and (b is None or x <= b):
                return True
        return False

    return _is_excluded

def collect_items_by_ops(data: List[Dict[str, Any]], ops: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    根据操作序列收集条目：
    - {'type':'id','value':X}：只取首个 Name==X 的项
    - {'type':'slice','start':A|None,'end':B|None}：取“从 A 到 B”的连续片段（含端点；None 表示表头/表尾）
    多个操作按给定顺序拼接；若片段与单点有重叠，做保序去重。
    """
    picked: List[Dict[str, Any]] = []
    seen_ids = set()

    def _append(item):
        iid = item_id_str(item)
        if iid not in seen_ids:
            seen_ids.add(iid)
            picked.append(item)

    for op in ops:
        if op["type"] == "id":
            tgt = op["value"]
            for it in data:
                if item_id_str(it) == tgt:
                    _append(it)
                    break
        else:  # slice
            seg = find_slice_by_id_bounds(data, op.get("start"), op.get("end"))
            for it in seg:
                _append(it)
    return picked

def _base_of(full_path: str) -> str:
    # 形如 "/Game/.../T_Skill891.T_Skill891" -> "/Game/.../T_Skill891"
    if not isinstance(full_path, str) or "." not in full_path:
        return full_path or ""
    return full_path.rsplit(".", 1)[0]

def extract_paths_generic(item: Dict[str, Any], extra_icon_fields: List[str]) -> Tuple[str, str, str, List[Tuple[str,str]]]:
    """
    通用提取器：
    返回 (idstr, bp_base, bp_full, icons) 其中 icons 为 [(icon_base, icon_full), ...]
    extra_icon_fields: 需要额外提取的 Icon 字段名（除标准 "Icon" 之外）
    """
    idstr = item_id_str(item)
    value_list = item.get("Value", [])
    bp_full = ""
    icon_full_by_name: Dict[str, str] = {}

    for v in value_list:
        nm = v.get("Name")
        if nm == "Blueprint":
            try:
                bp_full = v["Value"]["AssetPath"]["AssetName"]
            except Exception:
                pass
        elif nm == "Icon" or nm in extra_icon_fields:
            try:
                icon_full_by_name[nm] = v["Value"]["AssetPath"]["AssetName"]
            except Exception:
                icon_full_by_name[nm] = ""

    bp_base = _base_of(bp_full)

    icons_out: List[Tuple[str,str]] = []
    # 始终按固定顺序组织：Icon + extra_icon_fields（保持字段顺序稳定）
    order = ["Icon"] + extra_icon_fields
    for key in order:
        full = icon_full_by_name.get(key, "")
        base = _base_of(full)
        icons_out.append((base, full))

    return idstr, bp_base, bp_full, icons_out

def extract_martial_types(item: Dict[str, Any]) -> List[str]:
    """
    在 skills 的条目里查找：
    {
      "$type": "...ArrayPropertyData...",
      "ArrayType": "NameProperty",
      "Name": "MartialTypes",
      "Value": [ { "$type": "...NamePropertyData...", "Value": "XTZH_Q" }, ... ]
    }
    返回像 ["XTZH_Q", ...] 的列表；忽略空值/None。
    """
    out: List[str] = []
    for v in item.get("Value", []):
        if (
            v.get("Name") == "MartialTypes"
            and isinstance(v.get("Value"), list)
            and v.get("ArrayType") == "NameProperty"
        ):
            for elem in v["Value"]:
                val = elem.get("Value")
                if isinstance(val, str) and val and val != "None":
                    out.append(val)
    return out

def _is_buff_icon_path(p: str) -> bool:
    return isinstance(p, str) and "/Icon/Buff/" in p
def build_namemap_inserts_buffs(items: List[Dict[str, Any]]) -> List[str]:
    """
    buffs NameMap 写入顺序（更新）：
        ID,
        Blueprint基础,
        Blueprint完整(_C),
        Icon条目：
          - 若 Icon 位于 /Icon/Buff/ 目录：写入 基础 + ".Buff"（例如 /.../Buff_200019.Buff）
          - 其他情况：只写 Icon 完整（例如 /.../T_Buff_200019.T_Buff_200019）
    """
    flat: List[str] = []
    for it in items:
        idstr, bp_base, bp_full, icons = extract_paths_generic(it, extra_icon_fields=[])
        icon_base, icon_full = icons[0] if icons else ("", "")
        # /Icon/Buff/ 用“基础.Buff”，其他用“完整”
        icon_entry = f"{icon_base}.Buff" if _is_buff_icon_path(icon_full or icon_base) else (icon_full or icon_base)
        flat.extend([idstr, bp_base, bp_full, icon_entry])
    return unique_preserve_order(flat)

def build_namemap_inserts_skills(items: List[Dict[str, Any]]) -> List[str]:
    """
    skills NameMap 写入顺序（更新）：
        ID,
        Blueprint基础,
        Blueprint完整(_C),
        Icon基础,             Icon完整,
        LittleIcon基础,       LittleIcon完整,
        UltimateSkillIcon完整（不再写基础）,
        MartialTypes各值（如：XTZH_Q, …）
    """
    flat: List[str] = []
    for it in items:
        idstr, bp_base, bp_full, icons = extract_paths_generic(
            it, extra_icon_fields=["LittleIcon", "UltimateSkillIcon"]
        )
        # icons 顺序：Icon, LittleIcon, UltimateSkillIcon
        flat.append(idstr)
        flat.append(bp_base)
        flat.append(bp_full)
        for idx, (base, full) in enumerate(icons):
            if idx < 2:         # Icon、LittleIcon：基础+完整
                flat.append(base)
                flat.append(full)
            else:               # UltimateSkillIcon：仅完整
                flat.append(full)

        # 追加 MartialTypes 的取值
        mt_vals = extract_martial_types(it)
        flat.extend(mt_vals)

    return unique_preserve_order(flat)

# ====== items 的 NameMap 硬编码库（需要补齐的条目；可留空）======
ITEMS_NAMEMAP_HARDCODED: list[str] = [
    "1000248",
    "1008095",
    "1100406",
    "1100407",
    "1100421",
    "1100422",
    "1100423",
    "1100434",
    "1100436",
    "1100444",
    "1100447",
    "1100448",
    "1100449",
    "1101000",
    "1101001",
    "1101003",
    "1101004",
    "1101006",
    "1101007",
    "1101009",
    "1105001",
    "1105028",
    "1105035",
    "1200001",
    "1200002",
    "1200003",
    "1200004",
    "1200005",
    "1200006",
    "1200007",
    "1200008",
    "1200009",
    "1200011",
    "1200013",
    "1200014",
    "1200016",
    "1200017",
    "1200019",
    "1200021",
    "1200023",
    "1200025",
    "1200026",
    "1200027",
    "1200030",
    "2008095",
    "3008095",
    "/Game/JH/Skills/0_BPBuff/GE_YGPJ.GE_YGPJ_C",
    "/Game/JH/UI/Icon/Buff/Buff_200001.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200002.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200003.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200004.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200005.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200006.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200007.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200008.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200009.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200011.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200013.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200014.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200016.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200017.Buff",
    "/Game/JH/UI/Icon/Buff/Buff_200019.Buff",
    "/Game/JH/UI/Icon/Buff/EDBuff_01.EDBuff",
    "/Game/JH/UI/Icon/Buff/EDBuff_01.EDBuff_01",
    "/Game/JH/UI/Icon/Buff/EDBuff_09.EDBuff",
    "/Game/JH/UI/Icon/Buff/EDBuff_09.EDBuff_09",
    "/Game/JH/UI/Icon/Buff/EDBuff_10.EDBuff",
    "/Game/JH/UI/Icon/T_Skill134.T_Skill134",
    "/Game/JH/UI/Icon/T_Skill232.T_Skill232",
    "/Game/JH/UI/Icon/T_Skill304.T_Skill304",
    "/Game/JH/UI/Icon/T_Skill441.T_Skill441",
    "/Game/JH/UI/Icon/T_Skill471.T_Skill471",
    "/Game/JH/UI/Icon/T_Skill472.T_Skill472",
    "/Game/JH/UI/Icon/T_Skill751.T_Skill751",
    "/Game/JH/UI/Icon/T_Skill807.T_Skill807",
    "/Game/JH/UI/Icon/T_Skill836.T_Skill836",
    "/Game/JH/UI/Icon/T_Skill839.T_Skill839",
    "/Game/JH/UI/Icon/T_Skill857.T_Skill857",
    "/Game/JH/UI/Icon/T_Skill880.T_Skill880",
    "/Game/JH/UI/Icon/T_Skill885.T_Skill885",
    "/Game/JH/UI/Icon/T_Skill888.T_Skill888",
]

def _base_dot_base(path_base: str) -> str:
    """把基础路径 '/A/B/C' 变成 '/A/B/C.C'；基础为空则返回空串。"""
    if not path_base:
        return ""
    tail = path_base.rsplit("/", 1)[-1]
    return f"{path_base}.{tail}"

def build_namemap_inserts_items(items: List[Dict[str, Any]]) -> List[str]:
    """
    items 的 NameMap 需要补齐（按顺序写入，随后再与目标去重对比）：
      1) 读取得到：ID + Icon基础 + Icon基础.基础
      2) 硬编码得到：ITEMS_NAMEMAP_HARDCODED 列表里的条目
      3) 一行换行：'\n'
    """
    got: List[str] = []
    for it in items:
        idstr, _bp_base, _bp_full, icons = extract_paths_generic(it, extra_icon_fields=[])
        icon_base, _icon_full = icons[0] if icons else ("", "")
        # 只用“基础 + 基础.基础”
        got.append(idstr)
        got.append(icon_base)
        got.append(_base_dot_base(icon_base))

    # 顺序：读取 -> 硬编码 -> 换行；最后再做去重（保持首次出现顺序）
    merged = got + list(ITEMS_NAMEMAP_HARDCODED) + ["\r\n"]
    return unique_preserve_order(merged)

def build_namemap_inserts_npcs(items: List[Dict[str, Any]]) -> List[str]:
    # 只把条目的 Name（即 ID 字符串）塞进 NameMap
    return unique_preserve_order([item_id_str(it) for it in items if item_id_str(it)])

def build_namemap_inserts_quests(items: List[Dict[str, Any]]) -> List[str]:
    """
    Quests 的 NameMap 需要补齐：
      - ID
      - Blueprint 基础路径（去掉 .资产名 后的包路径）
      - Blueprint 完整路径（含末尾 _C）
    """
    flat: List[str] = []
    for it in items:
        idstr, bp_base, bp_full, _icons = extract_paths_generic(it, extra_icon_fields=[])
        flat.extend([idstr, bp_base, bp_full])
    return unique_preserve_order(flat)

def build_namemap_inserts_randactionpools(items: List[Dict[str, Any]]) -> List[str]:
    return build_namemap_inserts_npcs(items)

def unique_preserve_order(seq: Iterable[str]) -> List[str]:
    seen = set()
    out = []
    for s in seq:
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out

def apply_namemap_prepend(root: Dict[str, Any], new_entries: List[str]) -> int:
    """
    将 new_entries 去重后，与目标 NameMap 对比，剔除已存在的项，仅把“目标中不存在”的项插到 NameMap 头部。
    特别处理：先清理目标中残留的换行 token（'\r\n' / '\n' / '\r'），
    以保证当本次 new_entries 末尾含换行 token 时，空行一定出现在“本次写入块”的结尾处。
    返回实际插入的数量。
    """
    nm = get_namemap(root)

    # ——关键修复：清理目标里旧的换行 token，避免“把新换行判定为重复而丢弃”——
    NL_TOKENS = {"\r\n", "\n", "\r"}
    nm = [x for x in nm if x not in NL_TOKENS]

    nm_set = set(nm)
    # 仅保留“目标中不存在”的项，保持 new_entries 的先后顺序
    to_add = [e for e in new_entries if e and e not in nm_set]
    if not to_add:
        return 0

    set_namemap(root, to_add + nm)
    return len(to_add)

def id_input_mode(s: str) -> str:
    """
    判定单文件 ID 表达式是哪种模式：
    - "slice": "A-B" / "A-" / "-B"
    - "list" : "[ ... ]"
    - "single": "A"
    """
    s = s.strip()
    if s.startswith("[") and s.endswith("]"):
        return "list"
    # 允许半开端
    if re.fullmatch(r"\d+\s*-\s*\d+|\d+\s*-\s*|-\s*\d+", s):
        return "slice"
    if re.fullmatch(r"\d+", s):
        return "single"
    raise ValueError("无法识别的 ID 输入格式。允许：'A-B'、'A-'、'-B'、'[a,b,c-d]'、'A'")

# ====================== 主流程（支持多文件） ======================

def _select_items_by_expr(src_data: List[Dict[str, Any]], expr: str) -> List[Dict[str, Any]]:
    """按单文件表达式选择 items。"""
    mode = id_input_mode(expr)
    if mode == "slice":
        a_raw, b_raw = [t.strip() for t in expr.split("-", 1)]
        a = None if a_raw == "" else a_raw
        b = None if b_raw == "" else b_raw
        # 若两端数字且 a>b，交换
        if a is not None and b is not None and a.isdigit() and b.isdigit() and int(a) > int(b):
            a, b = b, a
        items = find_slice_by_id_bounds(src_data, a, b)
        if not items:
            print(f"[警告] 片段模式未命中：{a or ''}~{b or ''}")
            return []
        first_id = item_id_str(items[0])
        last_id  = item_id_str(items[-1])
        print(f"[信息] 片段模式：{a or 'HEAD'}~{b or 'TAIL'} 命中 {len(items)} 项；首尾 {first_id}->{last_id}")
        return items
    elif mode == "list":
        ops = parse_list_expr_to_ops(expr)
        if not ops:
            print("[警告] 列表模式：未解析到任何操作")
            return []
        items = collect_items_by_ops(src_data, ops)
        if not items:
            print("[警告] 列表模式：在源表中未找到任何匹配ID/片段")
            return []
        print(f"[信息] 列表模式：操作数={len(ops)}，命中 {len(items)} 项")
        return items
    else:  # single
        tid = expr.strip()
        items = [it for it in src_data if item_id_str(it) == tid]
        if not items:
            print(f"[警告] 单ID未命中：{tid}")
            return []
        print(f"[信息] 单ID命中：{tid}")
        return items

def _process_one_file(stem: str, id_expr: str, dst_dir: str, exclude_expr: str = "[]") -> None:
    """处理一个文件基名（如 buffs / skills / items / NPCs / Quests / RandActionPools）。"""
    stem_norm = stem.lower()  # 大小写无关
    src_path = os.path.join(SRC_DIR,  stem_norm + FILE_EXT)
    dst_path = os.path.join(dst_dir, stem_norm + FILE_EXT)

    # 改动：不存在就打印警告并跳过，不抛异常
    if not os.path.exists(src_path):
        print(f"[跳过] {stem}：源文件不存在 -> {src_path}")
        return
    if not os.path.exists(dst_path):
        print(f"[跳过] {stem}：目标文件不存在 -> {dst_path}")
        return

    src_root = read_json(src_path)
    dst_root = read_json(dst_path)

    src_data = get_table_data(src_root)
    dst_data = get_table_data(dst_root)

    items = _select_items_by_expr(src_data, id_expr)

    # 构建目标现有 ID -> index
    dst_index_by_id = {item_id_str(it): idx for idx, it in enumerate(dst_data)}

    # 写入 Data[]：Quests 的新条目需要插在开头；其余表末尾追加；重复项按策略覆盖/跳过
    appended, overwritten, skipped = 0, 0, 0
    to_prepend: List[Dict[str, Any]] = []  # 专供 quests 使用的新条目暂存

    for it in items:
        iid = item_id_str(it)
        if iid in dst_index_by_id:
            if OVERWRITE_IF_DUP:
                dst_data[dst_index_by_id[iid]] = it
                overwritten += 1
            else:
                skipped += 1
        else:
            if stem_norm == "quests":
                to_prepend.append(it)   # 先收集，等会统一头插，保持相对顺序
            else:
                dst_data.append(it)
            appended += 1

    if stem_norm == "quests" and to_prepend:
        # 保持选择到的顺序整体头插
        dst_data[:0] = to_prepend

    print(f"[{stem}] Data 结果：追加 {appended}，覆盖 {overwritten}，跳过 {skipped}")

    # —— 仅对 NameMap 使用“遍历语义”的 输入 − 屏蔽（保持输入区遍历顺序）—— #
    nm_ids_in = _expand_ids_for_namemap(src_data, id_expr)  # 输入区：遍历得到真实存在的 ID（按源表顺序）
    nm_ids_ex = _expand_ids_for_namemap(src_data, exclude_expr)  # 屏蔽区：同样遍历得到真实存在的 ID
    ex_set = set(nm_ids_ex)
    nm_ids_final = [iid for iid in nm_ids_in if iid not in ex_set]  # 仅按输入区顺序做减法
    index_by_id = {item_id_str(it): it for it in src_data}  # 从源表拿条目（避免顺序跑偏）
    nm_items = [index_by_id[iid] for iid in nm_ids_final if iid in index_by_id]

    # NameMap 生成与写入（按文件类型选择规则）
    if stem_norm == "items":
        nm_inserts = build_namemap_inserts_items(nm_items)
    elif stem_norm == "npcs":
        nm_inserts = build_namemap_inserts_npcs(nm_items)
    elif stem_norm == "skills":
        nm_inserts = build_namemap_inserts_skills(nm_items)
    elif stem_norm == "quests":
        nm_inserts = build_namemap_inserts_quests(nm_items)
    elif stem_norm == "randactionpools":
        nm_inserts = build_namemap_inserts_randactionpools(nm_items)
    else:
        nm_inserts = build_namemap_inserts_buffs(nm_items)

    if nm_inserts:
        added = apply_namemap_prepend(dst_root, nm_inserts)
        print(f"[{stem}] NameMap：计划 {len(nm_inserts)}，实际补齐 {added}（插入头部）")

    # 回写目标文件
    ensure_backup(dst_path)
    write_json(dst_path, dst_root)
    if stem_norm == "items":
        _inject_blank_line_for_items_json(dst_path)
    print(f"[完成] 已写入：{dst_path}")
    _WRITTEN_JSONS.append(dst_path)

def _run_batch(id_input: Dict[str, str], dst_dir: str, tag: str, excludes: Dict[str, str]) -> None:
    if not isinstance(id_input, dict):
        raise ValueError(f"{tag} 需为 {{stem:str}} 形式（整合输入）。")
    for stem, expr in id_input.items():
        if not isinstance(expr, str):
            raise ValueError(f"{tag}[{stem}] 需为字符串表达式")
        stem_norm = stem.lower()  # ← 新增：规范化
        exclude_expr = excludes.get(stem, excludes.get(stem_norm, "[]"))
        print(f"\n=== 处理 {stem} -> {tag} ===")  # 保留原始键名便于溯源
        _process_one_file(stem_norm, expr, dst_dir, exclude_expr)

# 用这版覆盖 _convert_all_written_jsons_to_uasset
def _convert_all_written_jsons_to_uasset() -> None:
    """在所有写入完成后并行把刚写入的 JSON 转为 UASSET（就地）。只输出总结果或失败清单。"""
    if not CONVERT_TO_UASSET:
        return
    if not _WRITTEN_JSONS:
        print("[转换] 无需转换（本轮未写入 JSON）")
        return
    if not EXE.exists():
        print(f"[转换] 工具缺失：{EXE}（已跳过转换）")
        return

    targets = sorted(set(_WRITTEN_JSONS))
    # 计算并发度
    if MAX_CONVERT_WORKERS is None:
        cpu = os.cpu_count() or 4
        workers = max(2, min(16, math.floor(cpu * 1.5)))
    else:
        workers = max(1, int(MAX_CONVERT_WORKERS))

    def _convert_one(json_path: str) -> tuple[str, bool]:
        jp = Path(json_path)
        out_asset = jp.with_suffix(".uasset")
        out_asset.parent.mkdir(parents=True, exist_ok=True)
        proc = run_utf8([str(EXE), "fromjson", str(jp), str(out_asset)])
        ok = (proc.returncode == 0) and out_asset.exists()
        return (str(jp), ok)

    failed: list[str] = []
    # 并行执行；不打印中间过程，仅收集结果
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(_convert_one, p): p for p in targets}
        for fut in as_completed(futures):
            jp, ok = fut.result()
            if not ok:
                failed.append(jp)

    if failed:
        print(_yellow(f"[转换] 失败 {len(failed)} 个："))
        for f in failed:
            print(_yellow(f))  # 失败的文件名也用黄色
    else:
        print(_yellow("[转换] 全部成功"))

def main():
    # —— 第一段：ID_INPUT1 写入 DST_DIR1（整合形式） ——
    _run_batch(ID_INPUT1, DST_DIR1, "目标1", EXCLUDE_INPUT1)

    # —— 第二段：可选 ID_INPUT2 写入 DST_DIR2（整合形式） ——
    if USE_DST2:
        _run_batch(ID_INPUT2, DST_DIR2, "目标2", EXCLUDE_INPUT2)

    _convert_all_written_jsons_to_uasset()

if __name__ == "__main__":
    main()