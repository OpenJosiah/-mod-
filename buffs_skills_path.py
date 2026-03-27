# -*- coding: utf-8 -*-
"""
功能：
- 按指定 ID 规则，从 Buffs / Skills 中提取 ID、Blueprint、Icon 系列等资源路径
- 可选将新收集到的路径写回源 JSON 的 NameMap，并可指定写回到某个现有条目上方；未指定时默认写到最上方
- ID 选择语法按条目在 JSON 中的出现顺序生效，支持单个、区间、开区间及混合写法，如 "[9990-,8888,111-222,-330]"
- 支持导出 txt，且导出 txt 与写回 NameMap 两个开关互不影响
"""

import json, os, sys, argparse
from typing import Any, List, Tuple, Optional, Iterable, Set, Dict

# ====================== 顶部总开关（你改这里即可） ======================
# 模式：0 = 同时导出 skills 与 buffs；1 = 仅 skills；2 = 仅 buffs
MODE_OVERRIDE: Optional[int] = 2

# —— 新的 ID 选择语法（字符串，支持英文逗号和中文逗号混用；见上方说明）——
BUFFS_SPEC: Optional[str]  = r"[9990-]"   # 示例，可改为 None 使用命令行
SKILLS_SPEC: Optional[str] = r"[999-]"          # 示例，可改为 None 使用命令行

# —— 输入控制——
DEFAULT_BUFFS_JSON = r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ\Wandering_Sword\Content\JH\Tables\Buffs.json"
DEFAULT_SKILLS_JSON = r"D:\Unreal_tools\yijian\Wandering_Sword-WindowsNoEditor_HYDQ\Wandering_Sword\Content\JH\Tables\Skills.json"

# —— 输出控制、输出路径——
FIXED_OUTPUT_DIR    = r"D:\Python\pythonProject1\Files\yijian_mod_creat\outputfiles"
OUTPUT_TO_FIXED_DIR = False  # True: 输出到 FIXED_OUTPUT_DIR；False: 输出到脚本目录

# —— 新增：是否把新 full 名写回源 JSON 的 NameMap“开头”）——
WRITE_BACK_NAMEMAP  = True
# —— 新增：NameMap 写回位置；指定“写到哪个条目上方”，未指定则仍写到最上方 ——
NAMEMAP_INSERT_BEFORE: Optional[str] = "2622998"
# 例如：
# NAMEMAP_INSERT_BEFORE = "2622998"
# NAMEMAP_INSERT_BEFORE = "/Game/JH/Skills/0_Effect/GE_HYDQ_test4Enemy"
# =====================================================================

# ===== 常量 =====
SOFT_OBJ_TYPE    = "UAssetAPI.PropertyTypes.Objects.SoftObjectPropertyData, UAssetAPI"
STRUCT_PROP_TYPE = "UAssetAPI.PropertyTypes.Structs.StructPropertyData, UAssetAPI"
TARGET_STRUCT_BUFFS  = "BuffSetting"
TARGET_STRUCT_SKILLS = "SkillSetting"

# ===== 字段名 =====
BUFF_ICON_FIELD     = "Icon"                # Buff 图标
SKILL_ICON_FIELD    = "Icon"                # Skill 普通图标
SKILL_LITTLE_FIELD  = "LittleIcon"          # Skill 小图标
SKILL_ULTRA_FIELD   = "UltimateSkillIcon"   # Skill 大招图标

def is_int_str(s: str) -> bool:
    try:
        int(s); return True
    except:
        return False

def _split_base(full: str) -> str:
    """从完整路径取点号前的 base；无点返回原串"""
    if not isinstance(full, str):
        return ""
    return full.split(".", 1)[0] if "." in full else full

def _valid_str(x: Optional[str]) -> bool:
    """过滤 None / 'None' / 空串"""
    return isinstance(x, str) and x.strip() != "" and x != "None"

def find_blueprint_asset_name(struct_value_list) -> Optional[str]:
    """从结构体 Value 列表中找到 Blueprint 的 AssetName（/Game/.../GA_xxx.GA_xxx_C）"""
    for item in struct_value_list:
        if not isinstance(item, dict):
            continue
        if item.get("$type") == SOFT_OBJ_TYPE and item.get("Name") == "Blueprint":
            v = item.get("Value", {})
            if isinstance(v, dict):
                ap = v.get("AssetPath")
                if isinstance(ap, dict):
                    an = ap.get("AssetName")
                    if _valid_str(an):
                        return an
                if _valid_str(v.get("AssetName")):
                    return v["AssetName"]
                if _valid_str(v.get("AssetPathName")):
                    return v["AssetPathName"]
    return None

def find_soft_object_asset(struct_value_list, field_name: str) -> Optional[str]:
    """
    读取 SoftObject 字段（Icon/LittleIcon/UltimateSkillIcon 等）的 AssetName 完整路径。
    可能是 base 或 base.base，原样返回字符串，None 或 'None' 视为无效。
    """
    for item in struct_value_list:
        if not isinstance(item, dict):
            continue
        if item.get("$type") == SOFT_OBJ_TYPE and item.get("Name") == field_name:
            v = item.get("Value", {})
            if isinstance(v, dict):
                ap = v.get("AssetPath")
                if isinstance(ap, dict):
                    an = ap.get("AssetName")
                    if _valid_str(an):
                        return an
                if _valid_str(v.get("AssetName")):
                    return v["AssetName"]
                if _valid_str(v.get("AssetPathName")):
                    return v["AssetPathName"]
    return None

def extract_namemap_list(root: Any) -> List[str]:
    """
    Unreal 导出的 JSON 顶层通常有 NameMap 数组；这里仅拿到字符串项（保持顺序）。
    若没有顶层 NameMap，返回空列表。
    """
    out: List[str] = []
    if isinstance(root, dict):
        nm = root.get("NameMap")
        if isinstance(nm, list):
            for s in nm:
                if _valid_str(s):
                    out.append(s)
    return out

def extract_namemap_set(root: Any) -> Set[str]:
    return set(extract_namemap_list(root))

def filter_and_dedupe(rows: List[Tuple[str, str, str]],
                      namemap_seen: Set[str]) -> Tuple[List[Tuple[str, str, str]], bool]:
    """
    rows: (id, base, full)
    - 过滤无效(full 为空/'None')
    - 同一资源若同时出现 '/A/B' 与 '/A/B.T'，保留“带点”版本
    - 在当前 JSON 的 NameMap 里已存在的 full 直接剔除
    返回：(过滤后的行, 是否全部存在/无需导出)
    """
    # 1) 过滤无效
    candidates: List[Tuple[str, str, str]] = [(i,b,f) for (i,b,f) in rows if _valid_str(f)]
    if not candidates:
        return [], True

    # 2) 带点优先：若同 base 既有无点又有带点，只保留带点
    has_dot_bases = { _split_base(f) for _, _, f in candidates if "." in f }
    dedup_dot: List[Tuple[str, str, str]] = []
    seen_full: Set[str] = set()
    for id_, base, full in candidates:
        base0 = _split_base(full)
        if "." not in full and base0 in has_dot_bases:
            continue
        if full in seen_full:
            continue
        seen_full.add(full)
        dedup_dot.append((id_, base, full))

    # 3) NameMap 过滤
    out: List[Tuple[str, str, str]] = []
    for id_, base, full in dedup_dot:
        if full in namemap_seen:
            continue
        out.append((id_, base, full))

    all_exist = (len(out) == 0 and len(dedup_dot) > 0)
    return out, all_exist

# ========= 新增：ID 选择语法解析（状态机基于“出现顺序遍历”） =========
class RangeClause:
    # 三类：FROM(A-), TO(-B), BETWEEN(A-B)
    def __init__(self, kind: str, a: Optional[str]=None, b: Optional[str]=None):
        self.kind = kind
        self.a = a
        self.b = b
        # 状态位（沿遍历推进）
        self.started = (kind == "TO")  # -B：起始即在范围内，直到遇到 B
        self.done = False

    def feed(self, cur_id: str) -> bool:
        """遍历到 cur_id 时是否命中；命中返回 True。内部状态随遍历推进。"""
        if self.done:
            return False
        if self.kind == "FROM":  # A-
            if not self.started and cur_id == self.a:
                self.started = True
            return self.started
        if self.kind == "TO":    # -B
            if cur_id == self.b:
                # 命中之后也包含 B，当次返回 True，然后标记完成
                self.done = True
                return True
            return True
        if self.kind == "BETWEEN":  # A-B
            if not self.started and cur_id == self.a:
                self.started = True
                return True
            if self.started:
                if cur_id == self.b:
                    # 包含 B，当次返回 True，然后结束
                    self.done = True
                return True
            return False
        return False

def parse_selection_spec(spec: Optional[str]) -> Tuple[Set[str], List[RangeClause]]:
    """
    解析如 "[9990-,8888，111-222,-330]" 为：
      singles: {"8888"}
      ranges : [FROM(9990-), BETWEEN(111-222), TO(-330)]
    """
    singles: Set[str] = set()
    ranges: List[RangeClause] = []
    if not spec:
        return singles, ranges
    s = spec.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    # 英文逗号与中文逗号都作为分隔
    parts = []
    for tok in s.replace("，", ",").split(","):
        tok = tok.strip()
        if tok:
            parts.append(tok)

    for tok in parts:
        if "-" in tok:
            if tok == "-":
                continue
            if tok.startswith("-"):
                # -B
                b = tok[1:].strip()
                if is_int_str(b):
                    ranges.append(RangeClause("TO", b=b))
                else:
                    singles.add(tok)  # 容错：落入 singles 让用户尽快发现
            elif tok.endswith("-"):
                # A-
                a = tok[:-1].strip()
                if is_int_str(a):
                    ranges.append(RangeClause("FROM", a=a))
                else:
                    singles.add(tok)
            else:
                # A-B
                a, b = tok.split("-", 1)
                a = a.strip(); b = b.strip()
                if is_int_str(a) and is_int_str(b):
                    ranges.append(RangeClause("BETWEEN", a=a, b=b))
                else:
                    singles.add(tok)
        else:
            # 单个 ID
            if is_int_str(tok):
                singles.add(tok)
            else:
                # 允许 Name 不是整数的情况（极少见）
                singles.add(tok)
    return singles, ranges

# ========= 收集（根据“出现顺序”+ 选择语法） =========
def collect_by_selection(data: Any, struct_type: str, spec: Optional[str]) -> List[Tuple[str, str, str]]:
    """
    返回 rows: List[(id, base, full)]，文件出现顺序。
    命中逻辑：单点ID直接命中；区间按 RangeClause 状态机推进。
    额外：Buff 增加 Icon；Skill 增加 Icon / LittleIcon / UltimateSkillIcon（图标写出仅一行full）
    """
    singles, ranges = parse_selection_spec(spec)
    rows: List[Tuple[str, str, str]] = []

    def hit(cur_id: str) -> bool:
        ok = False
        if cur_id in singles:
            ok = True
            # 单点命中一次即可，可移除避免重复
            singles.discard(cur_id)
        # 区间并集：任一 RangeClause 命中即算命中
        for rc in ranges:
            if rc.feed(cur_id):
                ok = True
        return ok

    def dfs(node: Any):
        if isinstance(node, dict):
            if (
                node.get("$type") == STRUCT_PROP_TYPE and
                node.get("StructType") == struct_type and
                isinstance(node.get("Name"), str) and
                isinstance(node.get("Value"), list)
            ):
                this_id = node["Name"]
                if hit(this_id):
                    vals = node["Value"]
                    # Blueprint
                    full_bp = find_blueprint_asset_name(vals)
                    if _valid_str(full_bp):
                        rows.append((this_id, _split_base(full_bp), full_bp))
                    # 图标
                    if struct_type == TARGET_STRUCT_BUFFS:
                        full_icon = find_soft_object_asset(vals, BUFF_ICON_FIELD)
                        if _valid_str(full_icon):
                            rows.append(("", "", full_icon))
                    elif struct_type == TARGET_STRUCT_SKILLS:
                        full_icon = find_soft_object_asset(vals, SKILL_ICON_FIELD)
                        if _valid_str(full_icon):
                            rows.append(("", "", full_icon))
                        full_little = find_soft_object_asset(vals, SKILL_LITTLE_FIELD)
                        if _valid_str(full_little):
                            rows.append(("", "", full_little))
                        full_ulti = find_soft_object_asset(vals, SKILL_ULTRA_FIELD)
                        if _valid_str(full_ulti):
                            rows.append(("", "", full_ulti))
            for v in node.values():
                dfs(v)
        elif isinstance(node, list):
            for v in node:
                dfs(v)

    dfs(data)
    return rows

def decide_out_path(default_name: str, user_out: Optional[str]) -> str:
    if user_out:
        base_dir = os.path.dirname(os.path.abspath(user_out))
        os.makedirs(base_dir, exist_ok=True)
        return user_out
    base_dir = FIXED_OUTPUT_DIR if OUTPUT_TO_FIXED_DIR else os.path.dirname(os.path.abspath(__file__))
    os.makedirs(base_dir, exist_ok=True)
    return os.path.join(base_dir, default_name)

# ========= 在工具函数区新增：补全“基础→完整”的小助手 =========
def _as_full_from_base(maybe_base_or_full: Optional[str]) -> Optional[str]:
    """
    若传入是 base（无点），拼成 base.base；若已带点则原样返回；无效返回 None
    """
    if not _valid_str(maybe_base_or_full):
        return None
    s = maybe_base_or_full
    if "." in s:
        return s
    tail = s.split("/")[-1] if "/" in s else s
    return f"{s}.{tail}"

def classify_icon(full_path: str):
    """
    基于路径特征的轻量分类：
    返回 ('icon'|'little'|'ultra', base, full)
    - base 为“无点”的基础路径
    - full 为“带点”的完整路径（若传入是 base，会补点）
    - 特殊：若位于 /Icon/Buff/ 目录，则 full 固定为 base + '.Buff'
    """
    ff = _as_full_from_base(full_path)
    if not _valid_str(ff):
        return None

    # 先拿无点 base
    base = _split_base(ff)
    last = ff.split("/")[-1]

    # ——新增：/Icon/Buff/ 目录特殊规则——
    if "/Icon/Buff/" in ff:
        # 规范成  基础路径.Buff
        ff = f"{base}.Buff"
        return ("icon", base, ff)

    if "/Ultra/" in ff or "Ultra" in last:
        return ("ultra", base, ff)
    if "/Skill/Little/" in ff or "Little" in ff:
        return ("little", base, ff)
    return ("icon", base, ff)

def write_triplets(out_path: str, rows: List[Tuple[str, str, str]], kind: str) -> None:
    """
    最小改动版写出器：
    - 仍接收旧的 rows[(id, base, full)]
    - 将“同一条记录”紧跟的图标项（id 为空的行）合并到该记录一起输出
    - kind: "buffs" 或 "skills"
    输出顺序：
      buffs : ID, bp_base, bp_full, icon_full
      skills: ID, bp_base, bp_full, icon_base, icon_full, little_base, little_full, ultra_full
    """
    i = 0
    lines: List[str] = []
    n = len(rows)

    while i < n:
        id_, base, full = rows[i]

        # 1) 有 ID => 开启一个新记录
        if _valid_str(id_):
            # Blueprint
            bp_full = full if _valid_str(full) else None
            bp_base = base if _valid_str(base) else (_split_base(bp_full) if _valid_str(bp_full) else None)

            # 准备图标容器
            icon_base = icon_full = None
            little_base = little_full = None
            ultra_full = None

            # 2) 向后吸收“属于该记录”的图标行（直到遇到下一条有 ID 的记录或行尾）
            j = i + 1
            while j < n and not _valid_str(rows[j][0]):
                _, _, f = rows[j]
                if _valid_str(f):
                    # 使用【全局】classify_icon（含 /Icon/Buff/ → base.Buff 规则）
                    tag = classify_icon(f)
                    if tag:
                        kind_tag, b, ff = tag
                        if kind == "buffs":
                            # Buff 只要一个 Icon 完整路径
                            if icon_full is None:
                                icon_full = ff
                        else:
                            # Skills: 三类各取一份（带点优先已在收集/去重阶段保证）
                            if kind_tag == "ultra":
                                if ultra_full is None:
                                    ultra_full = ff
                            elif kind_tag == "little":
                                if little_full is None:
                                    little_full = ff
                                    little_base = b
                            else:  # 'icon'
                                if icon_full is None:
                                    icon_full = ff
                                    icon_base = b
                j += 1

            # 3) 写出本记录
            if _valid_str(id_):
                lines.append(f"\"{id_}\",")

            if _valid_str(bp_base):
                lines.append(f"\"{bp_base}\",")

            if _valid_str(bp_full):
                lines.append(f"\"{bp_full}\",")

            if kind == "buffs":
                if _valid_str(icon_full):
                    lines.append(f"\"{icon_full}\",")
            else:  # skills
                if _valid_str(icon_base):
                    lines.append(f"\"{icon_base}\",")
                if _valid_str(icon_full):
                    lines.append(f"\"{icon_full}\",")
                if _valid_str(little_base):
                    lines.append(f"\"{little_base}\",")
                if _valid_str(little_full):
                    lines.append(f"\"{little_full}\",")
                if _valid_str(ultra_full):
                    lines.append(f"\"{ultra_full}\",")

            # 跳到下一条记录（j 已经停在下一个“可能的新记录”处）
            i = j
            continue

        # 4) 游离的图标行（不跟在任何记录后面），原样保留一行（向后兼容）
        if _valid_str(full):
            lines.append(f"\"{full}\",")

        i += 1

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

def load_json(path: str) -> Any:
    if not os.path.isfile(path):
        print(f"找不到文件：{path}")
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_json(path: str, data: Any) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def build_names_for_writeback(
    rows_all: List[Tuple[str, str, str]],
    existing: Set[str],
    *,
    is_buffs: bool = False,   # 新增：标记是否处理 Buffs
) -> List[str]:
    """
    rows_all 按“每个ID一组”生成写回 NameMap 的字符串列表：
      Buffs ：ID -> BP基础 -> BP完整(_C) -> Icon完整   （仅完整，不写 Icon 基础）
      Skills：ID -> BP基础 -> BP完整(_C) -> Icon基础 -> Icon完整 -> Little基础 -> Little完整 -> Ultra完整
    """
    names: List[str] = []
    i, n = 0, len(rows_all)

    def push(x: Optional[str]):
        if _valid_str(x) and x not in existing and x not in names:
            names.append(x)

    while i < n:
        id_, bp_base0, bp_full0 = rows_all[i]
        if _valid_str(id_):
            push(id_)
            bp_full = _as_full_from_base(bp_full0)
            bp_base = bp_base0 if _valid_str(bp_base0) else (_split_base(bp_full) if _valid_str(bp_full) else None)
            push(bp_base)
            push(bp_full)

            j = i + 1
            while j < n and not _valid_str(rows_all[j][0]):
                _, _, f = rows_all[j]
                if _valid_str(f):
                    tag = classify_icon(f)
                    if tag:
                        kind_tag, icon_base, icon_full = tag
                        if kind_tag == "ultra":
                            # Ultra：只写完整路径
                            push(icon_full)
                        else:
                            if is_buffs:
                                # ——关键：Buffs 只写 Icon 完整路径——
                                push(icon_full)
                            else:
                                # Skills：基础 + 完整
                                push(icon_base)
                                push(icon_full)
                j += 1
            i = j
            continue

        ff = _as_full_from_base(bp_full0)
        push(ff)
        i += 1

    return names

def prepend_names_to_namemap(data: Any, names: List[str], insert_before: Optional[str] = None) -> int:
    """
    将 names 依序插入到 data["NameMap"] 中：
    - 若 insert_before 为有效字符串，且能在 NameMap 中找到“完全相等”的条目，
      则插入到该条目上方；
    - 否则仍按原逻辑插入到开头。
    names 已经与原 NameMap 去重过；此处仍做一次保险去重。
    返回插入条数。
    """
    if not isinstance(data, dict):
        return 0

    nm = data.get("NameMap")
    if not isinstance(nm, list):
        nm = []
        data["NameMap"] = nm

    existing: Set[str] = {x for x in nm if _valid_str(x)}
    to_add: List[str] = [x for x in names if _valid_str(x) and x not in existing]
    if not to_add:
        return 0

    insert_idx = 0  # 默认仍写到最上方
    if _valid_str(insert_before):
        for idx, item in enumerate(nm):
            if item == insert_before:
                insert_idx = idx
                break

    data["NameMap"] = nm[:insert_idx] + to_add + nm[insert_idx:]
    return len(to_add)

def main():
    ap = argparse.ArgumentParser(description="导出 BuffSetting / SkillSetting 路径 & 可选写回 NameMap（按出现顺序区间语法）")

    # —— 命令行参数（若顶部常量非 None，将被覆盖）——
    ap.add_argument("--mode", type=int, default=0, help="0=同时导出 skills 与 buffs；1=仅 skills；2=仅 buffs")
    ap.add_argument("--buffs-json", default=DEFAULT_BUFFS_JSON, help="Buffs.json 路径")
    ap.add_argument("--skills-json", default=DEFAULT_SKILLS_JSON, help="Skills.json 路径")
    ap.add_argument("--buffs-spec", type=str, default=None, help="Buffs 选择语法，如 [9990-,8888，111-222,-330]")
    ap.add_argument("--skills-spec", type=str, default=None, help="Skills 选择语法，如 [999-,741]")
    ap.add_argument("--out-buffs",  default=None, help="Buffs 输出txt路径")
    ap.add_argument("--out-skills", default=None, help="Skills 输出txt路径")
    ap.add_argument("--write-back-namemap", action="store_true", help="启用将新 full 写回源 JSON NameMap 开头")
    ap.add_argument("--no-write-back-namemap", action="store_true", help="禁用写回 NameMap")

    args = ap.parse_args()

    # 顶部常量优先生效
    mode = MODE_OVERRIDE if MODE_OVERRIDE is not None else args.mode

    buffs_spec = BUFFS_SPEC if BUFFS_SPEC is not None else args.buffs_spec
    skills_spec = SKILLS_SPEC if SKILLS_SPEC is not None else args.skills_spec

    # 写回策略：顶部常量优先，其次命令行
    write_back = WRITE_BACK_NAMEMAP
    if args.write_back_namemap:
        write_back = True
    if args.no_write_back_namemap:
        write_back = False

    do_skills = (mode in (0,1))
    do_buffs  = (mode in (0,2))

    # ===== Buffs =====
    if do_buffs:
        data_buffs = load_json(args.buffs_json)
        namemap_buffs_set = extract_namemap_set(data_buffs)

        rows_buffs_all = collect_by_selection(data_buffs, TARGET_STRUCT_BUFFS, buffs_spec)  # 新增：保留原始
        rows_buffs, all_exist_buffs = filter_and_dedupe(rows_buffs_all, namemap_buffs_set)  # 原逻辑不变
        ...
        if write_back:
            nm_seen = extract_namemap_set(data_buffs)
            # 关键：用 “rows_buffs_all” 按 ID 分组生成写回顺序（ID -> full...）
            to_write = build_names_for_writeback(rows_buffs_all, nm_seen, is_buffs=True)
            added = prepend_names_to_namemap(data_buffs, to_write, NAMEMAP_INSERT_BEFORE)
            if added > 0:
                save_json(args.buffs_json, data_buffs)
                print(f"Buffs：已向 NameMap 开头插入 {added} 条并写回 {args.buffs_json}")
            else:
                print("Buffs：NameMap 无需变更（无新增项或开关关闭）。")

    # ===== Skills =====
    if do_skills:
        data_skills = load_json(args.skills_json)
        namemap_skills_set = extract_namemap_set(data_skills)

        rows_skills_all = collect_by_selection(data_skills, TARGET_STRUCT_SKILLS, skills_spec)  # 新增：保留原始
        rows_skills, all_exist_skills = filter_and_dedupe(rows_skills_all, namemap_skills_set)  # 原逻辑不变
        ...
        if write_back:
            nm_seen = extract_namemap_set(data_skills)
            to_write = build_names_for_writeback(rows_skills_all, nm_seen, is_buffs=False)
            added = prepend_names_to_namemap(data_skills, to_write, NAMEMAP_INSERT_BEFORE)
            if added > 0:
                save_json(args.skills_json, data_skills)
                print(f"Skills：已向 NameMap 开头插入 {added} 条并写回 {args.skills_json}")
            else:
                print("Skills：NameMap 无需变更（无新增项或开关关闭）。")

if __name__ == "__main__":
    main()
