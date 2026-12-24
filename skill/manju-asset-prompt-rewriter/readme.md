# manju-asset-prompt-rewriter

把「漫剧提示词批量工具」导出的资产提示词 JSON，按《漫剧工坊处理资产提示词》规则批量改好，生成一份可直接导回的新 JSON，并附一份逐条前后对比的修改报告。

## 怎么触发

- 自然语言：「把这个 JSON 里的提示词按规则改一下，生成新的 JSON」（附上导出的 JSON）
- 显式调用：`manju-asset-prompt-rewriter`
- 其他常用说法：「批量润色资产提示词」「按漫剧工坊规则改提示词」「去掉旧的证件照构图」

## 必备输入

| 需要 | 说明 |
| --- | --- |
| 导出 JSON 文件 | 扩展「漫剧提示词批量工具」导出的 `<剧名>-资产提示词-共N个.json`，必须含 `rows[]` 且每行有 `kind / prompt` |

可选：输出路径（不给就放在输入同目录）、是否保留道具冲突禁止项（默认清理）。

## 产出

- **一个新的 JSON**：`<剧名>-资产提示词-共N个-已修改.json`，与输入同目录。
- **一份修改报告（HTML）**：`<剧名>-资产提示词-共N个-修改报告.html`，浏览器打开即可看逐条红绿对比（字符级高亮），支持展开/折叠、只看需确认。
- **一份修改报告（Markdown）**：`<剧名>-资产提示词-共N个-修改报告.md`，同样内容的纯文本版（`diff` 代码块），方便贴进对话或仓库。
- 只改 `rows[].prompt`；`title / projectId / exportedAt`（旧导出里的 `updatedAt / signature` 若存在同样保留）、行顺序、`id / name / field / kind` 全部原样。
- 终端打印摘要：总数、已修改 / 未改动 / 需人工确认、每类动作条数、报告路径。
- 可重复运行：已改过的提示词会识别为新版直接跳过，不会叠加。

## 安装到其他环境

把整个 `manju-asset-prompt-rewriter/` 文件夹复制到 Agent 的 skills 目录即可，结构不用动：

```text
~/.workbuddy/skills/manju-asset-prompt-rewriter/      # 用户级
或 <项目>/.workbuddy/skills/manju-asset-prompt-rewriter/   # 项目级
```

`SKILL.md` 必须直接放在技能根目录（不要多套一层）。

## 运行依赖

- Python 3.8+（只用标准库 `json / re / argparse / difflib / html / datetime / pathlib / collections`，无需安装任何包）
- 输入文件为 UTF-8 JSON（兼容带 BOM）

## 用法

```bash
python scripts/rewrite_prompts.py "D:/path/我闺女会看病-资产提示词-共131个.json"
# → 同目录生成：
#   我闺女会看病-资产提示词-共131个-已修改.json
#   我闺女会看病-资产提示词-共131个-修改报告.html
#   我闺女会看病-资产提示词-共131个-修改报告.md

# 指定输出
python scripts/rewrite_prompts.py "in.json" -o "out.json"

# 自定义报告 / 只出 Markdown / 不出报告文件
python scripts/rewrite_prompts.py "in.json" --report "报告.md" --html-report "报告.html"
python scripts/rewrite_prompts.py "in.json" --no-html
python scripts/rewrite_prompts.py "in.json" --no-report

# 不清理道具冲突禁止项
python scripts/rewrite_prompts.py "in.json" --keep-prop-conflicts
```

改完后先看 HTML 报告确认「需要人工确认」的条目，再把新 JSON 导回插件（导入只回写提示词字段，不会自动出图）。

## 修改报告怎么看

| 区域 | 内容 |
| --- | --- |
| 总览 | 总数 / 已修改 / 未改动 / 需人工确认；分类统计表（每类各用了哪些处理方式、各多少条） |
| 需要人工确认 | 单列在前，标明条目、原因（仍含配饰/道具描写、占位提示词、未找到旧构图等） |
| 逐条改动对比 | 按人物/场景/道具分组；每条有名称、ID、处理方式、改动量，以及对比块：`-` 是改前、`+` 是改后；HTML 版对原地改写的行做字符级高亮（深红删除线 = 删掉的字符，深绿 = 新增的字符） |
| 未改动条目 | 名称、ID、原因（已是新版 / 占位跳过） |

相同内容只保留差异前后各 2 行作上下文，其余折叠为 `⋯ 中间 N 行未变`。含字面 `\n` 的旧提示词在对比时会先按真实换行展开对齐。

## 改写内容一览

| 资产 | 做什么 |
| --- | --- |
| 人物 | 有【禁止项】→ 四行提示词插到其上方；无【禁止项】→ 替换【构图】整段；构图句嵌在段落里也能识别并搬出成 `【构图】` 块；顺手清理旧姿态（3/4 侧身、双手交叠等） |
| 人物（占位） | 提示词过短/不像设定的（如 `test`）原样保留，报告里单列 |
| 道具 | 整段开头加三视图排版段；删掉原句里与三视图冲突的 `禁止拼贴与多角度拼图`、`禁止角色三视图版式` |
| 场景 | 开头旧站位短句替换成规则长机位段；没有就加上 |
| 全部（通用） | 先把字面量 `\n` / `\t`（粘文本留下的占位符）还原成真实换行/空格，清行尾空格；已是新版但残留旧构图句/旧姿态的人物也会被顺手清理 |

> 不自动删角色里的「配饰：…」「道具：…」描写，只在报告里提醒人工确认（规则文档示例本身也没删）。

## 文件结构

```text
manju-asset-prompt-rewriter/
├─ SKILL.md                技能说明（Agent 读取）
├─ readme.md               本文件
├─ references/
│  └─ rules.md             规则原文与判定依据
└─ scripts/
   └─ rewrite_prompts.py   改写脚本（唯一执行入口）
```
