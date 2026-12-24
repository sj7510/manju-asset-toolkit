#!/usr/bin/env python3
"""按《漫剧工坊处理资产提示词》规则，批量改写插件导出的资产提示词 JSON。

只修改 rows[].prompt，其它字段、顺序原样保留。
用法：
    python rewrite_prompts.py <输入.json> [-o 输出.json]
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

# ---------------------------------------------------------------------------
# 规则原文（与 prompts/漫剧工坊处理资产提示词.md 保持一致）
# ---------------------------------------------------------------------------

# 人物：无【禁止项】时替换【构图】用的四行；有【禁止项】时整段插到它上面
CHAR_LINES = [
    "画面左侧40%为人物正脸特写，五官清晰，表情自然，直视镜头。",
    "画面右侧60%从左到右依次排列人物正视图、90度侧视图、背视图。正视图与侧视图去头，从衣领开始展示，背视图保留完整头部及发型。",
    "人物自然站立，双臂自然下垂，双脚平行，三视图等比例、等间距、肩线对齐、脚底对齐，服装保持一致。",
    "去除所有配饰及手持道具，无文字、无商标、无水印、无违禁物品，禁止人物重叠、遮挡、裁脚。背景纯白，无分割线，无条纹。",
]
CHAR_BLOCK = "\n\n".join(CHAR_LINES)
CHAR_SECTION = "【构图】16:9横构图。" + CHAR_LINES[0] + "\n\n" + "\n\n".join(CHAR_LINES[1:])

# 道具：加在整段最前面
PROP_RULE = (
    "三视图排版，专业概念设计展示版式。构图：同一道具的三个完整视角横向并排——正面、侧面、背面，"
    "等距排列、高度对齐、尺寸一致。纯白无缝背景，无地面投影，干净柔和的影棚光线。三个视角中道具设定完全一致，"
    "形状、比例、颜色、细节在每个视角中相同。道具在各画面中居中，完整入镜不裁切，四周留有充足白边。焦点清晰，细节丰富。"
)

# 场景：加在整段最前面
SCENE_RULE = (
    "观察者位于场景正前方入口开阔处，微俯 15–25° 广角镜头，强纵深感，空间向四周延展放大，通透空旷，"
    "前景、中景、远景层次分明，完整容纳全部场景，视野宏大开阔，无局促压迫感"
)

# 道具原句中与「三视图」冲突、需要顺手清理的禁止项
PROP_CONFLICTS = ("禁止拼贴与多角度拼图", "禁止角色三视图版式")
PROP_CONFLICTS_OFF = ("禁止角色三视图版式",)

# 人物旧构图（嵌在段落里、没有【构图】标题时用）：
# 覆盖“左侧为…。（/；）右侧为…。”这一到两句（有的中间是句号，如“表情平静。右侧为全身三视图…”）
COMP_EMBED = re.compile(
    r"(?:画面\s*)?(?:16[:：]9[^。\n]{0,10}构图[。：:，,、]?\s*)?"
    r"左侧为[^\n]*?(?:。|；|;)(?:\s*右侧为[^\n]*?。)?"
)
# 已存在【构图】小节
COMP_SECTION = re.compile(r"【构图】[^\n]*(?:\n(?!\s*\n)[^\n]*)*")


def clean_punct(text: str) -> str:
    text = re.sub(r"[，,]\s*。", "。", text)
    text = re.sub(r"。\s*[，,]", "。", text)
    text = re.sub(r"[，,]\s*[，,]", "，", text)
    return text


def normalize_text(text: str) -> str:
    """把误写成字面量的转义符还原成真实字符：\\n -> 换行，\\t -> 空格。
    顺带清掉行尾空格、把 3 个以上连续换行压成空一行。不做首尾 strip。"""
    t = text.replace("\\r\\n", "\n").replace("\\r", "\n").replace("\\n", "\n").replace("\\t", " ")
    t = "\n".join(line.rstrip() for line in t.split("\n"))
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t


# 旧姿态措辞（与新构图“正面站立、双臂自然下垂”冲突），改完构图后顺手归一
STANCE_RULES = [
    (re.compile(r"右手自然垂于身侧捏着糖，左手自然垂放"), "双臂自然下垂"),
    (re.compile(r"双手自然垂于身侧(?:或[^，。；\n]*)?"), "双臂自然下垂"),
    (re.compile(r"双手自然交叠于腹前"), "双臂自然下垂"),
    (re.compile(r"双手自然持握[^，。；\n]*"), "双臂自然下垂"),
    (re.compile(r"双手自然垂放"), "双臂自然下垂"),
    (re.compile(r"[，,]?\s*身体微侧(?:呈3/4面朝镜头|呈四分之三面朝镜头)?"), ""),
]


def normalize_stance(text: str):
    """清理残留的旧姿态描写，返回 (新文本, 修改处数)。"""
    count = 0
    out = text
    for pat, repl in STANCE_RULES:
        out, n = pat.subn(repl, out)
        count += n
    if count:
        # 只合并重复出现的“双臂自然下垂”，保留后面原本的逗号
        out = re.sub(r"双臂自然下垂(?:[，,、]\s*双臂自然下垂)+", "双臂自然下垂", out)
        out = re.sub(r"[，,]\s*[，,]", "，", out)
        out = re.sub(r"[，,]\s*([。；])", r"\1", out)
    return out, count


def char_warnings(text: str):
    warns = []
    if "证件照" in text:
        warns.append("残留旧构图词「证件照」")
    if "3/4面" in text or "四分之三面" in text:
        warns.append("残留旧姿态「3/4面朝镜头」")
    if "身体微侧" in text:
        warns.append("残留旧姿态「身体微侧」")
    if re.search(r"(?:配饰|道具)\s*[：:]", text):
        warns.append("仍含配饰/道具描写（规则要求去除配饰及手持道具，建议人工确认是否删掉）")
    return warns


def _finish_character(new: str, action: str):
    new, stance_n = normalize_stance(new)
    warns = char_warnings(new)
    if stance_n:
        warns.append(f"已清理旧姿态表述 {stance_n} 处")
    return new, action, warns


def cleanup_character(p: str):
    """已是新版的人物提示词，仍可能残留旧句（手改拼贴、复制带转义等）。
    只清两类确定冲突：含「证件照」的旧构图句、旧姿态表述。返回 (文本, 说明)。"""
    warns = []
    out = p
    if "证件照" in out:
        cut = COMP_EMBED.sub("", out, count=1)
        if cut != out:
            out = clean_punct(cut)
            warns.append("已清理残留的旧构图句（含「证件照」）")
    out, n = normalize_stance(out)
    if n:
        warns.append(f"已清理旧姿态表述 {n} 处")
    return out, warns


def modify_character(prompt: str):
    """返回 (新提示词, 动作, 提示/警告列表)"""
    p = prompt or ""
    s = p.strip()
    if len(s) < 30 or not any(k in p for k in ("三视图", "证件照", "【构图】", "【禁止项】")):
        return p, "skipped-placeholder", ["提示词过短或不像人物设定（疑似占位），保持原样"]

    # 幂等：已经改过就不再动；但仍清理残留的旧句/旧姿态
    if "画面左侧40%为人物正脸特写" in p and "正视图与侧视图去头，从衣领开始展示" in p:
        out, warns = cleanup_character(p)
        if out != p:
            return out, "already-applied-cleanup", warns
        return p, "already-applied", []

    # 情况 A：有【禁止项】→ 加到它上面
    if "【禁止项】" in p:
        idx = p.find("【禁止项】")
        head = p[:idx].rstrip("\n")
        tail = p[idx:]
        new = (head + "\n\n" if head else "") + CHAR_BLOCK + "\n\n" + tail
        return _finish_character(new, "insert-before-forbidden")

    # 情况 B1：有【构图】小节 → 整段替换
    m = COMP_SECTION.search(p)
    if m:
        new = p[:m.start()] + CHAR_SECTION + p[m.end():]
        return _finish_character(new, "replace-composition-section")

    # 情况 B2：构图句嵌在段落里 → 删掉旧句，在原段落后面补【构图】块
    m = COMP_EMBED.search(p)
    if m:
        para_start = p.rfind("\n\n", 0, m.start()) + 2
        para_end = p.find("\n\n", m.end())
        if para_end < 0:
            para_end = len(p)
        para = p[para_start:para_end]
        cleaned = COMP_EMBED.sub("", para, count=1)
        cleaned = clean_punct(cleaned).strip().strip("，,、 ")
        new_para = (cleaned + "\n\n" if cleaned else "") + CHAR_SECTION
        new = p[:para_start] + new_para + p[para_end:]
        return _finish_character(new, "replace-embedded-composition")

    # 兜底：找不到旧构图，直接追加（会出现在报告里，需人工看一眼）
    new = p.rstrip() + "\n\n" + CHAR_SECTION
    out, action, warns = _finish_character(new, "append-composition-fallback")
    return out, action, warns + ["未找到旧构图段，已直接追加【构图】"]


def modify_prop(prompt: str):
    p = prompt or ""
    if "三视图排版，专业概念设计展示版式" in p:
        return p, "already-applied", []
    body = p.lstrip("\n")

    # 顺手清理与“三视图排版”直接冲突的禁止项
    removed = []
    for phrase in PROP_CONFLICTS:
        if phrase in body:
            body = re.sub(r"[、，,]?\s*" + re.escape(phrase), "", body)
            removed.append(phrase)
    body = clean_punct(body)

    new = PROP_RULE + "\n" + body
    return new, "prepend-layout-paragraph", (["已清理冲突禁止项：" + "、".join(removed)] if removed else [])


def modify_scene(prompt: str):
    p = prompt or ""
    if "观察者位于场景正前方入口开阔处" in p and "完整容纳全部场景，视野宏大开阔，无局促压迫感" in p:
        return p, "already-applied", []

    first_line = p.split("\n", 1)[0]
    is_legacy_standing = ("站位——" in first_line) or (
        "观察者" in first_line and ("微俯" in first_line or "一次看全" in first_line)
    )
    if is_legacy_standing:
        rest = p.split("\n", 1)[1] if "\n" in p else ""
        rest = rest.lstrip("\n")
        new = SCENE_RULE + ("\n" + rest if rest else "")
        return new, "replace-standing-line", []

    new = SCENE_RULE + "\n" + p.lstrip("\n")
    return new, "prepend-scene-rule", []


def safe_name(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:60]


def default_output(input_path: Path, data: dict) -> Path:
    title = safe_name(data.get("title") or "")
    rows = data.get("rows") if isinstance(data.get("rows"), list) else []
    n = len(rows)
    if title:
        name = f"{title}-资产提示词-共{n}个-已修改.json"
    else:
        name = f"资产提示词-共{n}个-已修改.json"
    return input_path.with_name(name)


def main(argv=None):
    ap = argparse.ArgumentParser(description="按漫剧工坊资产提示词规则改写导出 JSON 的提示词")
    ap.add_argument("input", help="插件导出的提示词 JSON 路径")
    ap.add_argument("-o", "--output", help="输出 JSON 路径（默认同目录：剧名-资产提示词-共N个-已修改.json）")
    ap.add_argument("--keep-prop-conflicts", action="store_true", help="保留道具原句里的冲突禁止项（默认会清理）")
    args = ap.parse_args(argv)

    in_path = Path(args.input)
    if not in_path.is_file():
        print(f"找不到输入文件：{in_path}", file=sys.stderr)
        return 2

    raw = in_path.read_text(encoding="utf-8-sig")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        print("不是有效的提示词导出 JSON（缺少 rows 数组）", file=sys.stderr)
        return 2

    global PROP_CONFLICTS
    if args.keep_prop_conflicts:
        PROP_CONFLICTS = PROP_CONFLICTS_OFF

    rows = data["rows"]
    snapshot = [dict(r) for r in rows]

    kind_count = Counter()
    act = defaultdict(Counter)
    skipped = defaultdict(list)
    notes = defaultdict(list)
    norm_rows = 0
    norm_hits = 0

    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        kind_count[kind] += 1
        prompt = row.get("prompt")
        if not isinstance(prompt, str):
            continue
        fixed = normalize_text(prompt)
        if fixed != prompt:
            norm_rows += 1
            norm_hits += len(re.findall(r"\\[nrt]", prompt))
            notes[kind].append(f"{row.get('name', '')}（{row.get('id', '')}）：已把字面 \\n / \\t 还原成真实换行/空格")
        prompt = fixed
        if kind == "characters":
            new, action, warns = modify_character(prompt)
        elif kind == "scenes":
            new, action, warns = modify_scene(prompt)
        elif kind == "props":
            new, action, warns = modify_prop(prompt)
        else:
            continue
        act[kind][action] += 1
        rows[i]["prompt"] = new
        label = f"{row.get('name', '')}（{row.get('id', '')}）"
        if action.startswith("skipped") or action == "append-composition-fallback":
            skipped[kind].append(label + "：" + "；".join(warns))
        elif warns:
            notes[kind].append(label + "：" + "；".join(warns))

    # 自检：除 prompt 外不得改动任何内容
    for before, after in zip(snapshot, rows):
        b = {k: v for k, v in before.items() if k != "prompt"}
        a = {k: v for k, v in after.items() if k != "prompt"}
        if b != a or list(before.keys()) != list(after.keys()):
            print("内部校验失败：有 prompt 以外的字段被改动", file=sys.stderr)
            return 3

    out_path = Path(args.output) if args.output else default_output(in_path, data)
    out_text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    out_path.write_text(out_text, encoding="utf-8")

    # ---------------------------- 报告 ----------------------------
    print(f"输入：{in_path}")
    print(f"输出：{out_path}")
    total = sum(kind_count.values())
    print("总数：{} 条（{}）".format(total, " / ".join(f"{k} {v}" for k, v in kind_count.items())))
    if norm_rows:
        print(f"规范化：{norm_rows} 条提示词里的字面转义符（\\n / \\t 共 {norm_hits} 处）已还原为真实换行/空格")

    labels = {
        "insert-before-forbidden": "插到【禁止项】上方",
        "replace-composition-section": "替换【构图】整段",
        "replace-embedded-composition": "改写内嵌构图句",
        "already-applied-cleanup": "已是新版 + 清理残留旧句",
        "append-composition-fallback": "未找到旧构图，直接追加（需人工 check）",
        "skipped-placeholder": "跳过（占位/无法识别）",
        "already-applied": "已是新版，跳过",
        "prepend-layout-paragraph": "开头加三视图排版段",
        "replace-standing-line": "替换旧站位句",
        "prepend-scene-rule": "开头加机位段",
    }
    for kind in ("characters", "scenes", "props"):
        if not kind_count.get(kind):
            continue
        parts = [f"{labels.get(k, k)} {v}" for k, v in act[kind].items()]
        print(f"{kind}：{kind_count[kind]} 条 → " + ("，".join(parts) if parts else "无变更"))
        for line in skipped[kind]:
            print("  · 跳过/注意：" + line)
        if notes[kind]:
            print(f"  · 提示（共 {len(notes[kind])} 条）：")
            for line in notes[kind][:20]:
                print("    - " + line)
            if len(notes[kind]) > 20:
                print(f"    - ……其余 {len(notes[kind]) - 20} 条同类")
    print("自检：除 rows[].prompt 外，其它字段与原文完全一致 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
