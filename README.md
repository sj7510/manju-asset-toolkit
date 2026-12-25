# manju-asset-toolkit

漫剧工坊资产提示词**导出 → 批量改写 → 写回**绑定工具包，包含两个配套组件：

| 组件 | 位置 | 作用 |
| --- | --- | --- |
| Chrome 扩展「漫剧提示词批量工具」 | [`extension/`](extension/) | 在漫剧工坊项目页一键导出全部资产生图提示词为 JSON；改完后再一键写回（只写提示词字段，不出图、不计费） |
| Skill `manju-asset-prompt-rewriter` | [`skill/manju-asset-prompt-rewriter/`](skill/manju-asset-prompt-rewriter/) | 按《漫剧工坊处理资产提示词》规则批量改写导出的 JSON：人物换【构图】并删除一切配饰/道具描写、道具仅纸张类不做三视图（改加文字模糊规则）、电子/屏幕类加黑屏与去品牌 logo 规则、其余照做三视图、场景加机位段，输出可直接导回的新 JSON，并生成逐条前后对比的修改报告（HTML + Markdown） |

两个组件是配套使用的：**扩展负责进出，Skill 负责改写**。规则原文（要求文档）单独存放在私有仓库 `short-drama-prompts`，本仓库只放工具与技能。

---

## 一条龙使用流程

```text
① 扩展导出            ② Skill 改写                        ③ 扩展写回
项目页点「导出全部提示词」 → 按规则批量改 rows[].prompt      → 导入修改并写回
  <剧名>-资产提示词-共N个.json     <剧名>-...-共N个-已修改.json       只提交有差异的提示词
                               <剧名>-...-共N个-修改报告.html/.md
```

### ① 导出

1. Chrome 加载 `extension/` 目录（`chrome://extensions` → 开发者模式 → 加载已解压的扩展程序）。
2. 打开漫剧工坊项目页（`photo.colo14.top`），点工具栏上的扩展图标 → **导出全部提示词**。
3. 得到 `<剧名>-资产提示词-共N个.json`，例如 `我闺女会看病-资产提示词-共131个.json`。

### ② 改写

把 Skill 目录复制到 Agent 的 skills 目录（用户级 `~/.workbuddy/skills/` 或项目级 `<项目>/.workbuddy/skills/`），然后直接对 Agent 说：

> 把这个 JSON 里的提示词按规则改一下（附上导出的 JSON）

或手动运行（Python 3.8+，仅标准库）：

```bash
# 先列道具，AI 判断哪些是纸张/平面类（不做三视图、改为文字模糊）；把结论用 --skip-three-view 传入
python skill/manju-asset-prompt-rewriter/scripts/rewrite_prompts.py "我闺女会看病-资产提示词-共131个.json" --list-props
python skill/manju-asset-prompt-rewriter/scripts/rewrite_prompts.py "我闺女会看病-资产提示词-共131个.json" \
  --skip-three-view "prop-4=纸质文件,prop-20=纸质信封,prop-26=纸质病历" \
  --electronics "prop-12=手机,prop-57=旧手机,prop-39=投影屏幕"
# → 同目录生成：
#   我闺女会看病-资产提示词-共131个-已修改.json      （导回插件用）
#   我闺女会看病-资产提示词-共131个-修改报告.html    （逐条红绿对比，推荐先看）
#   我闺女会看病-资产提示词-共131个-修改报告.md      （纯文本版对比）
```

### ③ 写回

回到项目页，扩展面板点 **导入修改并写回**，选择 `-已修改.json`。
写回只提交有差异的提示词字段，不重新生图、不产生费用；日志会说明写回条数和未写回原因。

---

## 扩展说明（`extension/`）

- Manifest V3，最低 Chrome 102；权限：`activeTab / scripting / downloads / storage`，`host_permissions` 仅 `photo.colo14.top`。
- 当前版本 **0.2.8**。
- 扩展图标：`icons/icon16|32|48|128.png`（紫色圆角底 + 白色场记板 + 金色星光），已接入 `manifest.json` 的 `icons` / `action.default_icon`，面板标题旁也显示同款图标。
- 导出 JSON 结构：`tool / version / projectId / title / exportedAt / rows[]`；每行 `kind / id / name / field / prompt`，**不包含** `signature`（剧本正文）等无关内容。
- 白色名单守卫：只允许「读项目状态」与「保存提示词」两类请求，生图/视频/重试接口一律拦截。
- 导出与写回时自动把字面量 `\n` / `\t`（粘贴残留的占位符）还原为真实换行 / 空格。
- 日志带时间戳并持久化（`chrome.storage.local`，最多 200 条），面板只展示最近 10 条；右上角图标可一键复制完整排查日志；底部可清空历史。
- 写回日志区分：已写回 / 未写回（内容无差异）/ 未写回（ID 与名称都对不上）。

各版本改动见 [`CHANGELOG.md`](CHANGELOG.md)。

## Skill 说明（`skill/manju-asset-prompt-rewriter/`）

只改 `rows[].prompt`，其余字段、行顺序全部原样保留；可重复运行（幂等）。

| 资产 | 条件 | 动作 |
| --- | --- | --- |
| 人物 | 含 `【禁止项】` | 四行人物三视图提示词插到 `【禁止项】` 上方 |
| 人物 | 有 `【构图】` 小节 | 整段替换为新四行 |
| 人物 | 无 `【构图】` 标题、构图句嵌在段落里 | 删旧构图句，补 `【构图】` 新块 |
| 人物 | 残留旧姿态（3/4 侧身、双手交叠等） | 归一为「双臂自然下垂」并清理 3/4 表述 |
| 道具 | 开头无三视图排版段 | 整段最前面加道具三视图排版段；清理冲突的禁止项 |
| 道具（纸张/平面类） | AI 判断后 `--skip-three-view` 传入 | 不做三视图：最前面加「文字处理」模糊规则（文字只留隐约轮廓、不可读）；已加过三视图段的移除，报告单列「纸张类道具」 |
| 道具（电子/屏幕类） | AI 判断后 `--electronics` 传入 | 仍做三视图；三视图段后加「电子屏幕与标识」规则：屏幕一律黑屏关闭，不出现任何商业品牌/logo/商标/可辨认标识；同时逐句删除原文亮屏/显示内容描写（屏幕亮着、显示界面/画面/视频/照片、投射版式等）；报告单列「电子/屏幕类道具」并注明删亮屏描写处数 |
| 场景 | 开头是旧站位短句 / 无机位段 | 替换或添加规则长机位段 |
| 全部 | 含字面 `\n` / `\t` | 先还原为真实换行 / 空格，再去行尾空格 |

不改非 `prompt` 字段、不调用任何接口。人物配饰（`配饰：…` / `道具：…` 整句、`【配饰】` 小节、正文里的领带/袖扣/眼镜/银饰等）会自动删除并在报告里列出；删完仍可疑的（如口袋插的钢笔）只在报告「需人工确认」提示。

每次运行还会产出**修改报告**（`.html` + `.md`）：总览统计、需人工确认清单、按 AI 判断无需三视图清单（含理由）、按人物/场景/道具分组的逐条前后对比（`-` 改前 / `+` 改后，HTML 版带字符级高亮，可展开折叠、只看需确认）、未改动条目及原因。
详细规则见 [`skill/manju-asset-prompt-rewriter/references/rules.md`](skill/manju-asset-prompt-rewriter/references/rules.md)。

---

## 目录结构

```text
manju-asset-toolkit/
├─ README.md
├─ CHANGELOG.md
├─ LICENSE
├─ extension/                          Chrome 扩展（漫剧提示词批量工具 v0.2.8）
│  ├─ manifest.json
│  ├─ popup.html
│  ├─ popup.js                         面板逻辑：导出/导入、日志历史
│  ├─ injected.js                      页面内脚本：取项目状态、保存提示词
│  └─ icons/                           图标 icon16 / icon32 / icon48 / icon128.png
└─ skill/
   └─ manju-asset-prompt-rewriter/
      ├─ SKILL.md                      Agent 读取的技能说明
      ├─ readme.md                     给人看的使用说明
      ├─ references/rules.md           规则原文与判定依据
      └─ scripts/rewrite_prompts.py    改写脚本（Python 3 标准库）
```

## 版本与发布

- Release 标签：最新 `v1.7`（v1 首个正式版；v1.1 加修改报告与扩展图标；v1.2 道具免三视图；v1.3 只有纸张类不做三视图+文字模糊、人物禁止一切配饰；v1.4 电子类黑屏+无商业 logo；v1.5 电子类逐句删除原文亮屏/显示内容描写；v1.6 人物配饰清理兼容列表写法与否定语境；v1.7 人物构图去掉去头要求）。每次发版在 GitHub Releases 附上扩展 zip 与 skill zip，可直接下载。
- 扩展自身版本号在 `extension/manifest.json` 的 `version` 字段；技能改动跟随仓库 tag。
- 发布前检查：`node --check extension/popup.js extension/injected.js`；用一份真实导出 JSON 跑 `rewrite_prompts.py`，确认 JSON 仅 `rows[].prompt` 变化、报告可打开，再对输出跑一次确认幂等。

## 相关仓库

- [`short-drama-prompts`](https://github.com/sj7510/short-drama-prompts)（私有）：存放制作要求文档，含《漫剧工坊处理资产提示词》规则原文。

## License

[MIT](LICENSE) © 2026 hujiabin
