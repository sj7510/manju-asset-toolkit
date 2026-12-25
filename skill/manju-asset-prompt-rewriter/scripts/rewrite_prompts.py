#!/usr/bin/env python3
"""按《漫剧工坊处理资产提示词》规则，批量改写插件导出的资产提示词 JSON。

只修改 rows[].prompt，其它字段、顺序原样保留。
同时输出一份修改报告（Markdown + HTML），逐条给出前后对比。

用法：
    python rewrite_prompts.py <输入.json> [-o 输出.json]
"""
import argparse
import difflib
import html as html_mod
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# 规则原文（与 prompts/漫剧工坊处理资产提示词.md 保持一致）
# ---------------------------------------------------------------------------

# 人物：无【禁止项】时替换【构图】用的四行；有【禁止项】时整段插到它上面
CHAR_LINES = [
    "画面左侧40%为人物正脸特写，五官清晰，表情自然，直视镜头。",
    # 2026-12-25 起不再要求去头：正/侧视图与背视图一样保留完整头部及发型
    "画面右侧60%从左到右依次排列人物正视图、90度侧视图、背视图。",
    "人物自然站立，双臂自然下垂，双脚平行，三视图等比例、等间距、肩线对齐、脚底对齐，服装保持一致。",
    "去除所有配饰及手持道具，禁止佩戴任何首饰、手表、眼镜、包袋等配饰，不手持任何物品；无文字、无商标、无水印、无违禁物品，禁止人物重叠、遮挡、裁脚。背景纯白，无分割线，无条纹。",
]
CHAR_BLOCK = "\n\n".join(CHAR_LINES)
CHAR_SECTION = "【构图】16:9横构图。" + CHAR_LINES[0] + "\n\n" + "\n\n".join(CHAR_LINES[1:])

# 旧版构图里的去头句（v1.6 及以前生成的人物提示词含此句，重跑时自动去掉）
OLD_HEAD_CUT = "正视图与侧视图去头，从衣领开始展示，背视图保留完整头部及发型。"

# 道具：加在整段最前面
PROP_RULE = (
    "三视图排版，专业概念设计展示版式。构图：同一道具的三个完整视角横向并排——正面、侧面、背面，"
    "等距排列、高度对齐、尺寸一致。纯白无缝背景，无地面投影，干净柔和的影棚光线。三个视角中道具设定完全一致，"
    "形状、比例、颜色、细节在每个视角中相同。道具在各画面中居中，完整入镜不裁切，四周留有充足白边。焦点清晰，细节丰富。"
)

# 原文里若强调“清晰可读 / 字样”等，和模糊规则方向相反，在报告里提示
CLEAR_TEXT_HINT = re.compile(r"清晰可读|清晰可辨|清楚可读|字迹清晰|清晰、工整|可辨识|字样")

# 纸张/平面类道具：不做三视图，改用文字模糊规则，加在整段最前面
PAPER_BLUR_RULE = (
    "文字处理：纸面/牌面上的所有文字、数字、手写内容、签名与盖章一律做模糊虚化处理，只保留隐约的字体轮廓与排版痕迹，"
    "不出现任何可辨认、可读的具体文字内容；即使下方描述提到具体字样或清晰字体，也一律按模糊不可读呈现。"
)

# 电子 / 屏幕类道具（手机、电脑、电视、相机等）：仍做三视图，另加黑屏 + 无商业 logo 规则
ELECTRONIC_RULE = (
    "电子屏幕与标识：所有屏幕一律处于黑屏关闭状态，不显示任何画面、文字、图标、数字、界面或壁纸；"
    "机身、屏幕、配件及包装上不出现任何商业品牌、logo、商标、品牌名称或可辨认的标识，无法回避时做模糊或不显示处理。"
)

# 场景：加在整段最前面
SCENE_RULE = (
    "观察者位于场景正前方入口开阔处，微俯 15–25° 广角镜头，强纵深感，空间向四周延展放大，通透空旷，"
    "前景、中景、远景层次分明，完整容纳全部场景，视野宏大开阔，无局促压迫感"
)

# 道具原句中与「三视图」冲突、需要顺手清理的禁止项
PROP_CONFLICTS = ("禁止拼贴与多角度拼图", "禁止角色三视图版式")
PROP_CONFLICTS_OFF = ("禁止角色三视图版式",)

# 道具里「纸张/平面类」「球体/旋转对称类」不需要三视图的候选词。
# 只用于 --list-props 给 AI 打提示，是否跳过最终由 AI 逐条判断。
PAPER_HINTS = (
    "纸", "信", "文件", "方子", "处方", "病历", "报告", "合同", "协议", "证明", "证", "照", "表",
    "册", "报", "书", "卡", "档案", "材料", "文书", "裁定", "判决", "令", "单据", "单", "票据", "票",
    "发票", "收据", "借条", "收条", "传单", "海报", "地图", "卷轴", "钞票", "账", "截图", "清单",
    "记录", "同意书", "说明书", "标签", "通知", "方案", "原件", "本", "稿", "名片",
)


# 电子 / 屏幕类道具候选词（只看道具名，仅提示；是否加黑屏+无 logo 规则由 AI 判断）
ELECTRONIC_HINTS = (
    "手机", "电话", "平板", "电脑", "笔记本", "显示器", "屏幕", "电视", "相机", "摄像", "摄像头", "监控",
    "投影", "打印机", "复印机", "扫描", "收音机", "录音", "音响", "音箱", "耳机", "遥控", "计算器",
    "路由", "交换机", "服务器", "U盘", "硬盘", "充电", "电池", "电子表", "手表", "手环", "游戏机",
    "键盘", "鼠标", "无人机", "对讲", "刷卡机", "收银机", "取款机", "验钞", "监护仪", "心电图",
    "检测仪", "彩超", "播放器", "扩音器", "喇叭",
)


# 电子类道具原文里若写了“屏幕亮着 / 显示微信界面 / 播放视频 / 投射 PPT”等亮屏内容，
# 除了开头加黑屏规则，还要逐句删掉这些描写（黑屏后不可能有画面）。
SCREEN_GLOW_PHRASE = re.compile(r"屏幕发光(材质|质感|效果)")
# 亮屏 / 显示内容触发（按分句判断；命中后连同后续描述性分句一起删，遇到结构/材质分句停下）
SCREEN_TRIGGERS = (
    # 屏幕（显示器/监视器/屏）+ … + 点亮/亮着/显示/呈现/投射/播放/弹出…
    re.compile(
        r"(?:屏幕|显示屏|显示器|监视器|液晶屏|触控屏|手机屏|电脑屏|电视屏|平板屏|大屏|小屏|屏)幕?"
        r"[^，,。；;！？!?\n]{0,12}?"
        r"(?:点亮|亮起|亮着|发亮|发光|亮屏|处于亮屏|显示|呈现|投射|投影出|投影着|正在投影|播放|弹出|跳出|停留在|停在)"
    ),
    # 点亮/打开 + 屏幕
    re.compile(r"(?:点亮|亮起|打开|开启)(?:了)?(?:手机|电脑|电视)?(?:屏幕|显示屏|显示器|屏)"),
    # 手机/平板等 + 亮着/显示/播放
    re.compile(
        r"(?:手机|平板|电脑|电视|手表|手环|相机|摄像机)[^，,。；;！？!?\n]{0,8}?"
        r"(?:点亮|亮着|显示|呈现|播放|投射|投影|亮屏|发光)"
    ),
    # 无“屏幕”字样，但明显是亮屏内容
    re.compile(
        r"亮屏|锁屏界面|来电显示|聊天界面|聊天记录界面|视频通话界面|弹窗界面|界面显示|"
        r"显示着(?:微信|聊天|来电|消息|照片|视频|图片|新闻|内容|时间|数字|文字)"
    ),
    # 发光层 / 屏幕亮光 等
    re.compile(r"发光层|发光屏幕|屏幕亮光|屏幕光线|屏幕发光(?!材质)"),
    # 屏幕上（的）是/为/有 界面、画面、照片等
    re.compile(
        r"屏幕(?:上|中|里|内)?[^，,。；;！？!?\n]{0,6}(?:是|为|有)[^，,。；;！？!?\n]{0,8}?"
        r"(?:界面|画面|壁纸|视频|照片|图片|聊天|消息|锁屏|二维码|内容)"
    ),
    re.compile(r"显示内容(?:为|是|[:：])"),
)
# 否定/关闭状态的分句不算亮屏（“不显示”“黑屏”“息屏”“禁止出现画面”等）
SCREEN_NEG_RE = re.compile(
    r"(?:不|未|无|没有|没|勿|非|禁止|严禁|不得|避免|不要|不能|不可|绝不)(?:再|会|能|可|要|得)?"
    r"(?:显示|呈现|播放|投射|投影|点亮|亮起|发光|发亮|出现|露出|打开)"
    r"|黑屏|息屏|关屏|熄屏|关闭状态|半合"
)
# 分句以否定/禁止开头：属于规则约束，保留（如“不出现第二件实体道具和清晰人物”）
SCREEN_KEEP_NEG = re.compile(
    r"^(?:但|但是|不过|而|同时|另外|此外|并且|并|且)?\s*"
    r"(?:不|无|没有|未|禁止|严禁|不得|避免|不要|不能|不可|绝不|勿|非)"
)
# 屏幕内容延续分句的标志词（即使含“玻璃”等结构词，也属于屏幕里的画面）
SCREEN_CONTENT_CONT = re.compile(
    r"画面|内容|影像|视频|照片|图片|图像|界面|壁纸|图标|文字|字迹|字样|数字|"
    r"标题|正文|排版|版式|投影|投射|发光|亮光|反光|噪点|轮廓|身影|人物|儿童|窗框|风景|景色|"
    r"聊天|消息|来电|锁屏|新闻|配图|占位|清晰度|动画|特效|光影|暂停|进度|字幕"
)
# 道具本身结构/材质分句：删完亮屏描写就停下，避免误删正常外观描述
SCREEN_STRUCT = re.compile(
    r"机身|中框|边框|背板|背面|后盖|外壳|金属|塑料|橡胶|玻璃|镜片|镜头|按键|物理按键|接口|充电口|"
    r"充电接口|扬声器|麦克风|摄像头|螺丝|接缝|铰链|握把|提手|肩带|挂绳|手绳|尺寸|比例|厚度|重量|"
    r"漆面|颜色|材质|质感|纹理|磨损|划痕|指纹|污渍|灰尘|掉漆|氧化|做旧|年代感|工艺|结构|"
    r"边缘|圆角|弧度|涂层|镀膜|背光|支架|底座|线缆|数据线|插头|插孔|卡槽|识别"
)


def _screen_clause_is_trigger(clause: str) -> bool:
    c = clause.strip()
    if not c or SCREEN_NEG_RE.search(c):
        return False
    return any(p.search(c) for p in SCREEN_TRIGGERS)


def _strip_screen_sentence(body: str):
    """处理一个句子（不含句末标点）里的亮屏/显示内容描写。
    返回 (新句子或 None 表示整句删除, 删掉的片段列表, 是否有改动)。"""
    clauses = re.findall(r"[^，,]+[，,]?", body)
    if not clauses:
        return body, [], False
    t = next((i for i, c in enumerate(clauses) if _screen_clause_is_trigger(c)), None)
    if t is None:
        return body, [], False
    end = t + 1
    while end < len(clauses):
        c = clauses[end].strip().strip("，,")
        if not c:
            end += 1
            continue
        # 否定/禁止规则保留，并停止继续删除
        if SCREEN_KEEP_NEG.match(c):
            break
        # 明显的屏幕画面延续描写（优先于结构词，避免“隔着玻璃有反光与噪点”被保留）
        if SCREEN_CONTENT_CONT.search(c):
            end += 1
            continue
        # 转入机身/材质等正常外观描写：停下
        if SCREEN_STRUCT.search(c):
            break
        # 其余仍是承接亮屏的描述：继续删
        end += 1
    removed = "".join(clauses[t:end]).strip()
    snip = re.sub(r"\s+", "", removed).strip("，,。；;：:、")[:40]
    if len(re.sub(r"\s+", "", removed).strip("，,。；;：:、")) > 40:
        snip += "…"
    kept = clauses[:t] + clauses[end:]
    new_body = "".join(kept)
    new_body = re.sub(r"^[，,\s]+", "", new_body)
    if not kept[:t]:
        new_body = re.sub(r"^(?:但|但是|不过|而|并且|并|且|同时|另外|此外)\s*", "", new_body)
    new_body = re.sub(r"[，,]{2,}", "，", new_body)
    new_body = re.sub(r"[，,：:、]\s*$", "", new_body).strip()
    if not new_body:
        return None, [f"「{snip}」"] if snip else [], True
    return new_body, [f"「{snip}」"] if snip else [], True


def strip_screen_content(text: str):
    """逐句删除电子类道具原文里的亮屏/显示内容描写，并把“屏幕发光材质”改成“屏幕材质”。
    返回 (新文本, 删除/改动项列表, 残留疑似描写列表)。"""
    p = text or ""
    items = []

    def _glow(m):
        kind = m.group(1)
        rep = {"材质": "屏幕材质", "质感": "屏幕质感", "效果": "屏幕效果"}[kind]
        items.append(f"「{m.group(0)}」→「{rep}」")
        return rep

    p = SCREEN_GLOW_PHRASE.sub(_glow, p)

    out_lines = []
    for line in p.split("\n"):
        segs = re.findall(r"[^。！？!?；;]+[。！？!?；;]?", line)
        if not segs:
            out_lines.append(line)
            continue
        parts = []
        for seg in segs:
            m = re.match(r"^(.*?)([。！？!?；;]?)$", seg, re.S)
            body, term = m.group(1), m.group(2)
            new_body, snips, changed = _strip_screen_sentence(body)
            items.extend(snips)
            if new_body is None:
                continue
            parts.append((new_body + term) if changed else seg)
        out_lines.append("".join(parts))
    out = "\n".join(out_lines)
    out = re.sub(r"[，,]\s*([。；;！？!?])", r"\1", out)
    out = re.sub(r"^[\n]+", "", out)

    # 残留检测：处理完仍能命中的疑似亮屏描写，提示人工确认
    residues = []
    for line in out.split("\n"):
        for seg in re.findall(r"[^。！？!?；;]+[。！？!?；;]?", line):
            body = seg.rstrip("。！？!?；;")
            for cl in re.findall(r"[^，,]+", body):
                if _screen_clause_is_trigger(cl):
                    s = re.sub(r"\s+", "", cl)[:32]
                    if s not in residues:
                        residues.append(s)
    return out, items, residues


def guess_prop_type(name: str, prompt: str = ""):
    """给 --list-props 的疑似标签（只看道具名，仅提示；是否免三视图 / 加电子规则由 AI 逐条判断）。
    只有纸张/平面类才可能不做三视图，其余道具（含球体、圆柱、电子类等）一律照做三视图。"""
    name = str(name or "")
    tags = []
    if any(k in name for k in ELECTRONIC_HINTS):
        tags.append("疑似电子/屏幕")
    elif any(k in name for k in PAPER_HINTS if not (k == "书" and "书包" in name)):
        tags.append("疑似纸张/平面")
    return tags


PAPER_ACTIONS = ("paper-blur", "paper-blur-remove-layout", "paper-remove-layout")


def parse_skip_specs(specs, default_reason="纸张/平面类，无需三视图"):
    """把 --skip-three-view / --electronics 的多个值展开为 {ID 或 名称: 原因}。"""
    out = {}
    for chunk in specs or []:
        for item in re.split(r"[,，\n]+", chunk or ""):
            item = item.strip()
            if not item:
                continue
            key, reason = item, default_reason
            for sep in ("=", "：", ":"):
                if sep in item:
                    k, r = item.split(sep, 1)
                    if k.strip() and r.strip():
                        key, reason = k.strip(), r.strip()
                    break
            out[key] = reason
    return out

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


OLD_ACC_SENT = "去除所有配饰及手持道具，无文字"
NEW_ACC_SENT = "去除所有配饰及手持道具，禁止佩戴任何首饰、手表、眼镜、包袋等配饰，不手持任何物品；无文字"

# 人物一律不允许任何配饰 / 手持道具：
# 1) 「配饰：…」「道具：…」这类整句（行首、段中、句号后都可能出现；兼容列表项 "- 配饰：…"）
ACC_CLAUSE = re.compile(
    r"(^|\n|。|；)[ \t]*(?:[-*·•][ \t]*)?(?:配饰|饰品|道具|手持道具|配饰与道具|配饰及道具)\s*[：:][^。\n]*。?"
)
# 2) 【配饰】整小节
ACC_SECTION = re.compile(r"\n*【(?:配饰|饰品|配饰与道具|配饰及道具|道具)】[^\n]*\n*")
# 删完描写后，正文里仍可能残留的配饰相关词（只提示人工确认，不自动改句）
ACC_RESIDUE_WORDS = (
    "配饰", "饰品", "首饰", "银饰", "金饰", "手表", "腕表", "怀表", "耳钉", "耳环", "项链", "手链",
    "手镯", "玉镯", "戒指", "眼镜", "墨镜", "老花镜", "袖扣", "工牌", "胸针", "发卡", "发饰",
    "领带", "领结", "书包", "背包", "挎包", "包袋", "玩具", "手包", "提包", "雨伞", "拐杖", "手持",
)


def strip_accessories(text: str):
    """删除人物提示词里的配饰 / 手持道具描写，返回 (新文本, 删除处数, 删掉的片段标签)。"""
    out = text
    items = []

    def _cut_section(m):
        items.append("【配饰】小节")
        return "\n\n"

    out = ACC_SECTION.sub(_cut_section, out)

    def _cut_clause(m):
        seg = m.group(0)[len(m.group(1)):].strip()
        label = re.split(r"[：:]", seg, maxsplit=1)[0].strip()
        items.append(label + "段")
        return m.group(1)

    out = ACC_CLAUSE.sub(_cut_clause, out)
    if out != text:
        out = re.sub(r"[，,]\s*[，,]", "，", out)
        out = re.sub(r"[；;]\s*(?=。|\n|$)", "", out)
        out = re.sub(r"[，,]\s*([。；])", r"\1", out)
        out = re.sub(r"\n{3,}", "\n\n", out)
    return out, len(items), items


# 正文（服装 / 气质等段落）里仍写着的配饰，自动删掉对应的列举项或分句
ACC_WORDS = (
    "配饰", "领带", "领结", "袖扣", "袖钉", "领针", "胸针", "发卡", "发夹", "发饰", "头饰",
    "耳环", "耳钉", "耳坠", "项链", "吊坠", "手链", "手镯", "玉镯", "戒指",
    "手表", "腕表", "怀表", "眼镜", "墨镜", "老花镜", "太阳镜",
    "银饰", "金饰", "首饰", "饰品", "书包", "背包", "挎包", "手包", "提包", "钱包",
    "工牌", "胸牌", "名牌", "徽章",
)
ACC_TOKEN = "(?:" + "|".join(ACC_WORDS) + ")"


def strip_accessory_mentions(text: str):
    """删掉服装/气质等正文里提到的配饰：先删含配饰词的括号注释，再删含配饰词的列举项/分句。
    标准禁止句（已带「禁止佩戴任何首饰、手表、眼镜…」）原样保留。"""
    hits = []

    def _keep(m):
        return "\x00" + str(len(hits) - 1) + "\x00"

    out = text
    guards = []
    for g in (NEW_ACC_SENT, OLD_ACC_SENT, "去除所有配饰及手持道具"):
        if g in out:
            token = "\x01G%d\x01" % len(guards)
            guards.append((token, g))
            out = out.replace(g, token)

    def _paren(m):
        hits.append(m.group(0).strip("（）()"))
        return ""

    out = re.sub(r"[（(][^（）()]*" + ACC_TOKEN + r"[^（）()]*[）)]", _paren, out)

    def _item(m):
        frag = m.group(0)[len(m.group("sep")):].strip()
        if frag:
            hits.append(frag[:40])
        return m.group("sep")

    out = re.sub(
        r"(?P<sep>^|[、，：；。\n])[^、，：；。\n]*" + ACC_TOKEN + r"[^、，：；。\n]*",
        _item, out,
    )
    if hits:
        for a, b in (("，。", "。"), ("；。", "。"), ("、。", "。"), ("：。", "。"),
                     ("、，", "，"), ("，、", "，"), ("；，", "；"), ("，；", "；"),
                     ("：，", "："), ("：；", "："), ("；；", "；"), ("，，", "，"),
                     ("、、", "、"), ("：、", "：")):
            while a in out:
                out = out.replace(a, b)
        out = re.sub(r"\n{3,}", "\n\n", out)
    for token, g in guards:
        out = out.replace(token, g)
    return out, hits


def accessory_residue(text: str):
    """删完配饰描写后，正文里仍出现的配饰相关词（排除标准禁止句本身与否定/禁止语境）。"""
    body = text
    for sent in (CHAR_LINES[3], CHAR_SECTION, CHAR_BLOCK, NEW_ACC_SENT, OLD_ACC_SENT, "去除所有配饰及手持道具"):
        body = body.replace(sent, "")
    hits = []
    for clause in re.split(r"[，,。；;！!？?\n]+", body):
        c = clause.strip()
        if not c:
            continue
        for w in ACC_RESIDUE_WORDS:
            if w in c and w not in hits:
                idx = c.find(w)
                prefix = c[:idx]
                if re.search(r"(?:不|无|未|没有|禁止|严禁|拒绝|不得|避免|不要|不能|不可|非|勿)", prefix[-6:]):
                    continue
                if re.search(r"拒绝|禁止|严禁|不得|避免|不要|不能|不可", prefix):
                    continue
                hits.append(w)
    return hits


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
    hits = accessory_residue(text)
    if hits:
        warns.append("仍含配饰相关词：" + "、".join(hits) + "（配饰描写已整句删除，这是正文残留，建议人工确认是否再改）")
    return warns


def cleanup_character(p: str):
    """已是新版的人物提示词，仍可能残留旧句 / 旧禁止句。返回 (文本, 提示列表)。"""
    warns = []
    out = p
    if OLD_HEAD_CUT in out:
        # 只删这一句，其余文字与标点原样保留，避免顺带改动其它内容
        out = out.replace(OLD_HEAD_CUT, "", 1)
        warns.append("已去掉旧构图里的去头句（「正视图与侧视图去头，从衣领开始展示，背视图保留完整头部及发型」）")
    if "证件照" in out:
        cut = COMP_EMBED.sub("", out, count=1)
        if cut != out:
            out = clean_punct(cut)
            warns.append("已清理残留的旧构图句（含「证件照」）")
    out, n = normalize_stance(out)
    if n:
        warns.append(f"已清理旧姿态表述 {n} 处")
    if "禁止佩戴任何首饰" not in out and OLD_ACC_SENT in out:
        out = out.replace(OLD_ACC_SENT, NEW_ACC_SENT, 1)
        warns.append("已把配饰禁止句更新为「禁止佩戴任何首饰、手表、眼镜、包袋等配饰」")
    out, acc_hits = strip_accessory_mentions(out)
    if acc_hits:
        wins = list(dict.fromkeys(acc_hits))
        warns.append("已删除正文里的配饰描写：" + "、".join(wins[:6]) + (" 等" if len(wins) > 6 else ""))
    return out, warns


def _char_result(new, action, acc_warn="", extra=()):
    out, warns = cleanup_character(new)
    warns = ([acc_warn] if acc_warn else []) + list(extra) + warns
    warns.extend(w for w in char_warnings(out) if not w.startswith("残留旧"))
    return out, action, warns


def modify_character(prompt: str):
    """返回 (新提示词, 动作, 提示/警告列表)"""
    p = prompt or ""
    s = p.strip()
    if len(s) < 30 or not any(k in p for k in ("三视图", "证件照", "【构图】", "【禁止项】")):
        return p, "skipped-placeholder", ["提示词过短或不像人物设定（疑似占位），保持原样"]

    # 人物任何造型都不允许配饰 / 手持道具：先删掉相关描写（所有分支共用）
    base, acc_n, acc_items = strip_accessories(p)
    acc_warn = f"已删除配饰/手持道具描写 {acc_n} 处（{'、'.join(acc_items)}）" if acc_n else ""

    # 幂等：已经改过就不再套规则；但仍清理残留的旧句/旧姿态/配饰
    if "画面左侧40%为人物正脸特写" in base and "画面右侧60%从左到右依次排列人物正视图、90度侧视图、背视图" in base:
        out, warns = cleanup_character(base)
        extra = ([acc_warn] if acc_warn else []) + list(warns)
        extra.extend(w for w in char_warnings(out) if not w.startswith("残留旧"))
        return out, ("already-applied-cleanup" if out != p else "already-applied"), extra

    # 情况 A：有【禁止项】→ 加到它上面
    if "【禁止项】" in base:
        idx = base.find("【禁止项】")
        head = base[:idx].rstrip("\n")
        tail = base[idx:]
        new = (head + "\n\n" if head else "") + CHAR_BLOCK + "\n\n" + tail
        return _char_result(new, "insert-before-forbidden", acc_warn)

    # 情况 B1：有【构图】小节 → 整段替换
    m = COMP_SECTION.search(base)
    if m:
        new = base[:m.start()] + CHAR_SECTION + base[m.end():]
        return _char_result(new, "replace-composition-section", acc_warn)

    # 情况 B2：构图句嵌在段落里 → 删掉旧句，在原段落后面补【构图】块
    m = COMP_EMBED.search(base)
    if m:
        para_start = base.rfind("\n\n", 0, m.start()) + 2
        para_end = base.find("\n\n", m.end())
        if para_end < 0:
            para_end = len(base)
        para = base[para_start:para_end]
        cleaned = COMP_EMBED.sub("", para, count=1)
        cleaned = clean_punct(cleaned).strip().strip("，,、 ")
        new_para = (cleaned + "\n\n" if cleaned else "") + CHAR_SECTION
        new = base[:para_start] + new_para + base[para_end:]
        return _char_result(new, "replace-embedded-composition", acc_warn)

    # 兜底：找不到旧构图，直接追加（会出现在报告里，需人工看一眼）
    new = base.rstrip() + "\n\n" + CHAR_SECTION
    return _char_result(new, "append-composition-fallback", acc_warn, ["未找到旧构图段，已直接追加【构图】"])


def modify_prop(prompt: str, paper_reason: str = "", elec_reason: str = ""):
    """paper_reason 非空（或原文已带 PAPER_BLUR_RULE）= 纸张/平面类道具：
    不做三视图、不加三视图排版段；把「文字模糊」规则放到整段最前面。
    若原文之前加过三视图排版段，则把那一段移除。
    elec_reason 非空（或原文已带 ELECTRONIC_RULE）= 电子/屏幕类道具：仍做三视图，
    在三视图排版段后面加一条电子规则（屏幕黑屏、不出现商业 logo），并逐句删除原文里
    的亮屏/显示内容描写（屏幕亮着、显示界面/画面/视频等）。其余道具照旧做三视图。"""
    p = prompt or ""
    has_blur = PAPER_BLUR_RULE in p

    if paper_reason or has_blur:
        body = p
        removed_layout = False
        if PROP_RULE in body:
            body = body.replace(PROP_RULE, "", 1).lstrip("\n")
            removed_layout = True
        warns = []
        if paper_reason:
            warns.append(f"纸张/平面类道具（{paper_reason}），不做三视图")
        if not has_blur:
            body = PAPER_BLUR_RULE + "\n" + body.lstrip("\n")
        if removed_layout and has_blur:
            action = "paper-remove-layout"
        elif removed_layout:
            action = "paper-blur-remove-layout"
        elif has_blur:
            action = "already-applied"
        else:
            action = "paper-blur"
        if removed_layout:
            warns.append("已移除此前加上的三视图排版段")
        if CLEAR_TEXT_HINT.search(body.replace(PAPER_BLUR_RULE, "")):
            warns.append("原文含“清晰可读 / 字样”等清晰文字描述，已由开头文字模糊规则覆盖；若出图仍清晰可手动删掉原文对应句")
        return body, action, warns

    has_elec = ELECTRONIC_RULE in p
    need_elec = bool(elec_reason) or has_elec
    if not need_elec:
        if PROP_RULE in p:
            return p, "already-applied", []
        body = p.lstrip("\n")
        removed = []
        for phrase in PROP_CONFLICTS:
            if phrase in body:
                body = re.sub(r"[、，,]?\s*" + re.escape(phrase), "", body)
                removed.append(phrase)
        body = clean_punct(body)
        new = PROP_RULE + "\n" + body
        warns = ["已清理冲突禁止项：" + "、".join(removed)] if removed else []
        return new, "prepend-layout-paragraph", warns

    # 电子/屏幕类：先拆出规则前缀，逐句删掉原文里的亮屏/显示内容描写，再按需重新拼回
    has_layout = PROP_RULE in p
    core = p
    if has_elec:
        core = core.replace(ELECTRONIC_RULE + "\n", "", 1)
        core = core.replace(ELECTRONIC_RULE, "", 1)
    if has_layout:
        core = core.replace(PROP_RULE + "\n", "", 1)
        core = core.replace(PROP_RULE, "", 1)
    core = core.lstrip("\n")

    core, screen_items, residues = strip_screen_content(core)

    elec_warn = []
    if elec_reason:
        elec_warn.append(f"电子/屏幕类道具（{elec_reason}）：屏幕黑屏、不出现任何商业品牌 logo")
    if not has_elec:
        elec_warn.append("已加电子屏幕规则（黑屏、无品牌 logo）")
    elif elec_reason:
        elec_warn.append("原提示词已含电子屏幕规则，未重复添加")
    if screen_items:
        elec_warn.append(f"已删除原亮屏/显示描写 {len(screen_items)} 处：" + "、".join(screen_items))
    for r in residues:
        elec_warn.append(f"仍含疑似屏幕显示描写「{r}」，建议人工确认")

    # 顺手清理与“三视图排版”直接冲突的禁止项
    removed = []
    for phrase in PROP_CONFLICTS:
        if phrase in core:
            core = re.sub(r"[、，,]?\s*" + re.escape(phrase), "", core)
            removed.append(phrase)
    if removed:
        core = clean_punct(core)
        elec_warn.append("已清理冲突禁止项：" + "、".join(removed))

    if has_elec and has_layout:
        if screen_items or removed:
            action = "clean-electronic-screen"
        else:
            return p, "already-applied", (elec_warn if residues else [])
    elif not has_elec:
        action = "add-electronic-rule" if has_layout else "prepend-layout-electronic"
    else:
        action = "prepend-layout-electronic"

    new = PROP_RULE + "\n" + ELECTRONIC_RULE + "\n" + core.lstrip("\n")
    return new, action, elec_warn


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


def default_report_paths(out_path: Path):
    """报告与输出 JSON 同目录、同前缀：<剧名>-资产提示词-共N个-修改报告.md / .html"""
    stem = out_path.stem
    if stem.endswith("-已修改"):
        stem = stem[: -len("-已修改")]
    base = out_path.with_name(stem + "-修改报告")
    return base.with_suffix(".md"), base.with_suffix(".html")


# ---------------------------------------------------------------------------
# 报告：动作标签与说明
# ---------------------------------------------------------------------------

KIND_ORDER = ("characters", "scenes", "props")
KIND_LABELS = {"characters": "人物", "scenes": "场景", "props": "道具"}

ACTION_LABELS = {
    "insert-before-forbidden": "插到【禁止项】上方",
    "replace-composition-section": "替换【构图】整段",
    "replace-embedded-composition": "改写内嵌构图句",
    "already-applied-cleanup": "已是新版 + 清理残留旧句",
    "append-composition-fallback": "未找到旧构图，直接追加（需人工确认）",
    "skipped-placeholder": "跳过（占位/无法识别）",
    "already-applied": "已是新版，跳过",
    "prepend-layout-paragraph": "开头加三视图排版段",
    "prepend-layout-electronic": "开头加三视图 + 电子屏幕规则",
    "add-electronic-rule": "已有三视图段，补加电子屏幕规则",
    "clean-electronic-screen": "已有电子规则，删除原亮屏描写",
    "replace-standing-line": "替换旧站位句",
    "prepend-scene-rule": "开头加机位段",
    "paper-blur": "纸张类：加文字模糊段（不做三视图）",
    "paper-blur-remove-layout": "纸张类：移除原三视图段 + 加文字模糊段",
    "paper-remove-layout": "纸张类：移除原三视图段",
}

ACTION_DESC = {
    "insert-before-forbidden": "把人物三视图四行提示词整段插入【禁止项】之前",
    "replace-composition-section": "把原【构图】整段替换为新的四行人物三视图提示词",
    "replace-embedded-composition": "删除段落里内嵌的旧构图句，并在原段落末尾补上【构图】新块",
    "already-applied-cleanup": "已是新版人物提示词，仅清理了残留的旧构图句 / 旧姿态 / 去头句",
    "append-composition-fallback": "没有找到旧构图段，直接把【构图】新块追加到末尾，请人工检查",
    "skipped-placeholder": "提示词过短或不像人物设定（疑似占位），保持原样",
    "already-applied": "已经是新版提示词，无需改动",
    "prepend-layout-paragraph": "在整段最前面加上「三视图排版」段，并清理了冲突的禁止项",
    "prepend-layout-electronic": "在整段最前面加上「三视图排版」段，紧接一条「电子屏幕与标识」规则（屏幕黑屏、不出现商业品牌 logo），逐句删除原文里的亮屏/显示内容描写，并清理冲突的禁止项",
    "add-electronic-rule": "原提示词已有三视图排版段，在它后面补上「电子屏幕与标识」规则（屏幕黑屏、不出现商业品牌 logo），并逐句删除原文里的亮屏/显示内容描写",
    "clean-electronic-screen": "原提示词已有电子屏幕规则，逐句删除原文里残留的亮屏/显示内容描写（屏幕亮着、显示界面/画面、播放视频等），避免与黑屏规则冲突",
    "replace-standing-line": "把开头的旧站位短句替换成规则里的长机位段",
    "prepend-scene-rule": "在整段最前面加上机位段「观察者位于场景正前方入口开阔处…」",
    "paper-blur": "纸张/平面类道具不做三视图；在整段最前面加「文字处理」规则：纸面文字全部模糊虚化，只保留隐约字体轮廓，不出现可辨认的具体内容",
    "paper-blur-remove-layout": "纸张/平面类道具原先加过三视图排版段，已移除，并在整段最前面加「文字处理」模糊规则",
    "paper-remove-layout": "纸张/平面类道具已有文字模糊规则，本次仅移除原先加上的三视图排版段",
}

ATTENTION_MARKS = ("仍含", "未找到", "跳过", "占位", "建议人工")


def attention_reasons(rec: dict):
    """该条是否需要人工确认/留意（而非纯信息提示）。"""
    warns = rec.get("warns") or []
    if rec.get("action") in ("append-composition-fallback", "skipped-placeholder"):
        return list(warns)
    return [w for w in warns if w.startswith(ATTENTION_MARKS)]


def info_reasons(rec: dict):
    warns = rec.get("warns") or []
    if rec.get("action") in ("append-composition-fallback", "skipped-placeholder"):
        return []
    return [w for w in warns if not w.startswith(ATTENTION_MARKS)]


def label_of(rec: dict) -> str:
    return ACTION_LABELS.get(rec.get("action", ""), rec.get("action", ""))


# ---------------------------------------------------------------------------
# 对比：行级 diff + 行内字符级高亮
# ---------------------------------------------------------------------------

TOKEN_RE = re.compile(r"[A-Za-z0-9]+|\s+|.")
MAX_INLINE_LEN = 4000


def build_diff(before: str, after: str, context: int = 2):
    """返回 [('eq'|'del'|'ins'|'mod'|'gap', old_or_count, new_or_None), ...]"""
    a = before.split("\n")
    b = after.split("\n")
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    raw = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            raw.extend(("eq", a[i1 + k], b[j1 + k]) for k in range(i2 - i1))
        elif tag == "delete":
            raw.extend(("del", a[k], None) for k in range(i1, i2))
        elif tag == "insert":
            raw.extend(("ins", None, b[k]) for k in range(j1, j2))
        else:
            old, new = a[i1:i2], b[j1:j2]
            m = min(len(old), len(new))
            raw.extend(("mod", old[k], new[k]) for k in range(m))
            raw.extend(("del", old[k], None) for k in range(m, len(old)))
            raw.extend(("ins", None, new[k]) for k in range(m, len(new)))

    keep = [False] * len(raw)
    for idx, row in enumerate(raw):
        if row[0] != "eq":
            for k in range(max(0, idx - context), min(len(raw), idx + context + 1)):
                keep[k] = True

    out = []
    gap = 0
    for idx, row in enumerate(raw):
        if keep[idx]:
            if gap:
                out.append(("gap", gap, None))
                gap = 0
            out.append(row)
        else:
            gap += 1
    if gap:
        out.append(("gap", gap, None))
    return out


def diff_stats(rows):
    n_mod = sum(1 for r in rows if r[0] == "mod")
    n_del = sum(1 for r in rows if r[0] == "del")
    n_ins = sum(1 for r in rows if r[0] == "ins")
    return n_mod, n_del, n_ins


def diff_stat_text(rows) -> str:
    n_mod, n_del, n_ins = diff_stats(rows)
    parts = []
    if n_mod:
        parts.append(f"原地改写 {n_mod} 行")
    if n_del:
        parts.append(f"删除 {n_del} 行")
    if n_ins:
        parts.append(f"新增 {n_ins} 行")
    return "、".join(parts) if parts else "无行级变化"


def _inline_opcodes(a: str, b: str):
    ta, tb = TOKEN_RE.findall(a), TOKEN_RE.findall(b)
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        yield tag, "".join(ta[i1:i2]), "".join(tb[j1:j2])


def inline_pair_html(a: str, b: str):
    """返回 (旧行HTML, 新行HTML)，差异片段用 <del>/<ins> 包住。"""
    if len(a) > MAX_INLINE_LEN or len(b) > MAX_INLINE_LEN:
        return f"<del>{esc(a)}</del>", f"<ins>{esc(b)}</ins>"
    old_parts, new_parts = [], []
    for tag, oa, nb in _inline_opcodes(a, b):
        if tag == "equal":
            old_parts.append(esc(oa))
            new_parts.append(esc(nb))
        elif tag == "delete":
            old_parts.append(f"<del>{esc(oa)}</del>")
        elif tag == "insert":
            new_parts.append(f"<ins>{esc(nb)}</ins>")
        else:
            if oa:
                old_parts.append(f"<del>{esc(oa)}</del>")
            if nb:
                new_parts.append(f"<ins>{esc(nb)}</ins>")
    return "".join(old_parts), "".join(new_parts)


def diff_md(rows) -> str:
    lines = []
    for kind, x, y in rows:
        if kind == "eq":
            lines.append(" " + x)
        elif kind == "del":
            lines.append("-" + x)
        elif kind == "ins":
            lines.append("+" + y)
        elif kind == "mod":
            lines.append("-" + x)
            lines.append("+" + y)
        else:
            lines.append(f"  ⋯ 中间 {x} 行未变")
    body = "\n".join(lines).replace("```", "ʼʼʼ")
    return "```diff\n" + body + "\n```"


def diff_html(rows) -> str:
    out = []
    for kind, x, y in rows:
        if kind == "eq":
            out.append(f'<div class="ln eq"><span class="mk"> </span><span class="tx">{esc(x) or "&nbsp;"}</span></div>')
        elif kind == "del":
            out.append(f'<div class="ln del"><span class="mk">-</span><span class="tx">{esc(x) or "&nbsp;"}</span></div>')
        elif kind == "ins":
            out.append(f'<div class="ln ins"><span class="mk">+</span><span class="tx">{esc(y) or "&nbsp;"}</span></div>')
        elif kind == "mod":
            old_html, new_html = inline_pair_html(x, y)
            out.append(f'<div class="ln del mod"><span class="mk">-</span><span class="tx">{old_html or "&nbsp;"}</span></div>')
            out.append(f'<div class="ln ins mod"><span class="mk">+</span><span class="tx">{new_html or "&nbsp;"}</span></div>')
        else:
            out.append(f'<div class="ln gap"><span>⋯ 中间 {x} 行未变</span></div>')
    return '<div class="diff">' + "\n".join(out) + "</div>"


def esc(s: str) -> str:
    return html_mod.escape(str(s), quote=True)


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------

def summarize(records, kind_count):
    per = {}
    for kind in KIND_ORDER:
        recs = [r for r in records if r["kind"] == kind]
        if not kind_count.get(kind):
            continue
        per[kind] = {
            "total": kind_count[kind],
            "processed": len(recs),
            "changed": sum(1 for r in recs if r["changed"]),
            "unchanged": sum(1 for r in recs if not r["changed"]),
            "attention": [r for r in recs if attention_reasons(r)],
            "actions": Counter(r["action"] for r in recs),
        }
    return per


# ---------------------------------------------------------------------------
# Markdown 报告
# ---------------------------------------------------------------------------

def build_markdown_report(ctx: dict) -> str:
    records = ctx["records"]
    per = ctx["per"]
    title = ctx["title"]
    total = ctx["total"]
    changed = sum(1 for r in records if r["changed"])
    unchanged = len(records) - changed
    att = [r for r in records if attention_reasons(r)]
    paper_items = [r for r in records if r.get("paper")]
    elec_items = [r for r in records if r.get("elec")]
    norm = ctx["norm"]

    s = []
    A = s.append
    A(f"# 资产提示词修改报告{(' — ' + title) if title else ''}")
    A("")
    A(f"- 输入：`{ctx['in_name']}`")
    A(f"- 输出：`{ctx['out_name']}`")
    A(f"- 生成时间：{ctx['generated_at']}")
    A(f"- 规则：manju-asset-prompt-rewriter（《漫剧工坊处理资产提示词》）")
    A("")
    A("## 一、总览")
    A("")
    A("| 指标 | 数量 |")
    A("| --- | ---: |")
    A(f"| 提示词总数 | {total} |")
    A(f"| 已修改 | {changed} |")
    A(f"| 未改动 | {unchanged} |")
    A(f"| 需人工确认 | {len(att)} |")
    A(f"| 纸张类道具（免三视图 + 文字模糊） | {len(paper_items)} |")
    A(f"| 电子类道具（黑屏 + 无品牌 logo） | {len(elec_items)} |")
    if norm["rows"]:
        A(f"| 规范化（字面 \\\\n / \\\\t 还原） | {norm['rows']} 条，共 {norm['hits']} 处 |")
    A("")
    A("### 分类统计")
    A("")
    A("| 类别 | 总数 | 已修改 | 未改动 | 需人工确认 | 处理方式 |")
    A("| --- | ---: | ---: | ---: | ---: | --- |")
    for kind in KIND_ORDER:
        st = per.get(kind)
        if not st:
            continue
        acts = "；".join(f"{ACTION_LABELS.get(k, k)} × {v}" for k, v in st["actions"].most_common())
        A(
            f"| {KIND_LABELS[kind]} `{kind}` | {st['total']} | {st['changed']} | {st['unchanged']} "
            f"| {len(st['attention'])} | {acts or '无变更'} |"
        )
    A("")

    # 二、需人工确认
    A(f"## 二、需要人工确认（{len(att)} 条）")
    A("")
    if not att:
        A("无。")
    else:
        for r in att:
            name = r["name"] or "（未命名）"
            A(f"- **{KIND_LABELS.get(r['kind'], r['kind'])} · {name}**（`{r['id']}`）— {label_of(r)}")
            for w in attention_reasons(r):
                A(f"  - {w}")
    A("")

    # 三、纸张类道具
    A(f"## 三、纸张类道具：不做三视图 + 文字模糊（{len(paper_items)} 条）")
    A("")
    if not paper_items:
        tip = "（本次未指定 `--skip-three-view`，道具均按三视图处理）" if not ctx.get("skip_requested") else "无。"
        A(tip)
    else:
        A("只有纸张/平面类道具（只有正反两面、没有立体多面结构）不做三视图；球体、圆柱等其他道具**一律照做三视图**。")
        A("纸张类道具改为在提示词最前面加一条「文字处理」规则：纸面/牌面所有文字、数字、签名、盖章一律模糊虚化，"
          "只保留隐约的字体轮廓与排版痕迹，不出现可辨认的具体内容。")
        A("")
        A("| # | 名称 | ID | 判断理由 | 处理结果 |")
        A("| ---: | --- | --- | --- | --- |")
        done_map = {
            "paper-blur": "已加文字模糊规则，未加三视图",
            "paper-blur-remove-layout": "已移除原三视图段 + 加文字模糊规则",
            "paper-remove-layout": "已移除原三视图段（保留文字模糊规则）",
            "already-applied": "已是纸张处理模式，未改动",
        }
        for n, r in enumerate(paper_items, 1):
            done = done_map.get(r["action"], label_of(r))
            A(f"| {n} | {r['name']} | `{r['id']}` | {r.get('skip_reason', '') or '—'} | {done} |")
    A("")

    # 四、电子类道具
    A(f"## 四、电子/屏幕类道具：黑屏 + 无品牌 logo（{len(elec_items)} 条）")
    A("")
    if not elec_items:
        tip = "（本次未指定 `--electronics`，未加电子屏幕规则）" if not ctx.get("elec_requested") else "无。"
        A(tip)
    else:
        A("手机、电脑、电视、相机、U 盘等电子类道具**仍做三视图**，另加一条「电子屏幕与标识」规则："
          "所有屏幕一律黑屏关闭，不显示任何画面、文字、图标、数字或界面；机身、屏幕、配件及包装上不出现任何商业品牌、logo、商标或可辨认标识。")
        A("同时**逐句分析原提示词**，把原文里“屏幕亮着 / 显示聊天界面 / 播放视频 / 投影新闻稿”等亮屏显示内容描写一并删除（删除条数见下表；具体删改见逐条对比）。")
        A("")
        A("| # | 名称 | ID | 判断理由 | 处理结果 |")
        A("| ---: | --- | --- | --- | --- |")
        done_map = {
            "prepend-layout-electronic": "已加三视图 + 电子屏幕规则",
            "add-electronic-rule": "原有三视图段，已补加电子屏幕规则",
            "clean-electronic-screen": "已有规则，已删除原亮屏/显示描写",
            "already-applied": "已是电子处理模式，未改动",
        }
        for n, r in enumerate(elec_items, 1):
            done = done_map.get(r["action"], label_of(r))
            if r.get("screen_removed"):
                done += f"；删亮屏描写 {r['screen_removed']} 处"
            A(f"| {n} | {r['name']} | `{r['id']}` | {r.get('elec_reason', '') or '—'} | {done} |")
    A("")

    # 五、逐条对比
    A("## 五、逐条改动对比")
    A("")
    A("> 对比块里 `-` 开头是**修改前**，`+` 开头是**修改后**；不带符号的行是未变化的上下文，`⋯ 中间 N 行未变` 表示省略的相同内容。"
      "原提示词里若含字面 `\\n`，对比时按真实换行展开对齐。")
    A("")
    for kind in KIND_ORDER:
        st = per.get(kind)
        if not st:
            continue
        items = [r for r in records if r["kind"] == kind and r["changed"]]
        A(f"### {KIND_LABELS[kind]}（共 {st['total']} 条，修改 {len(items)} 条）")
        A("")
        if not items:
            A("无需改动。")
            A("")
            continue
        for n, r in enumerate(items, 1):
            name = r["name"] or "（未命名）"
            A(f"#### {n:02d} · {name} `{r['id']}`")
            A("")
            A(f"- 处理方式：**{label_of(r)}** — {ACTION_DESC.get(r['action'], '')}")
            A(f"- 改动量：{diff_stat_text(r['diff'])}")
            for w in info_reasons(r):
                A(f"- 提示：{w}")
            for w in attention_reasons(r):
                A(f"- ⚠️ 需确认：{w}")
            A("")
            A(diff_md(r["diff"]))
            A("")

    # 六、未改动
    fixed = [r for r in records if not r["changed"] and not r.get("paper")]
    A(f"## 六、未改动条目（{len(fixed)} 条）")
    A("")
    if not fixed:
        A("无。")
    else:
        A("| # | 类别 | 名称 | ID | 原因 |")
        A("| ---: | --- | --- | --- | --- |")
        for n, r in enumerate(fixed, 1):
            reason = label_of(r)
            if r["warns"]:
                reason += "：" + "；".join(r["warns"])
            A(f"| {n} | {KIND_LABELS.get(r['kind'], r['kind'])} | {r['name']} | `{r['id']}` | {reason} |")
    A("")
    A("---")
    A("")
    A("> 说明：`-` 行是修改前、`+` 行是修改后；未列出的行与原文一致。JSON 本身只改动了 `rows[].prompt`，其余字段与行顺序均未变化。")
    A("")
    return "\n".join(s)


# ---------------------------------------------------------------------------
# HTML 报告
# ---------------------------------------------------------------------------

REPORT_CSS = """
:root{--bg:#f4f5fa;--card:#fff;--ink:#1c1f2b;--muted:#6b7280;--line:#e5e7ef;--accent:#4f46e5;
--accent-soft:#eef0ff;--del-bg:#fdecec;--del-mark:#c0392b;--del-hl:#f8c4c4;--ins-bg:#eafaf0;--ins-mark:#187a46;--ins-hl:#b7ebc9;
--warn-bg:#fff8e6;--warn-line:#f1d590;--warn-ink:#8a5a00;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;}
a{color:var(--accent);text-decoration:none}
.wrap{max-width:1100px;margin:0 auto;padding:28px 20px 60px}
header.top{background:linear-gradient(135deg,#312e81,#4f46e5);color:#fff;border-radius:16px;padding:24px 28px;margin-bottom:18px}
header.top h1{margin:0 0 10px;font-size:24px;letter-spacing:.3px}
.meta{display:flex;flex-wrap:wrap;gap:8px 20px;font-size:13px;opacity:.92}
.meta code{background:rgba(255,255,255,.16);padding:1px 6px;border-radius:5px;color:#fff}
nav.tabs{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:6px;background:rgba(244,245,250,.92);backdrop-filter:blur(6px);padding:10px 0;margin-bottom:6px}
nav.tabs a{background:var(--card);border:1px solid var(--line);border-radius:999px;padding:4px 12px;color:var(--ink);font-size:13px}
nav.tabs a:hover{border-color:var(--accent);color:var(--accent)}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:10px 0 16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.card .num{font-size:26px;font-weight:700;line-height:1.2}
.card .lbl{color:var(--muted);font-size:12px}
.card.warn{border-color:var(--warn-line);background:var(--warn-bg)}
.card.warn .num{color:var(--warn-ink)}
section{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin-bottom:18px}
h2{font-size:18px;margin:0 0 12px;display:flex;align-items:center;gap:8px}
h2 .count{font-size:12px;font-weight:600;color:var(--accent);background:var(--accent-soft);border-radius:999px;padding:2px 9px}
h3{font-size:15px;margin:22px 0 8px;color:#374151}
table{width:100%;border-collapse:collapse;font-size:13px;margin:6px 0 4px}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600;background:#fafbfe}
td.n{text-align:right;font-variant-numeric:tabular-nums}
code{font-family:"SFMono-Regular",Consolas,"Liberation Mono",Menlo,monospace;font-size:12px;background:#f1f2f7;padding:1px 5px;border-radius:4px}
.att-list{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.att-list li{border:1px solid var(--warn-line);background:var(--warn-bg);border-radius:10px;padding:9px 12px}
.att-list .who{font-weight:600}
.att-list .why{color:var(--warn-ink);font-size:13px;margin-top:2px}
.empty{color:var(--muted)}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.toolbar button{font:inherit;font-size:12px;border:1px solid var(--line);background:#fff;border-radius:8px;padding:4px 10px;cursor:pointer;color:var(--ink)}
.toolbar button:hover{border-color:var(--accent);color:var(--accent)}
.toolbar .hint{color:var(--muted);font-size:12px}
details.item{border:1px solid var(--line);border-radius:12px;margin:10px 0;background:#fff;overflow:hidden}
details.item[open]{box-shadow:0 1px 2px rgba(16,24,40,.04)}
details.item>summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 16px;background:#fbfbfe}
details.item>summary::-webkit-details-marker{display:none}
details.item>summary .chev{width:0;height:0;border-left:6px solid #9aa1b2;border-top:4px solid transparent;border-bottom:4px solid transparent;transition:transform .15s;flex:none}
details.item[open]>summary .chev{transform:rotate(90deg)}
details.item>summary .no{font-weight:700;color:var(--accent);font-variant-numeric:tabular-nums;font-size:13px}
details.item>summary .nm{font-weight:600;font-size:15px}
details.item>summary .stat{margin-left:auto;color:var(--muted);font-size:12px;white-space:nowrap}
.badge{font-size:12px;padding:1px 9px;border-radius:999px;background:var(--accent-soft);color:var(--accent);white-space:nowrap}
.badge.att{background:var(--warn-bg);color:var(--warn-ink);border:1px solid var(--warn-line)}
.item-body{padding:0 16px 14px;border-top:1px dashed var(--line)}
.item-body p{margin:10px 0 4px;font-size:13px;color:#374151}
.item-body p .k{color:var(--muted)}
.item-body .note-att{color:var(--warn-ink)}
.diff{border:1px solid var(--line);border-radius:10px;background:#fcfcfe;padding:8px 0;overflow-x:auto;font-family:"SFMono-Regular",Consolas,"Liberation Mono",Menlo,monospace;font-size:12.5px;line-height:1.75}
.ln{display:flex;padding:0 12px;white-space:pre-wrap;word-break:break-word}
.ln .mk{flex:none;width:2ch;text-align:center;user-select:none;color:#9aa1b2;font-weight:700}
.ln .tx{flex:1;min-width:0}
.ln.eq{color:#4b5563}
.ln.del{background:var(--del-bg)}
.ln.del .mk{color:var(--del-mark)}
.ln.ins{background:var(--ins-bg)}
.ln.ins .mk{color:var(--ins-mark)}
del{text-decoration:none;background:var(--del-hl);border-radius:3px;padding:0 1px}
ins{text-decoration:none;background:var(--ins-hl);border-radius:3px;padding:0 1px}
.ln.gap{position:relative;justify-content:center;color:#9aa1b2;font-size:12px;padding:2px 0;user-select:none}
.ln.gap span{background:#fff;padding:0 10px;position:relative}
.ln.gap:before{content:"";position:absolute;left:16px;right:16px;top:50%;border-top:1px dashed var(--line)}
footer{color:var(--muted);font-size:12px;margin-top:20px;line-height:1.8}
@media (max-width:720px){.cards{grid-template-columns:repeat(2,1fr)}header.top{padding:18px}section{padding:16px}}
@media print{body{background:#fff}nav.tabs,.toolbar{display:none}details.item{break-inside:avoid}details.item>summary{list-style:none}}
"""

REPORT_JS = """
(function(){
  var btns=document.querySelectorAll('[data-act]');
  btns.forEach(function(b){
    b.addEventListener('click',function(){
      var act=b.getAttribute('data-act');
      document.querySelectorAll('details.item').forEach(function(d){
        if(act==='open') d.open=true;
        else if(act==='close') d.open=false;
        else if(act==='attn') d.open = d.getAttribute('data-attn')==='1';
      });
    });
  });
})();
"""


def _html_item(rec: dict, idx: int) -> str:
    name = rec["name"] or "（未命名）"
    att = attention_reasons(rec)
    desc = ACTION_DESC.get(rec["action"], "")
    notes = []
    for w in info_reasons(rec):
        notes.append(f'<p><span class="k">提示：</span>{esc(w)}</p>')
    for w in att:
        notes.append(f'<p class="note-att">⚠️ 需人工确认：{esc(w)}</p>')
    badge_att = '<span class="badge att">需确认</span>' if att else ""
    return f"""
<details class="item" open data-attn="{1 if att else 0}">
  <summary>
    <span class="chev"></span>
    <span class="no">{idx:02d}</span>
    <span class="nm">{esc(name)}</span>
    <code>{esc(rec['id'])}</code>
    <span class="badge">{esc(label_of(rec))}</span>
    {badge_att}
    <span class="stat">{esc(diff_stat_text(rec['diff']))}</span>
  </summary>
  <div class="item-body">
    <p><span class="k">处理方式：</span>{esc(desc)}</p>
    {''.join(notes)}
    {diff_html(rec['diff'])}
  </div>
</details>"""


def build_html_report(ctx: dict) -> str:
    records = ctx["records"]
    per = ctx["per"]
    title = ctx["title"]
    total = ctx["total"]
    changed = sum(1 for r in records if r["changed"])
    unchanged = len(records) - changed
    att = [r for r in records if attention_reasons(r)]
    paper_items = [r for r in records if r.get("paper")]
    elec_items = [r for r in records if r.get("elec")]
    norm = ctx["norm"]

    parts = []
    A = parts.append
    A('<!DOCTYPE html>')
    A('<html lang="zh-CN"><head><meta charset="utf-8">')
    A('<meta name="viewport" content="width=device-width, initial-scale=1">')
    A(f'<title>资产提示词修改报告{" · " + esc(title) if title else ""}</title>')
    A(f'<style>{REPORT_CSS}</style></head><body><div class="wrap">')

    A('<header class="top">')
    A(f'<h1>资产提示词修改报告{" · " + esc(title) if title else ""}</h1>')
    A('<div class="meta">')
    A(f'<span>输入 <code>{esc(ctx["in_name"])}</code></span>')
    A(f'<span>输出 <code>{esc(ctx["out_name"])}</code></span>')
    A(f'<span>生成时间 {esc(ctx["generated_at"])}</span>')
    A(f'<span>规则 manju-asset-prompt-rewriter</span>')
    A('</div></header>')

    A('<nav class="tabs">')
    A('<a href="#overview">总览</a>')
    A(f'<a href="#attention">需人工确认 {len(att)}</a>')
    A(f'<a href="#paper">纸张类 {len(paper_items)}</a>')
    A(f'<a href="#elec">电子类 {len(elec_items)}</a>')
    for kind in KIND_ORDER:
        if per.get(kind):
            n = sum(1 for r in records if r["kind"] == kind and r["changed"])
            A(f'<a href="#sec-{kind}">{KIND_LABELS[kind]}（改 {n}）</a>')
    A(f'<a href="#unchanged">未改动 {unchanged}</a>')
    A('</nav>')

    # 总览
    A('<section id="overview">')
    A('<h2>总览</h2>')
    A('<div class="cards">')
    A(f'<div class="card"><div class="num">{total}</div><div class="lbl">提示词总数</div></div>')
    A(f'<div class="card"><div class="num">{changed}</div><div class="lbl">已修改</div></div>')
    A(f'<div class="card"><div class="num">{unchanged}</div><div class="lbl">未改动</div></div>')
    A(f'<div class="card{" warn" if att else ""}"><div class="num">{len(att)}</div><div class="lbl">需人工确认</div></div>')
    A('</div>')
    if paper_items:
        A(f'<p style="color:var(--muted);font-size:13px;margin:0 0 10px">纸张类道具（不做三视图 + 文字模糊）：'
          f'<b>{len(paper_items)}</b> 条，见 <a href="#paper">该清单</a>。</p>')
    if elec_items:
        A(f'<p style="color:var(--muted);font-size:13px;margin:0 0 10px">电子类道具（黑屏 + 无品牌 logo）：'
          f'<b>{len(elec_items)}</b> 条，见 <a href="#elec">该清单</a>。</p>')
    if norm["rows"]:
        A(f'<p style="color:var(--muted);font-size:13px;margin:0 0 10px">规范化：{norm["rows"]} 条提示词里的字面 '
          f'<code>\\n</code> / <code>\\t</code>（共 {norm["hits"]} 处）已还原为真实换行 / 空格。</p>')
    A('<table><thead><tr><th>类别</th><th class="n">总数</th><th class="n">已修改</th><th class="n">未改动</th>'
      '<th class="n">需确认</th><th>处理方式</th></tr></thead><tbody>')
    for kind in KIND_ORDER:
        st = per.get(kind)
        if not st:
            continue
        acts = "；".join(f"{esc(ACTION_LABELS.get(k, k))} × {v}" for k, v in st["actions"].most_common())
        A(f'<tr><td>{KIND_LABELS[kind]} <code>{kind}</code></td><td class="n">{st["total"]}</td>'
          f'<td class="n">{st["changed"]}</td><td class="n">{st["unchanged"]}</td>'
          f'<td class="n">{len(st["attention"])}</td><td>{acts or "无变更"}</td></tr>')
    A('</tbody></table></section>')

    # 需确认
    A(f'<section id="attention"><h2>需要人工确认 <span class="count">{len(att)} 条</span></h2>')
    if not att:
        A('<p class="empty">无。</p>')
    else:
        A('<ul class="att-list">')
        for r in att:
            name = r["name"] or "（未命名）"
            why = "<br>".join(esc(w) for w in attention_reasons(r))
            A(f'<li><div class="who">{KIND_LABELS.get(r["kind"], r["kind"])} · {esc(name)} '
              f'<code>{esc(r["id"])}</code> · {esc(label_of(r))}</div><div class="why">{why}</div></li>')
        A('</ul>')
    A('</section>')

    # 纸张类道具
    A(f'<section id="paper"><h2>纸张类道具：不做三视图 + 文字模糊 <span class="count">{len(paper_items)} 条</span></h2>')
    if not paper_items:
        tip = '（本次未指定 <code>--skip-three-view</code>，道具均按三视图处理）' if not ctx.get("skip_requested") else '无。'
        A(f'<p class="empty">{tip}</p>')
    else:
        A('<p style="color:var(--muted);font-size:13px;margin:0 0 8px">只有纸张/平面类道具（只有正反两面、没有立体多面结构）不做三视图；球体、圆柱等其他道具<b>一律照做三视图</b>。'
          '纸张类道具在最前面加一条「文字处理」规则：纸面/牌面所有文字、数字、签名、盖章一律模糊虚化，只保留隐约的字体轮廓与排版痕迹，不出现可辨认的具体内容。</p>')
        A('<table><thead><tr><th class="n">#</th><th>名称</th><th>ID</th><th>判断理由</th><th>处理结果</th></tr></thead><tbody>')
        done_map = {
            "paper-blur": "已加文字模糊规则，未加三视图",
            "paper-blur-remove-layout": "已移除原三视图段 + 加文字模糊规则",
            "paper-remove-layout": "已移除原三视图段（保留文字模糊规则）",
            "already-applied": "已是纸张处理模式，未改动",
        }
        for n, r in enumerate(paper_items, 1):
            done = done_map.get(r["action"], label_of(r))
            A(f'<tr><td class="n">{n}</td><td>{esc(r["name"])}</td><td><code>{esc(r["id"])}</code></td>'
              f'<td>{esc(r.get("skip_reason", "") or "—")}</td><td>{esc(done)}</td></tr>')
        A('</tbody></table>')
    A('</section>')

    # 电子类道具
    A(f'<section id="elec"><h2>电子/屏幕类道具：黑屏 + 无品牌 logo <span class="count">{len(elec_items)} 条</span></h2>')
    if not elec_items:
        tip = '（本次未指定 <code>--electronics</code>，未加电子屏幕规则）' if not ctx.get("elec_requested") else '无。'
        A(f'<p class="empty">{tip}</p>')
    else:
        A('<p style="color:var(--muted);font-size:13px;margin:0 0 8px">手机、电脑、电视、相机、U 盘等电子类道具<b>仍做三视图</b>，另加一条「电子屏幕与标识」规则：'
          '所有屏幕一律黑屏关闭，不显示任何画面、文字、图标、数字或界面；机身、屏幕、配件及包装上不出现任何商业品牌、logo、商标或可辨认标识。'
          '同时<b>逐句分析原提示词</b>，把原文里“屏幕亮着 / 显示聊天界面 / 播放视频 / 投影新闻稿”等亮屏显示内容描写一并删除。</p>')
        A('<table><thead><tr><th class="n">#</th><th>名称</th><th>ID</th><th>判断理由</th><th>处理结果</th></tr></thead><tbody>')
        done_map = {
            "prepend-layout-electronic": "已加三视图 + 电子屏幕规则",
            "add-electronic-rule": "原有三视图段，已补加电子屏幕规则",
            "clean-electronic-screen": "已有规则，已删除原亮屏/显示描写",
            "already-applied": "已是电子处理模式，未改动",
        }
        for n, r in enumerate(elec_items, 1):
            done = done_map.get(r["action"], label_of(r))
            if r.get("screen_removed"):
                done += f"；删亮屏描写 {r['screen_removed']} 处"
            A(f'<tr><td class="n">{n}</td><td>{esc(r["name"])}</td><td><code>{esc(r["id"])}</code></td>'
              f'<td>{esc(r.get("elec_reason", "") or "—")}</td><td>{esc(done)}</td></tr>')
        A('</tbody></table>')
    A('</section>')

    # 逐条对比
    A('<section id="changes"><h2>逐条改动对比</h2>')
    A('<div class="toolbar">')
    A('<button type="button" data-act="open">展开全部</button>')
    A('<button type="button" data-act="close">折叠全部</button>')
    A('<button type="button" data-act="attn">只看需确认</button>')
    A('<span class="hint">红色删除线 = 改前，绿色 = 改后；行内深色块为具体变化字符</span>')
    A('</div>')
    for kind in KIND_ORDER:
        st = per.get(kind)
        if not st:
            continue
        items = [r for r in records if r["kind"] == kind and r["changed"]]
        A(f'<h3 id="sec-{kind}">{KIND_LABELS[kind]}（共 {st["total"]} 条，修改 {len(items)} 条）</h3>')
        if not items:
            A('<p class="empty">无需改动。</p>')
            continue
        for n, r in enumerate(items, 1):
            A(_html_item(r, n))
    A('</section>')

    # 未改动
    fixed = [r for r in records if not r["changed"] and not r.get("paper")]
    A(f'<section id="unchanged"><h2>未改动条目 <span class="count">{len(fixed)} 条</span></h2>')
    if not fixed:
        A('<p class="empty">无。</p>')
    else:
        A('<table><thead><tr><th class="n">#</th><th>类别</th><th>名称</th><th>ID</th><th>原因</th></tr></thead><tbody>')
        for n, r in enumerate(fixed, 1):
            reason = label_of(r)
            if r["warns"]:
                reason += "：" + "；".join(r["warns"])
            A(f'<tr><td class="n">{n}</td><td>{KIND_LABELS.get(r["kind"], r["kind"])}</td>'
              f'<td>{esc(r["name"])}</td><td><code>{esc(r["id"])}</code></td><td>{esc(reason)}</td></tr>')
        A('</tbody></table>')
    A('</section>')

    A('<footer>说明：对比中的 <code>-</code> 行是修改前、<code>+</code> 行是修改后，未列出的行与原文一致；'
      '原提示词里若含字面 <code>\\n</code>，对比时按真实换行展开对齐。'
      'JSON 本身只改动了 <code>rows[].prompt</code>，其余字段与行顺序均未变化。</footer>')
    A(f'</div><script>{REPORT_JS}</script></body></html>')
    return "\n".join(parts)


def print_prop_list(rows):
    """--list-props：列出全部道具 + 疑似免三视图候选，供 AI 逐条判断。"""
    props = [r for r in rows if isinstance(r, dict) and r.get("kind") == "props"]
    print(f"道具共 {len(props)} 条。标签只是关键词提示，最终由 AI 结合名称与提示词描述判断：")
    print("- 纸张/平面类（只有正反两面）：用 --skip-three-view 传入 → 不做三视图、改加文字模糊规则")
    print("- 电子/屏幕类（手机、电脑、电视、相机等）：用 --electronics 传入 → 仍做三视图，另加「屏幕黑屏 + 不出现任何商业 logo」规则，并逐句删除原文里的亮屏/显示内容描写")
    print("- 其余道具一律照做三视图")
    print("ID\t名称\t疑似类型\t当前状态")
    cand_paper = cand_elec = cand_screen = 0
    for r in props:
        name = str(r.get("name") or "")
        body = str(r.get("prompt") or "")
        tags = guess_prop_type(name, body)
        if "疑似纸张/平面" in tags:
            cand_paper += 1
        if "疑似电子/屏幕" in tags:
            cand_elec += 1
        states = []
        if PAPER_BLUR_RULE in body:
            states.append("纸张模式（文字模糊，无三视图）")
        else:
            if PROP_RULE in body or "三视图排版，专业概念设计展示版式" in body:
                states.append("已有三视图排版")
            if ELECTRONIC_RULE in body:
                states.append("已有电子屏幕规则")
        if PAPER_BLUR_RULE not in body:
            core = body.replace(ELECTRONIC_RULE, "").replace(PROP_RULE, "")
            _, screen_items, _ = strip_screen_content(core)
            if screen_items:
                cand_screen += 1
                states.append(f"含亮屏/显示描写 {len(screen_items)} 处（待删）")
        print(f"{r.get('id', '')}\t{name}\t{'/'.join(tags) or '—'}\t{'/'.join(states) or '—'}")
    print(f"疑似纸张候选 {cand_paper} 条、疑似电子候选 {cand_elec} 条、原文含亮屏/显示描写 {cand_screen} 条；其余 {len(props) - cand_paper - cand_elec} 条为普通立体道具，仍做三视图。")
    print("纸张类：--skip-three-view \"id1=原因,id2=原因\"；电子类：--electronics \"id1=原因,id2=原因\"（也可用道具名称；原因不要带逗号）。")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="按漫剧工坊资产提示词规则改写导出 JSON 的提示词，并生成修改报告")
    ap.add_argument("input", help="插件导出的提示词 JSON 路径")
    ap.add_argument("-o", "--output", help="输出 JSON 路径（默认同目录：剧名-资产提示词-共N个-已修改.json）")
    ap.add_argument("--report", help="Markdown 报告路径（默认同目录：剧名-资产提示词-共N个-修改报告.md）")
    ap.add_argument("--html-report", help="HTML 报告路径（默认同目录：剧名-资产提示词-共N个-修改报告.html）")
    ap.add_argument("--no-html", action="store_true", help="不生成 HTML 报告（只生成 Markdown）")
    ap.add_argument("--no-report", action="store_true", help="不生成任何报告文件（只在终端打印摘要）")
    ap.add_argument("--keep-prop-conflicts", action="store_true", help="保留道具原句里的冲突禁止项（默认会清理）")
    ap.add_argument("--list-props", action="store_true", help="只列出道具清单与疑似免三视图候选（供 AI 判断），不改写、不写文件")
    ap.add_argument("--skip-three-view", action="append", default=[], metavar="ID[=原因]",
                    help="纸张/平面类道具（不做三视图、改加文字模糊规则）：ID 或名称，多个用逗号分隔，可写 原因；可重复传")
    ap.add_argument("--electronics", action="append", default=[], metavar="ID[=原因]",
                    help="电子/屏幕类道具（手机、电脑、电视、相机等）：仍做三视图，另加黑屏 + 不出现任何商业 logo 规则；ID 或名称，多个用逗号分隔，可写 原因；可重复传")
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

    rows = data["rows"]

    if args.list_props:
        return print_prop_list(rows)

    def resolve_prop_map(entries, flag):
        if not entries:
            return {}
        matched = set()
        result = {}
        for r in rows:
            if not isinstance(r, dict) or r.get("kind") != "props":
                continue
            for key in (str(r.get("id") or ""), str(r.get("name") or "")):
                if key and key in entries:
                    result[str(r.get("id") or "")] = entries[key]
                    matched.add(key)
        missing = [k for k in entries if k not in matched]
        if missing:
            print(f"以下 {flag} 条目没有匹配到任何道具：" + "、".join(missing), file=sys.stderr)
            raise SystemExit(2)
        return result

    skip_map = resolve_prop_map(parse_skip_specs(args.skip_three_view), "--skip-three-view")
    elec_map = resolve_prop_map(
        parse_skip_specs(args.electronics, "电子/屏幕类道具"), "--electronics"
    )
    both = [rid for rid in elec_map if rid in skip_map]
    if both:
        names = "、".join(f"{r.get('name', '')}（{r.get('id', '')}）" for r in rows if isinstance(r, dict) and r.get("id") in both)
        print("同一道具不能同时指定 --skip-three-view 和 --electronics（纸张类不做三视图，电子类要做三视图）：" + names, file=sys.stderr)
        return 2

    global PROP_CONFLICTS
    if args.keep_prop_conflicts:
        PROP_CONFLICTS = PROP_CONFLICTS_OFF

    snapshot = [dict(r) for r in rows]

    kind_count = Counter()
    norm_rows = 0
    norm_hits = 0
    records = []

    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        kind_count[kind] += 1
        prompt = row.get("prompt")
        if not isinstance(prompt, str):
            continue
        original = prompt
        fixed = normalize_text(prompt)
        row_normed = fixed != prompt
        if row_normed:
            norm_rows += 1
            norm_hits += len(re.findall(r"\\[nrt]", prompt))
            prompt = fixed
        if kind == "characters":
            new, action, warns = modify_character(prompt)
        elif kind == "scenes":
            new, action, warns = modify_scene(prompt)
        elif kind == "props":
            rid = str(row.get("id") or "")
            skip_reason = skip_map.get(rid)
            elec_reason = elec_map.get(rid)
            new, action, warns = modify_prop(prompt, skip_reason or "", elec_reason or "")
        else:
            continue
        rows[i]["prompt"] = new
        rec = {
            "kind": kind,
            "id": row.get("id", ""),
            "name": row.get("name", ""),
            "field": row.get("field", ""),
            "action": action,
            "warns": list(warns),
            "before": original,
            "after": new,
            "changed": original != new,
        }
        if kind == "props" and (rid in skip_map or PAPER_BLUR_RULE in new):
            rec["paper"] = True
            rec["skip_reason"] = skip_map.get(rid, "")
        if kind == "props" and (rid in elec_map or ELECTRONIC_RULE in new):
            rec["elec"] = True
            rec["elec_reason"] = elec_map.get(rid, "")
            m_sr = re.search(r"已删除原亮屏/显示描写 (\d+) 处", " ".join(str(w) for w in rec["warns"]))
            if m_sr:
                rec["screen_removed"] = int(m_sr.group(1))
        if rec["changed"]:
            if row_normed:
                rec["warns"].insert(0, "已把字面 \\n / \\t 还原成真实换行/空格")
            # 含字面 \n 的旧提示词：对比时先按真实换行展开，便于和新文本逐段对齐
            diff_from = normalize_text(original) if row_normed else original
            rec["diff"] = build_diff(diff_from, new)
        records.append(rec)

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
    per = summarize(records, kind_count)
    total = sum(kind_count.values())
    ctx = {
        "title": data.get("title") or "",
        "in_name": in_path.name,
        "out_name": out_path.name,
        "in_path": in_path,
        "out_path": out_path,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "records": records,
        "per": per,
        "total": total,
        "norm": {"rows": norm_rows, "hits": norm_hits},
        "skip_requested": bool(skip_map),
        "elec_requested": bool(elec_map),
    }

    md_path = html_path = None
    if not args.no_report:
        md_def, html_def = default_report_paths(out_path)
        md_path = Path(args.report) if args.report else md_def
        md_path.write_text(build_markdown_report(ctx), encoding="utf-8")
        if not args.no_html:
            html_path = Path(args.html_report) if args.html_report else html_def
            html_path.write_text(build_html_report(ctx), encoding="utf-8")

    # 终端摘要
    changed = sum(1 for r in records if r["changed"])
    att = [r for r in records if attention_reasons(r)]
    print(f"输入：{in_path}")
    print(f"输出：{out_path}")
    print("总数：{} 条（{}）".format(total, " / ".join(f"{k} {v}" for k, v in kind_count.items())))
    paper_items = [r for r in records if r.get("paper")]
    elec_items = [r for r in records if r.get("elec")]
    screen_removed_total = sum(int(r.get("screen_removed", 0)) for r in records)
    print(f"已修改 {changed} 条，未改动 {len(records) - changed} 条（其中纸张类免三视图 {len(paper_items)} 条、电子类黑屏 {len(elec_items)} 条，删除亮屏/显示描写 {screen_removed_total} 处），需人工确认 {len(att)} 条")
    if paper_items:
        shown = "、".join(
            f"{r['name']}（{r['id']}{'，' + r['skip_reason'] if r.get('skip_reason') else ''}）"
            for r in paper_items[:10]
        )
        more = f" … 等共 {len(paper_items)} 条，见报告清单" if len(paper_items) > 10 else ""
        print("纸张类道具（不做三视图 + 文字模糊）：" + shown + more)
    if elec_items:
        shown = "、".join(
            f"{r['name']}（{r['id']}{'，' + r['elec_reason'] if r.get('elec_reason') else ''}）"
            for r in elec_items[:10]
        )
        more = f" … 等共 {len(elec_items)} 条，见报告清单" if len(elec_items) > 10 else ""
        print("电子类道具（黑屏 + 无品牌 logo + 删除亮屏描写）：" + shown + more)
    if norm_rows:
        print(f"规范化：{norm_rows} 条提示词里的字面转义符（\\n / \\t 共 {norm_hits} 处）已还原为真实换行/空格")

    for kind in KIND_ORDER:
        st = per.get(kind)
        if not st:
            continue
        parts = [f"{ACTION_LABELS.get(k, k)} {v}" for k, v in st["actions"].items()]
        print(f"{KIND_LABELS[kind]}（{kind}）：{st['total']} 条 → " + ("，".join(parts) if parts else "无变更"))
        att_k = st["attention"]
        if att_k:
            print(f"  · 需人工确认 {len(att_k)} 条：")
            for r in att_k[:10]:
                print(f"    - {r['name']}（{r['id']}）：{'；'.join(attention_reasons(r))}")
            if len(att_k) > 10:
                print(f"    - ……其余 {len(att_k) - 10} 条见报告")
    print("自检：除 rows[].prompt 外，其它字段与原文完全一致 ✓")
    if md_path:
        print(f"报告（Markdown）：{md_path}")
    if html_path:
        print(f"报告（HTML）：{html_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
