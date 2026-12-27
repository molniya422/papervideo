# PaperVideo 工作流总纲

> 从一篇论文（或一个产品/主题）到一条能发出去的讲解片。阶段合同以 `paperpipe/registry/*.yaml` 为准，本文说明：
> 每个阶段做什么、用什么技能、产出什么文件、什么条件才算过关、出问题去哪查。
>
> 技能总数：**74**，注册在 `.zcode/skills/`。总编排技能：`paper-explain`。
> 本地引擎检出：`engines/`（hyperframes / wise-motion / motion-lab / lieflat-code-video）。
> 组件级路径与用法速查：**[WORKFLOW-MAP.md](WORKFLOW-MAP.md)**（有什么 · 怎么做 · 在哪里）。

---

## 0. 三条原则

1. **先定方向，再渲帧。** 一句"做个视频"直接开写代码，最后一定返工。视觉内容生成前必须先有
   `design-intake.md` + `brief.md`。
2. **事实与表达分离。** 论文事实来自原文（`paper-xray` + 源码），表达来自写作者（去 AI 味），
   画面只负责把已确认的事实讲清楚。
3. **验收后可复用才算完成。** 每支片子验收后、交付前必须写复盘，把至少一条规则写回技能；
   否则下一次还会踩同一个坑。

---

## 1. 阶段总览

`md` 只走 acquire、xray。`figures` 从 intake 执行到 figures。`video` 在 qa 达到成片检查点，仍要完成 retrospective 与人审才能交付。`publish` 才增加发布环节。目录编号用于归档，执行顺序以 `contracts.yaml` 的目标阶段列表为准。

| 阶段 | 主要产物 | 通过条件 |
|---|---|---|
| intake | `0-brief/design-intake.md` | 选择表和风格内核，缺省项注明假设 |
| brief | `0-brief/brief.md` | 三方案、XML、禁止项、分镜与验收问题，定稿后登记 `prompt-forge` |
| acquire | `paper_src/` | 本地源同步，或 arXiv 脚本实际解包 TeX、明确返回 PDF_ONLY |
| xray | `2-xray/deep-read.md` | 机制、失败模式、证据分级，researcher 完稿后由 fact_checker 核查 |
| figures | `3-figures/` 下规格、图解、镜头表和登记表 | 三张真实风格帧先审，具象对象 3D 化，资产预览与角色溯源通过 |
| render | `4-video/` 源文件、预览、母带和 `5-video-final/final.mp4` | 字幕与旁白同源，预览通过，命令、音轨及封装可验证 |
| qa | `5-video-final/` 下技术、内容和观看报告 | 见 §10.7，布局错误为零 |
| retrospective | `6-review/retrospective.md`、`lessons.md` | 六维评分带证据，低分有整改，规则写回，用户验收后确认 |
| publish | `5-video-final/` 下封面、清单、计划和实际上传回执 | 用户要求发布、复核和预演完成后显式确认 |

按内容选图解技能，HTML/CSS 动效先查 `motion-lab`。只有用户点名时才使用 `wise-motion`，其他 Remotion 任务按合同记录未选原因。相机和粒子按解释需要使用，不设数量配额。

## 2. 阶段 0 · 设计访谈（问用户）

**目的**：把"做个视频"问成可执行的设计契约。**这一步就是给用户的选择功能。**

### 两种使用方式

**A. 对话内提问（默认）**
用 `AskUserQuestion`，每轮 4 题、最多两轮：

- 第一轮：视觉语言（蓝图/纸本/霓虹/极简）、主强调色、排版气质、画面密度
- 第二轮：运动性格、转场方式、旁白声音、配乐气质
- 第三轮（按需）：时长、画幅、受众、明确不要

**B. 可视化选择器（用户自己点）**
打开 [design-picker.html](design-picker.html)（或 `.zcode/skills/design-intake/templates/style-picker.html`）：

- 6 张风格卡，每张都有真实动效预览；
- 选主色、运动、转场、密度、声音、时长、画幅、受众；
- 右侧实时生成 JSON，一键复制或下载 `design-intake.md`。

### 输出契约

`output/<project>/0-brief/design-intake.md`，必须包含：
选择表 + **一句话风格内核** + （重做时）与上一版的差异。

### 用户不在线的默认值

| 项目类型 | 默认 |
|---|---|
| 论文讲解 | 工程蓝图 · 克制精确 · 中文男声 · 5–7 分钟 · 16:9 · 泛技术读者 |
| 产品发布 | 极简白或品牌色 · 轻快 · 120BPM · 45–90 秒 · 16:9 |
| 组会分享 | 编辑纸本 · 克制 · 中文男声 · 8–12 分钟 · 16:9 |
| 社交媒体 | 暗场霓虹 · 弹跳 · 竖版 · 30–60 秒 |

---

## 3. 阶段 0.5 · 提示词锻造

调用 `prompt-forge`，把访谈结果锻造成合同：

1. **三套差异化方案**（视觉隐喻 / 镜头语言 / 技术路线 / 时长各不同），选出并记录理由；
2. **XML brief**：role / subject / audience / duration / style / forbidden / storyboard / tech /
   pitfalls / acceptance；
3. **禁止清单**：必须具体到能一眼判断（"不要匀速"能判断，"不要 low"不能）；
4. **验收问题清单**覆盖开场、可读性、解释力、运动、音画同步和技术质量。交付时用实测结果或时间码回答，立项时不打分。

旁白文案在进 TTS 前先过 `humanize-writing`：一句一个意思、长短句交错、动词优先、
删掉"首先/其次/值得注意的是"。

**没有 brief 不得写代码、不得渲帧。**

---

## 4. 阶段 1 · 获取论文

`init` 接受 arXiv 编号或论文链接、本地 PDF、已解包目录。本地路径在初始化时转为绝对路径。`acquire` 递归同步原始文件，保留目录层次。原件和工作副本同时发生冲突时，先核对差异。

arXiv 路线运行 `.zcode/skills/paper-download-arxiv-paper-source/scripts/download_source.py`，将运行目录作为 `--output`，脚本在其下生成 `paper_src/`。检查源码或脚本明确标识的 PDF_ONLY 结果后登记凭据。本地 PDF 需要结构化时运行 `pdf-to-markdown` 并登记 `paper_src/paper.md`。若直接核对 PDF，执行 `python -m paperpipe decide acquire pdf-to-markdown --reason "原文可直接核对，保留 PDF 版面" --run-dir output/demo`，理由按实际情况填写。

## 5. 阶段 2 · 深度解读

调用 `paper-xray`。要求的不是摘要，而是：

- 前人方法在什么具体场景失效、作者凭什么相信能做成；
- 每个公式给形状、含义和一个能纸笔验算的例子；
- 数字自洽性核对（表内、跨表、与正文）；
- 每条推断标注【文中有据】【推断】【猜测】。

产物 `2-xray/deep-read.md` 是后续所有脚本、旁白、图解的事实源。

**门槛**：每个关键机制都有"它会怎么坏"；推断有等级。

---

## 6. 阶段 3 · 图解

| 内容形态 | 技能 |
|---|---|
| 通用系统/流程/对比 | `visual-explainer` |
| AI/ML 模型原理 | `flowchart` |
| 工程架构/数据流 | `dynamic-archify` |
| 网络协议 | `network-protocol-viz` |
| 需要"物理直觉" | `anatomy`（等距 SVG 机械插画） |
| 学习笔记页 | `scholar-notes` |
| 叙事型演示 | `card-theater` / `stacked-data-cards` / `ppt-animation` |
| 需要 AI 生图素材 | `hell-grind-aigc-skill`（写提示词） |

审美方向参考 `design-taste-frontend`：概念从主题本身长出来，拒绝默认的
"居中标题 + 三张图标卡 + 渐变"。

**门槛**：HTML 无脚本错误；每张图对应阶段 2 的一个机制点。

---

## 7. 阶段 4 · 成片（四条路线）

| 路线 | 技能 | 适用 | 典型耗时 |
|---|---|---|---|
| A 文稿→模板动画 | `knowledge-explainer-skill` | 内部过稿、草稿 | 1 分钟渲完 |
| B 学术幻灯片 | `paper-to-beamer` → `paper-slides-to-video` | 组会正式风 | 10–20 分钟 |

> 路线 B/E 为**技能自管**：技能已注册但无 paperpipe 阶段合同（不经阶段机器门）——
> 编排方按技能执行并自落 receipt 留痕；xray 深读门与交付前 review 门照常适用。
| C 3D 讲解片 | `remotion-video` | **科普/讲解交付（默认）** | 9–15 分钟 |
| D HTML 动画成片 | 阶段 3 的 HTML → `hyperframes`（引擎已检出：`engines/hyperframes`） | 已有精美 HTML 页 | 视工程 |
| E 商业片 | `business-motion-film`（含 Gauntlet 评审循环） | 产品/服务宣传短片 15–40s | 视工程 |

产品发布/品牌动效短片可用 `product-launch-motion`：一镜到底形变、光标驱动、
闭式弹簧、BPM 网格与合成音效。

### 路线 C 的标准做法（已验证两次）

1. **旁白先行**：40–70 句，一句一个语义单元；逐句 edge-tts 合成，ffprobe 量时长；
2. **时间轴自动生成**：每句一个 `<Sequence>`（音频 + 字幕），镜头长度 = 句子时长之和；
3. **版面三区隔离**：文字区 / 3D 舞台 / 字幕带，`overflow:hidden`，不共享像素；
4. **3D 用真实结构**：矩阵瓦片高度=权重、向量列、层堆叠、线框/热力图；
5. **静帧先行**：每镜头 1–2 张，检查遮挡、比例、色彩空间、曲线基线；
6. **全片渲染 → loudnorm → 抽帧复核**。

### 质量底线（不满足不算交付）

- 必须有中文旁白与成片音轨；
- 字幕必须由逐句音频驱动，禁止按权重切分；
- 至少 2 个真正的三维镜头；
- 文字与画面物理隔离；
- 抽帧看首帧、转场、最密帧、末帧；响度目标 −16 LUFS；
- 编码 `-pix_fmt yuv420p -color_range tv -colorspace bt709`。

---

## 8. 阶段 5 · 验收

技术、内容和观看三项分开验收，细则见 §10.7。`5-video-final/final.mp4` 是交付成片。技术检查通过后完成独立人工复核。发现问题时回到责任角色修订，重新核验改动所影响的预览、渲染及 QA。

## 9. 阶段 6 · 复盘、人审及可选发布

`video-retrospective` 在 `6-review/retrospective.md` 中按解释力、视觉表现、音画同步、技术卫生、内容密度、节奏给出 0–10 整数分与证据。低于 8 分须在证据列写明整改决定。`6-review/lessons.md` 至少一条 `- [类别] 规则及目标技能名`，将规则写回具体技能。人审通过后再交付。
发布独立于视频交付，具体命令见 §15。

## 10. 目录约定

```
output/<project>/
├── 0-brief/
│   ├── design-intake.md      # 访谈结果
│   └── brief.md              # 锻造后的合同
├── 1-acquire/ 或 paper_src/  # 源码/PDF
├── 2-xray/deep-read.md
├── 3-figures/*.html + 截图
├── 4-video/ 或 5-video-final/
│   ├── narration.json
│   ├── tts_build.py
│   ├── make_bgm.py
│   └── *.mp4
├── 6-review/{retrospective,lessons}.md
└── pipeline-state.json
```

工程代码在 `remotion-studio/src/`：`ai-paper/`（v2）、`blueprint/`（v3）。

---

## 10.5 大胆变换（Bold Transformation）

形式单调是视频最容易被判"平庸"的原因。默认按"大胆"档执行：

| 要求 | 标准 | 怎么查 |
|---|---|---|
| 图形族 | ≥3 套可互相变形的图形（点阵/齿轮/仪表/等距爆炸图/示波器/铆接板/雷达） | 列清单，数数量 |
| 每章形变 | ≥2 次，写清"从什么变成什么、第几秒" | 看 storyboard 表 |
| 形式转场 | 每 45 秒 ≥1 次（机械光圈/闸门/扫描擦除/拆解重组） | 按时间轴数 |
| 主视觉 | 每章一个占画面 ≥35% 的图形主体，对比度最高 | 抽帧看 |
| 禁止 | 连续 20 秒只有位移/淡入；只换色不换形；图形全部退居背景 | 抽查 |

实现手法：
- **同构形变**：把两种图形都参数化为"沿某条路径排布的点/线"，在 0.4 秒内插值参数；
- **拆解重组**：旧图形炸开成碎片（带阻尼），新图形从碎片位置收拢；
- **机械转场**：光圈叶片闭合 → 全黑 → 在新构图打开；或闸门从两侧合拢带走旧画面；
- **尺度对比**：先给一个巨大的局部（占满画面），再拉远揭示整体。

风格扩展：参考素材是**下限**不是上限。允许在参考语言上叠加相容的"卫星风格"
（如工业半调 + 示波器 + 等距爆炸图），但必须有统一的网格、配色和字重，且转场要有逻辑。

## 10.6 具象化与布局强制（3D 例子 · 零遮挡 · 2026-11-01 起 P0）

> 来源：EP05 用户审查反馈——"举例没有 3D 建模，总在读数据全是表格；遮挡与布局不合理"。
> 两条都是 **QA 机器门**（违反即 failed_permanent），不是建议。

| 规则 | 触发条件 | 硬指标 | 失败行为 |
|---|---|---|---|
| **例子 3D 化**（技能 `threejs-visual-example`） | 视频交付目标 + 例子涉及具象对象（检测目标/物理实体/几何结构） | 具象对象例子必须有 three.js 3D 建模演示（低多边形即可），3D 主体 ≥35% 画面；**纯表格/纯数字读数例示 = 0**（表格只允许作为 3D 主体旁的伴随标注）；仅在有助于解释空间关系时运镜 | figures 阶段 waiting_for_agent 退回重做 |
| **3D 确定性** | 使用 three.js | 动画挂可 seek 时间轴（GSAP onUpdate/代理对象），禁自走时钟/随机/Date.now；three.module.js 本地化 assets/vendor/（禁 CDN） | render/qa 阶段 failed |
| **零遮挡布局** | 所有成片 | hyperframes check 的 layout 段或 layout-safety-review：`content_overlap` / `container_overflow` error = 0；报告落 `5-video-final/layout_audit.json` | qa 阶段 failed_permanent |
| **3D 豁免** | 抽象数学例子（无具象对象） | route-decision 写明 reason（stage=figures, skill=threejs-visual-example, decision=skipped） | 缺豁免记录 → figures waiting_for_agent |

实现要点：three.module.js 本地 importmap

**lib3d 规范源**：`assets/lib3d/lib3d.js`（唯一事实源）——gauge3d 一律 `gauge3dSet(g, value, axisMax)`
设指针（值→角度唯一映射，与 axis_max 同基准）；修复改规范源再同步各 run，禁止只改 run 内拷贝。

**lib3d 标签层铁律**（yolo-v7 两代根因，round28 固化，违反必现线上事故）：
- `labelLayer.project()` 必须用 `anchor.getWorldPosition()`——`anchor.position` 是父级局部坐标，
  直接当世界坐标投影会把标签甩到场景中心（"标签数据位置错误"根因实测）；
- 避让用**两阶段确定性放置**：先投影全部标签 → 按 sticky sortY 排序（|Δay|<24px 保持上一帧排序）
  → 顺序放置下推。禁止逐 item 独立迟滞互相推挤——两个标签会永续对调位置（"标签频繁闪烁"根因实测）；
- 3D 包从 `assets/lib3d/` 打包：`_3dentry.build.js` 是 esbuild 入口（`--alias:three=./three.module.js`；
  three.core.js / gltfloader.esm.js / buffergeometryutils.esm.js / skeletonutils.esm.js 已 vendor 齐全），
  产出 `three3d.global.js` 同步到各 run 的 `hf/assets/vendor/`（源与产物都已入库，可直接复制重建）。

**Blender 路线**（技能 `blender-visual`）：three.js 精度不够时（物理模拟/高保真 PBR），
用 Blender 5.2.4 LTS 离线渲染帧序列，aggregator 以视频层合入 hyperframes。；检测框用 EdgesGeometry 线框贴合物体；
单场景 ≤3 光源 ≤5 万面；GSAP onUpdate 里同步相机与位姿（确定性 seek）。

---

## 10.7 渲染前人工预览门 + 导演制 + 三验收分离（2026-11-03 起 P0）

> 来源：yolo-v5 用户审查——"成片渲染前没有人工预览和分类修改意见环节"；
> 以及外部对标诊断（镜头配额化/构图遮挡/形式通过三项缺陷）。

### 渲染预览门（技能 `preview-review`；2026-11-07 起以图为核心）

> 修复记录：旧预览包只有 iframe 播放页 + md 表——file:// 下模块脚本与 GLB 被浏览器拦死，
> 用户实际什么都看不到，审批系统形同虚设。现在预览包必须有**图像证据**，执行器机器校验。

| 规则 | 触发条件 | 硬指标 | 失败行为 |
|---|---|---|---|
| **预览包** | aggregator 组装完成、渲成片前 | `paperpipe preview` 产出 4-video/preview/：**每章 3 帧实渲快照**（frames/chXX_f1..f3.png，根组合偏移 + `--at` 单帧单跑）+ **每资产转台三机位图**（3-figures/asset_previews/<asset>/a1..a3.png）+ 图像审批工作台 index.html | 缺帧/缺资产图 → generate 退出码 2、门不放行 |
| **页面内反馈** | `preview --serve 8765` | 本地服务（仅 127.0.0.1）：工作台每章/每资产带反馈表单，POST 直接写 revisions.json；file:// 模式给出等价 CLI 命令 | 意见必须分类可执行 |
| **分类意见** | 用户按图审看后 | 意见按十类登记（`paperpipe revise add`：文稿/运镜/转场/建模/动效/布局/节奏/声音/数据/字幕），路由到唯一责任角色 | 意见不分类 = 不可执行，退回澄清 |
| **过审** | 意见全 resolved | `preview --confirm` 四查：意见账本 + narration.json + 逐章帧齐 + 资产预览图齐 → 写 preview_confirmed.json；confirm 后删图/加意见门自动关闭 | 任一不齐 → 拒绝渲染（RenderAdapter waiting_for_human，两条路线同门） |

### 三张风格帧小样门（批量生成章节前）

`3-figures/style_frames/{entity,mechanism,data}.png` 三帧**真实渲染器**产出（实体演示/机制推导/
数据比较），验证造型方向/主背景分离/接触阴影/标签可读性/数值映射——导演过审才许 model_builder
批量铺章（on_fail: waiting_for_human）。通过后该视觉语法全片复用，偏离即退回。

### 导演制

- **主编排 agent = 导演**：对全片画面负最终责任，拥有退回权/删改权/样片否决权；
- visual_planner 恢复**镜头规划**职责（shot_plan.json：每章镜头序列 + pacing 裁定 + 退回建议），
  登记表 README.md 由 aggregator 从规格自动生成；
- 相机/粒子**无数量配额**：每个动作过三问（观众现在需要看什么？说明什么？为何必须动？），
  答不上保持稳定；粒子只在表示数据/采样/流动时默认启用；
- 关键标签用 lib3d `labels2d` 屏幕坐标标注层（投影锚点/实测边界/避让/引线/逐相机帧检查）——
  零遮挡指**观众看到的画面**，标签成为 DOM 盒子后才可被布局审计真正看见。

### 三验收分离（qa 阶段）

| 验收 | 检查什么 | 通过证据 |
|---|---|---|
| 技术验收 | 流/规格/faststart/响度 + 布局审计 + **黑帧 blackdetect + 冻结帧 freezedetect（真停摆判据 n=0.0008 d≥8；全静止段 <8s 硬规则，见 motion-doctrine）**（执行器真实执行，布局 error 不得带病 passed） | qa_report.json 实测数据 |
| 内容验收 | 数值→几何映射与轴刻度同基准（ch18 教训：75 的柱在 0-80 轴 = 75/80×轴高）；教学示意标注示意性质 | `content-mapping-review` receipt（缺失 → waiting_for_agent） |
| 观看验收 | 构图/可读性/节奏/解释效果 | 带时间码问题清单（导演+用户；创作 agent 不自评） |

评分纪律：brief 只写**可判定的验收问题**（不预填分数）；复盘低分合法但 <8 项必须附整改决定
（整改/退回/拒收/删除/重做）；不允许无证据的高分，也不允许无整改决定的低分。

---

## 11. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 渲染第 1 帧就失败，404 public/audioN/bgm.wav | BGM 没生成 | 先跑 `make_bgm.py`，再 `ls public/audioN` |
| BGM 生成 MemoryError | float64 全片数组 | 改 float32；噪声用降采样生成 |
| 字幕与语音不同步 | 按权重切分镜头时长 | 改为逐句音轨 + 每句一个 Sequence |
| 3D 元素被"拉回原点" | `scale` 与子元素 `position` 同层 | 外层定位、内层缩放 |
| 热力图发白 | DataTexture 未设 sRGB | `tex.colorSpace = THREE.SRGBColorSpace` |
| 线框矩阵看不出模式 | 低权重格仍有底色 | 用 `v^1.7` 映射，低值近乎透明 |
| 曲线悬空 | 用了 `(v-0.5)*h` | 改 `v*h` 锚定基线 |
| TTS 批量失败 | 服务端限流 | 逐句重试 + 1–5 秒退避；已成功的跳过 |
| 成片偏亮/偏灰 | yuvj420p full range | 重封装 `-pix_fmt yuv420p -color_range tv -colorspace bt709` |
| 响度偏低 | 未归一 | `loudnorm=I=-16:TP=-1.5:LRA=11` |
| 音频混音崩溃（FFmpeg exited 3165764104） | Remotion 捆绑 ffmpeg 缺 f32le 混流器 | 换全量构建（npm @ffmpeg-installer）+ `HYPERFRAMES_FFMPEG_PATH` |
| aac 编码后 TP 超标 +2~5dB | 旧版 aac 编码器对密集合成内容过冲 | 响度/TP 以 audio_master.wav（WAV 母带）验收，母带阶段留 TP 余量 |
| 渲染卡在 installing chrome-headless-shell | 渲染器不用 HYPERFRAMES_BROWSER_PATH | 用 `PRODUCER_HEADLESS_SHELL_PATH` 指向本机 Chromium/Chrome |
| 渲染帧序列撑爆 C 盘（ENOSPC） | 帧序列走 os.tmpdir() | `TMP/TEMP/TMPDIR` 重定向大容量盘 |
| 挂载文档里 importmap 报 null-base | 子合成内联后 ESM 相对解析失败 | esbuild `--format=iife` 打全局包（window.THREE/window.__lib3d） |
| QA 黑帧/冻结检查长期"通过"实则空转 | ffmpeg 滤镜输出冒号后带空格（`freeze_start: 0.03`），`([\d.]+)` 静默不匹配 | 解析正则一律 `\s*`；检查解析必须拿真实输出样本做单测（round26） |
| freezedetect 把缓慢推拉判成死帧 | n=0.003 误判 0.1-0.2%/帧慢漂移（实测 17K 像素/秒可见缓移） | 真停摆判据 n=0.0008（逐帧 identical）+ 代理渲染实测动效幅度 |
| 标签全部飞到场景中心 | labelLayer 用 `anchor.position`（父局部坐标）当世界坐标投影 | 改 `getWorldPosition()`（round28；改规范源再同步 run） |
| 两个标签永续对调位置（闪烁） | 逐 item 独立迟滞互相推挤，逐帧重排打架 | labelLayer 两阶段确定性放置 + sticky sortY（round28） |
| final.mp4 过期但缓存仍命中 | 缓存幂等只看"存在"（final 落后 raw 38 分钟蒙混过关实测） | 缓存新鲜度断言：核对渲染指纹、最新凭据及 raw、母带和成片哈希 |
| 渲染子进程找不到 ffmpeg / `-o` 写错目录 / 成片无声 | 依赖系统 PATH / 相对路径按子进程 cwd 解析 / BGM 只在缓存命中路径混入 | 执行器环境归一：捆绑 ffmpeg 前置注入子进程 PATH、`-o` 按 run 目录解析、`_ensure_bgm` 缓存/非缓存双路共用 + `render.bgm` 配置（round24-26） |
| esbuild 打包后运行 404 | three.module.js 依赖 three.core.js，gltfloader 依赖 utils；缺文件或缺 alias | `--alias:three=./three.module.js` + 全部依赖同目录 staging（assets/lib3d/ 已备齐） |

---

## 12. 技能清单（74）

**编排与元技能（9）**
`paper-explain` · `design-intake` · `prompt-forge` · `video-retrospective` ·
`humanize-writing` · `video-production-guide` · `design-taste-frontend` ·
`model-asset-brief`（强制建模描述网关：先 12 字段 brief 后建模） ·
`3d-asset-pipeline`（可重复资产流水线：brief→来源→接入→质检→登记）

**解读与获取（3）**
`paper-xray` · `paper-download-arxiv-paper-source` · `pdf-to-markdown`

**图解（9）**
`visual-explainer` · `flowchart` · `dynamic-archify` · `network-protocol-viz` ·
`anatomy` · `scholar-notes` · `card-theater` · `stacked-data-cards` · `ppt-animation`

**成片（7）**
`remotion-video` · `knowledge-explainer-skill` · `hyperframes` · `code-mv-render` ·
`lemo-opuscar` · `opus-video-skills` · `product-launch-motion` · `business-motion-film`

**动效方法论（HyperFrames 官方，6）**
`motion-doctrine`（网关，先读） · `cut-the-curve`（转场目录） · `seam-craft` ·
`oversized-cursor` · `captions-overlay` · `changelog-video`

**引擎与迁移（3）**
`hyperframes`（引擎主技能，本地检出 `engines/hyperframes`） · `hyperframes-cli` ·
`remotion-to-hyperframes`（Remotion 工程迁移）

**视频理解与 QA（16）**
`video-qa-frameproof` · `video-technical-review` · `layout-safety-review` ·
`compare-video-runs` · `storyboard-extract` · `storyboard-understand` · `storyboard-ocr` ·
`storyboard-transitions` · `segment-evidence` · `segment-storyboard` · `video-shots` ·
`source-media-signals` · `video-artifact-intake` · `review-bundle` · `skill-catalog` ·
`package-review-prompt`

**B 站流水线（5）**
`paper-to-bilibili` · `paper-to-beamer` · `paper-slides-to-video` · `paper-video-cover` ·
`paper-bilibili-uploader` · `sustech-beamer-theme-fix`

**风格演示库（6）**
`video-shot-demos` · `swiss-shot-demos` · `phone-ui-demos` · `win11-ui-demos` ·
`ui2v-motions` · `hell-grind-aigc-skill`

**动效库与商业片补充（3）**
`motion-lab`（160 CSS 动效，检出 `engines/motion-lab`） · `wise-motion`（101 Remotion 动效，检出 `engines/wise-motion`） ·
`lieflat-code-video`（产品发布片 Starter，检出 `engines/lieflat-code-video`）

> 各技能具体路径与用法：[WORKFLOW-MAP.md](WORKFLOW-MAP.md) §5。

---

## 13. 一页速查

在支持工作区技能的客户端使用 `/paper-video <PDF|arXiv|目录> [design.json]`。只需解读时用 [README 快速上手](README.md#快速上手) 的 `md` 示例。手动推进和断点恢复见 §15，目录索引见 [组件地图](WORKFLOW-MAP.md)。

## 14. 社媒切片流水线（60s 短视频 · v7 起可用）

长版成片后，可按同一主题拆 30-60s 竖/横短视频。触发语：「把这篇论文拆成 N 条短视频，先做第 1 条」。

### 结构合同（每条必过）

1. **0-3s 钩子**：第一句旁白直接抛出问题，配全片对比度最高的画面；结尾停持 +2s
2. **8 镜内讲完一个概念**：每镜一句旁白（≤5.5s），句子时长驱动镜头长度
3. **步骤大标题**：顶部 62px 白字 + accent 光晕 + "SEC 0X · kicker" 芯片；每镜切换
4. **三级层级**：当前元素全亮 / 关联元素 50% / 环境压暗 20-35%
5. **因果动画**：画面里每个动起来东西都必须是旁白正在讲的；装饰性动效一律删
6. **大字幕**：42px，底部安全区（横 70 / 竖 260），左缘强调色边框，逐句与 Audio 同 Sequence
7. **结尾卡**（≥5s 停持）：一句核心结论 + 下一集预告 + 收藏 CTA + 账号签名
8. **机位**：每镜 2-4 个 cue（推拉摇移），cue 前先反算 `screen = center + (world-cam)*s` 保证主体不出画
9. **转场**：机械快门 9f 进 9f 出（上下闸门 + 危险条 + SEC 标签）

### 发布编码（平台规范，全部成片必跑）

```bash
FF=node_modules/@remotion/compositor-win32-x64-msvc/ffmpeg.exe
$FF -i raw.mp4 -c:v libx264 -preset slow -profile:v high \
  -b:v 9M -maxrate 12M -bufsize 15M -g 60 -keyint_min 30 \
  -pix_fmt yuv420p -color_range tv -colorspace bt709 \
  -color_primaries bt709 -color_trc bt709 \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11" -c:a aac -b:a 192k -ar 48000 \
  -movflags +faststart final.mp4
```

### 竖版规则

- 9:16 = 世界坐标 scale 0.6 + 中轴 830（**不是中心裁切**）；标题区 top 110 / 内容带 / 字幕带 bottom 260 三段隔离
- 竖版专用大字幕放宽到 42px 以上，且字幕必须落在平台 UI 安全区内

### 拆条主题清单（Attention Is All You Need · EP 系列）

1. Attention 到底在注意什么？（本片 EP01）
2. Q、K、V 分别是什么？
3. 为什么要做点积？
4. softmax 如何把分数变成权重？
5. 加权求和如何产生新的词表示？
6. 多头注意力为什么比单头更强？
7. 位置编码解决了什么问题？
8. Encoder 和 Decoder 如何串起来？
9. Transformer 为什么能并行计算？
10. 一句话总结 Transformer

---

<a id="paperpipe"></a>
## 15. paperpipe 统一执行器（v2）

把整条流水线从"自然语言约定"升级为可执行的状态机。**四层职责**：paper-explain 路由器 →
技能层 → 子智能体层（handoff）→ 执行器（只管 DAG/状态/哈希/机器门禁，验证 receipt，不假装调用技能）。
**唯一事实源：`paperpipe/registry/{routes,skills,agents,contracts}.yaml`** —— 路由表、74 技能注册、
14 个子智能体角色、阶段合同（requires/条件技能/机器门/人工门）全部从注册表读取。

9 阶段 DAG：`intake → brief → acquire → xray → figures → render → qa → retrospective → publish`
（拓扑序见 registry；阶段与工作流 §0-6 的编号是映射不是同一套）。

**8 种状态**（schema: paperpipe-state/3）：
`pending / running / waiting_for_agent / waiting_for_human / passed / not_applicable / failed_retryable / failed_permanent`
- `waiting_for_agent` = 等 agent 按技能产出；`waiting_for_human` = 人审门；二者**都停止下游**；
- `failed_retryable`（transient 耗尽，可 retry）/ `failed_permanent`（需改内容或配置）；
- `not_applicable` = target 不含此阶段（md→xray · figures→figures · video→qa 后复盘 · publish→publish 终止）；
- 普通 `warn` 语义废除，警告进独立 `warnings` 列表。

**门禁语义**：
- 阶段启动前所有 requires 必须 `passed/not_applicable`，否则 skipped_by_prerequisite 审计并停止；
- `retry` 与 `run --stage`（自动按拓扑排序）同样过前置检查；
- **技能凭据（receipt）**：`output/<run>/receipts/{skills,tools,agents}/` + `route-decisions.json`；
  执行器按 contracts.yaml 验证 receipt 存在/技能已注册/产物存在/哈希一致——
  **"brief 里提过技能名"不再算调用**；条件技能（图解主技能组、动效库组）可凭
  route-decision（skipped+理由）豁免（CLI：`paperpipe decide <stage> <skill> --reason "…"`）；
- **触发谓词（2026-11-07 Round 4）**：条件技能凭据要求由 `trigger_when` 机器谓词决定
  （原子：input=arxiv/pdf/dir · route= · target= · file= · cfg:= · physics_sim）——
  触发条件不成立不拦（本地 PDF 不再被 arXiv 技能凭据卡死、dry-run 发布不再被上传凭据卡死）；
  `hard: true` 的技能（blender-visual 物理模拟）一旦被 enriched_spec 的 physics_sim 声明触发，
  route-decision 不可豁免，只认真实产出的 receipt；
- **render 端到端（2026-11-07 Round 4）**：渲染后执行器自动 audio_master（loudnorm 母带）+
  remux 出 `5-video-final/final.mp4`（faststart）——成片唯一交付路径（`4-video/final.mp4` 兼容旧 run）；
  render-raw 无音轨 → waiting_for_agent；混合管线 blender 帧序列逐章断言连续（丢帧拦截）
  且必须有 remux tool receipt；渲染预览门两条路线同门；
- 人审门：`review --confirm` 程序化核对 QA passed + 复盘六维全部有分且每项有证据 +
  低分项附整改决定 + 无占位符 + lessons ≥1 条规则且指明写回目标技能 + video-retrospective receipt；确认哈希绑定产物；
- 发布双门：`publish --confirm` 需 review 已确认 + 哈希全匹配 + 封面存在；真实上传需
  publish.command 且回执 exit=0 才置 uploaded，失败 → failed_retryable 绝不谎报。

含：输入/产物哈希、尝试计数、transient 指数退避重试、文件锁、`.partial` 原子写、
`run.log.jsonl` 事件日志、状态文件内 audit trail、按输入哈希的幂等续跑。
**legacy**：旧 schema（paperpipe-state/1、/2）的 run 冻结只读（status 打 LEGACY 标记），
resume/retry/publish 拒绝，重做请使用新 `--run-id`。`init --force` 会删除原目录中的产物。

### 新建与恢复

从仓库根目录执行。示例固定 `--run-dir`，防止同时维护多个项目时操作到其他项目。`init` 会保留已存在的运行级 `paperpipe.yaml`。使用选择器时将导出的配置放在 `output/demo/`，设计文档放在 `output/demo/0-brief/`。确认 `target`、`route` 与运行目标一致。

```powershell
python -X utf8 -m paperpipe validate --target video
python -X utf8 -m paperpipe init 1706.03762 --run-id demo --target video
python -X utf8 -m paperpipe run --run-dir output/demo
python -X utf8 -m paperpipe status --json --run-dir output/demo
```

- `run`、`resume` 按依赖顺序停在首个等待或失败点。`status --json` 的 `next` 给出当前阶段、原因与建议命令，等待时 `next.evidence_needed` 列出尚缺或过期的技能凭据。全部通过时为 `null`。该命令显示已保存的进度，`resume` 才会重验缓存。
- `run --stage intake,brief` 自动按拓扑排序。`retry <stage>` 显式重置本阶段的尝试次数。单跑时会复验未选中的依赖。输入、相关配置、合同、在途角色技能或交付物变更时，按提示更新证据。
- `run`、`resume` 和 `retry` 遇到等待可返回 0，自动化程序仍需检查各阶段状态。阶段失败返回 1。`agents` 返回 2 表示交接尚未完成。并发写同一项目时，后来的写入方等待运行锁，超时后可再试。日志按事件追加到 `run.log.jsonl`。
- 默认假设由执行器实际生成时可自动留证。手动访谈或选择器导入后登记 `receipt intake design-intake --output 0-brief/design-intake.md`。brief 骨架需由技能完成并登记 `receipt brief prompt-forge --output 0-brief/brief.md`。其他触发项按 §16 处理。命令片段前加 `python -m paperpipe`，末尾加 `--run-dir output/demo`。

<a id="handoff"></a>
## 15.1 子智能体交接

`run` 或 `resume` 生成信封。执行 `python -m paperpipe agents --stage xray --run-dir output/demo`，从可派发列表读取实际编号。以下命令中的尖括号内容须替换。

```text
python -m paperpipe handoff show <hid> --run-dir output/demo
python -m paperpipe handoff finish <hid> --output <逗号分隔的产物路径> --response-file response.json --run-dir output/demo
python -m paperpipe receipt xray paper-xray --output 2-xray/deep-read.md --run-dir output/demo
python -m paperpipe resume --run-dir output/demo
```

每个角色先 `show`，按返回的任务、提示词、必读技能和输入快照派发，角色交回后再 `finish`。产物相对运行目录，须覆盖 `output_paths` 全部文件。`--response-file` 指向实际回传文件，也可用 `--note` 传递实质结论。依赖、输入、技能或证据过期时 `agents` 显示 `stale`，按依赖顺序重新 `show`、派发和核验。旧项目缺少完整证据时也按此恢复。禁止代写生产产物或手工编辑凭据。

| 阶段 | 顺序与交接责任 |
|---|---|
| xray | researcher → fact_checker。后者独立核查定稿，输出为其信封内 `response.json`。错误退回原作者，修订后重新核查 |
| figures | example_writer、data_viz_builder、style_director 并行 → spec_enricher → model_builder 与 visual_planner 可并行。批量建模前导演审三张真实风格帧。visual_planner 产出 `shot_plan.json` 和登记表初版 |
| render | aggregator 组装时间轴、字幕并从规格自动刷新登记表 → narration_editor 独占 `4-video/narration.json`。两者共用 `enriched_spec.narration_cues`。render_worker 由执行器承担 |
| qa | 机器检测后派 technical_qa 与 visual_qa 并行，各写自己的报告。另核对内容映射 |
| publish | release_reviewer 核对本次成片、封面和复盘并交回 `5-video-final/release_checklist.json`，无上传权限 |

### 预览、验收和发布

1. `run --stage render` 创建组装与旁白信封。HyperFrames 按 `render.cwd` 收集宿主页、字幕页，`output_globs` 自动纳入章节页。Remotion 配置合成 ID 和非空 `render.sources`，工作区源码用 `root:` 前缀。两条路线都需交回 `3-figures/README.md`。登记表若变化，重新核实绑定旧版的技能凭据。
2. 完成 `humanize-writing`、`captions-overlay` 并登记真实产物后，`preview` 生成全片预览，`preview --serve 8765` 启动本地审看服务。`revise add` 登记意见，责任角色修订后 `revise resolve`。`preview --chapters 5` 可补拍，确认仍要求全片覆盖。素材、源码、预览页、帧、意见或凭据变化后，重新生成并请用户审看，获同意后 `preview --confirm`。
3. `resume` 由执行器渲染和封装。短音轨补静音保留画面，听审仍须检查结尾。技术报告、角色复核与 `content-mapping-review` 都通过后，按 §9 完成复盘，登记 `receipt retrospective video-retrospective --output 6-review/retrospective.md,6-review/lessons.md`。用户看过并验收后 `review --confirm`，再 `resume`。确认绑定成片、QA 报告和复盘。
4. 只有用户要求发布时执行 `run --target publish`。准备封面并登记所用文件，完成发布复核，执行 `publish --dry-run`。只有获得明确上传授权才执行 `publish --confirm demo`。缺少 `publish.command` 只会生成准备状态。授权只对当前命令有效，超时或回执异常时先核对平台记录。
5. 已上传时检查 `uploaded` 和 `5-video-final/upload_receipt.json`。若阶段仍等待技能凭据，按实际调用登记 `paper-bilibili-uploader` 等凭据后 `resume`。已有上传记录时禁止重复投递。

## 16. 技能调用门禁

`registry/contracts.yaml` 的 `conditional_skills` 给出触发谓词、产物、验收条件和失败动作。`before_render` 要求在耗时渲染之前完成，`after_upload` 只在真实上传后验收。`hard: true` 禁止用跳过理由替代。其他已触发但未选的技能用 `decide` 说明理由。Blender 帧由 model_builder 交接，预览与渲染共用输入清单，排除预览包、原片、母带和成片。`physics_sim: true` 的每章都须具备 `4-video/blender/chXX/frame_NNNN.png` 连续序列与后续 remux 证据。

`receipt` 只在实际使用技能后执行。新凭据记录产物哈希，按编号复验最新一份。`receipt_outputs` 指明必需文件，`receipt_inputs` 指明要绑定的输入，例如 `content-mapping-review` 自动绑定本次 `5-video-final/final.mp4`。素材变更时须重新检查产物并登记，不能沿用旧凭据。`python -X utf8 -m paperpipe validate --target video` 复核路由、技能目录、打包清单和依赖。根目录用 `python -X utf8 -m pytest -q` 或 `python -X utf8 -m unittest discover -s paperpipe/tests` 运行回归。

### 历史案例与教训

| 跳过的技能 | 实际后果 |
|---|---|
| `motion-doctrine` | v6-v8.1 的缓动曲线全部凭感觉，直到 EP03 才读 |
| `video-qa-frameproof` | EP02 有一帧冻结画面上线后才被发现 |
| `layout-safety-review` | EP02 k07 标注被标题盖住，静帧审计才查出来 |
| `paper-video-cover` | 四支视频发布时全部没有封面 |
| `design-taste-frontend` | v7 社媒版风格太素，用户打回两轮 |
| `pdf-to-markdown` | paper-xray 直接读 tex，遗漏了 PDF 中才有的图表信息 |
