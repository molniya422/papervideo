# PaperVideo · 论文讲解技能套件

从一篇 PDF/arXiv 论文出发，经深度解读、图解可视化，一路做成讲解动画视频并发布。
共 **74 个技能**，注册在 `.zcode/skills/`（workspace 级，在本仓库目录下启动 agent CLI 即装即用）；
路由表/阶段合同/子智能体角色的唯一事实源在 `paperpipe/registry/*.yaml`，由 `paperpipe` 执行器按其验证。

> 从 [工作流总纲](WORKFLOW.md) 查看交付条件，在 [组件地图](WORKFLOW-MAP.md) 查找命令和文件。
> 默认生成视频到复盘与人工验收。上传需要用户单独授权。

## 安装

```bash
git clone https://github.com/molniya422/papervideo.git
cd papervideo
python -X utf8 -m paperpipe --help    # 执行器自检
```

技能为 workspace 级注册：用支持 `.zcode/skills/` 的 agent CLI 在本仓库目录下打开即生效。
引擎检出（hyperframes 等）不入库，按 [docs/REFERENCED-REPOS.md](docs/REFERENCED-REPOS.md) 克隆恢复。

## 一键全流程指令

**`/paper-video <PDF|arXiv|目录> [design.json] [--target video]`**（技能 `paper-video`）：一条指令跑完
设计合同→brief→DAG→14 角子智能体派发环→三张风格帧小样门→渲染前人工预览（十类修改意见）→
渲染→三验收分离 QA→复盘→交付。子智能体派发环用 `paperpipe agents` +
`paperpipe handoff show/finish` 命令驱动；渲染预览用 `paperpipe preview` + `revise`。

## 论文讲解工作流

`paper-explain` 按需求选择目标。`/paper-video` 默认走 HyperFrames，定制 Remotion 可指定 `--route remotion`。

| 想得到什么 | 目标 | 执行范围 |
|---|---|---|
| 深度解读、笔记 | `md` | 获取论文 → 深读 → 独立核查 |
| 图解 | `figures` | 设计访谈 → brief → 获取 → 深读与核查 → 图解与镜头规划 |
| 视频 | `video` | 图解流程 → 组装与旁白 → 人工预览 → 渲染 → 技术、内容、观看验收 → 复盘与人审 |
| 发布 | `publish` | 视频流程 → 封面与发布复核 → 预演 → 显式确认上传 |

制作视觉内容前，先用 `design-intake` 确定风格、主色、动效、声音、时长、画幅和受众。
`prompt-forge` 给出三套方案、XML brief、禁止清单与可判定的验收问题。定稿后才能写动画代码或渲帧。
旁白进 TTS 前经 `humanize-writing` 处理。验收后将至少一条复盘规则写回对应技能。

成片四条路线：**A** `knowledge-explainer-skill`（文稿→动画 mp4，快）·
**B** `paper-to-beamer`+`paper-slides-to-video`（学术幻灯片配音，正式）·
**C** `remotion-video`（Remotion 自定义动画/仿真，自由）·
**D** 阶段 3 的 HTML 动画页 → `hyperframes` 确定性渲染成 MP4。

## 已注册技能一览（74 个 · 与 `paperpipe/registry/skills.yaml` 三账对齐）

### 核心流水线与元技能（11）

| 技能 | 来源 | 用途 |
|---|---|---|
| `paper-video` | 本项目 | 一条指令跑完论文→讲解视频全流程（参数解析→设计合同→brief→DAG→子智能体派发环→渲染→QA→复盘→交付） |
| `paper-explain` | 本项目 | 用户要求讲论文/做成讲解视频时的总路由器 |
| `preview-review` | 本项目 | 渲染前人工预览 + 分类修改意见（十类：文稿/运镜/转场/建模/动效/布局/节奏/声音/数据/字幕）+ 三张风格帧小样门 |
| `content-mapping-review` | 本项目 | 内容验收——数据组件的数值→几何映射与轴刻度同基准核对（ch18 教训：75 的柱在 80 轴上顶满） |
| `design-intake` | 本项目 / 检出改编 | 有视觉交付目标时的设计访谈 |
| `prompt-forge` | 本项目 | 任何画面生成之前的合同锻造 |
| `humanize-writing` | 本项目 | 旁白进 TTS 之前 |
| `video-retrospective` | 本项目 | 视频交付后 |
| `video-production-guide` | 本项目 | 视频生产总方法论参考 |
| `design-taste-frontend` | 本项目 | 任何视觉生成之前 |
| `skill-catalog` | 本项目 | agent 发现可用技能 |

### 获取与解读（3）

| 技能 | 来源 | 用途 |
|---|---|---|
| `paper-download-arxiv-paper-source` | [yhbcode000/paper-share-skills](https://github.com/yhbcode000/paper-share-skills) | 输入为 arXiv id |
| `paper-xray` | [Wang-auspicious/paper-xray](https://github.com/Wang-auspicious/paper-xray) | 需要论文事实/机制说明 |
| `pdf-to-markdown` | 同上 | 本地 PDF 且需结构化文本（公式/表格） |

### 图解可视化（9）

| 技能 | 来源 | 用途 |
|---|---|---|
| `visual-explainer` | [nicobailon/visual-explainer](https://github.com/nicobailon/visual-explainer) | 通用系统/流程/对比图解（默认主图解技能） |
| `flowchart` | [Unclecheng-li/AI_Animation](https://github.com/Unclecheng-li/AI_Animation) | AI/ML 模型原理图 |
| `dynamic-archify` | 同上 | 工程架构/数据流 |
| `network-protocol-viz` | 同上 | 网络协议类论文 |
| `anatomy` | [wheresryan22/anatomy](https://github.com/wheresryan22/anatomy) | 需要物理结构直觉（等距机械插画） |
| `scholar-notes` | AI_Animation | 用户要学习笔记页 |
| `card-theater` | AI_Animation | 叙事型分步演示 |
| `stacked-data-cards` | AI_Animation | 论点数据卡牌堆（录屏即成片） |
| `ppt-animation` | AI_Animation | PPT 风格翻页演示（适配录屏） |

### 3D 资产与建模（4）

| 技能 | 来源 | 用途 |
|---|---|---|
| `threejs-visual-example` | 本项目 | 具象对象例子必须 3D 化（three.js 建模演示，禁纯表格读数） |
| `blender-visual` | 本项目 | Blender 3D 建模与离线渲染——高保真模型/PBR 材质/物理模拟/粒子系统，输出确定性帧序列 |
| `3d-asset-pipeline` | 本项目 | GLB 资产可重复流水线（建模→转台三机位预览→入 Assets 库，用户实证可用后才批量铺章） |
| `model-asset-brief` | 本项目 | 建模前资产契约——逐章需要的实体/材质/动作清单，驱动 3d-asset-pipeline |

### 成片引擎（13）

| 技能 | 来源 | 用途 |
|---|---|---|
| `remotion-video` | 本项目 | 定制讲解成片（路线 C，默认） |
| `knowledge-explainer-skill` | [znyupup/knowledge-explainer-skill](https://github.com/znyupup/knowledge-explainer-skill) | 快速视频（路线 A 模板） |
| `paper-to-beamer` | 本项目 | 论文→SUSTech Beamer 11 节幻灯片→编译 PDF（路线 B 组会幻灯片） |
| `paper-slides-to-video` | 本项目 | 幻灯片 PDF→横竖双配音 MP4（edge-tts） |
| `hyperframes` | AI_Animation | 已有 HTML 动画 → 确定性 MP4（路线 D） |
| `code-mv-render` | AI_Animation | 代码音乐视频/数据纪录片 |
| `lemo-opuscar` | AI_Animation | 59 种代码导演风格库 |
| `opus-video-skills` | AI_Animation | 手绘水彩/水墨角色动画 |
| `product-launch-motion` | 上游检出（product-launch-motion） | 产品发布动效（一镜到底/光标驱动） |
| `business-motion-film` | 风格演示库（检出） | 产品/服务宣传短片 15-40s（路线 E） |
| `lieflat-code-video` | 引擎检出（PolyForm-NC） | 产品发布片 Remotion Starter（12 kit 模块） |
| `hyperframes-cli` | 引擎检出（同上） | hyperframes 命令行细节 |
| `remotion-to-hyperframes` | 引擎检出（同上） | Remotion 工程迁移到 hyperframes |

### 动效方法论与动效库（9）

| 技能 | 来源 | 用途 |
|---|---|---|
| `motion-doctrine` | HyperFrames 官方方法论 | 实际制作任何动效之前（网关，先读） |
| `cut-the-curve` | HyperFrames 官方方法论 | 使用自定义缓动曲线 |
| `seam-craft` | HyperFrames 官方方法论 | 有转场的镜头 |
| `oversized-cursor` | HyperFrames 官方方法论 | 光标驱动演示 |
| `captions-overlay` | HyperFrames 官方方法论 | 有字幕的成片 |
| `changelog-video` | HyperFrames 官方方法论 | 版本变更视频，领域不符 |
| `motion-lab` | 引擎检出（Motion.Lab） | HTML/CSS 运行时动效（先查库再动手） |
| `wise-motion` | 引擎检出（[WiseWong6/wise-motion](https://github.com/WiseWong6/wise-motion)，Apache-2.0） | Remotion 运行时动效（仅用户点名时使用） |
| `code-animation-prompts` | 引擎检出（[XiaoyeCodes/code-animation-prompts](https://github.com/XiaoyeCodes/code-animation-prompts)） | 341 种代码动画风格库（193 静帧 + Canvas 参考实现 + 离线挑选器）——风格选型与视频/图解视觉语言参考 |

### 质检与发布（11）

| 技能 | 来源 | 用途 |
|---|---|---|
| `video-qa-frameproof` | AI_Animation | 视频渲染完成后的机器技术 QA |
| `video-technical-review` | 本项目 | QA 机器检查通过后、交付前的内容技术审查 |
| `layout-safety-review` | 本项目 | 安全区/遮挡/字幕审查 |
| `compare-video-runs` | 本项目 | 多版本对比择优 |
| `paper-video-cover` | 本项目 | 用户要求发布或平台要求封面 |
| `paper-bilibili-uploader` | 本项目 | 真实上传 B 站 |
| `paper-to-bilibili` | 本项目 | B 站全流程一键编排 |
| `hell-grind-aigc-skill` | [renmu2017/Hell-Grind-AIGC-Skill](https://github.com/renmu2017/Hell-Grind-AIGC-Skill) | 需要 AI 生图素材/概念封面 |
| `review-bundle` | 本项目 | 打包评审材料 |
| `package-review-prompt` | 本项目 | 打包评审提示词 |
| `sustech-beamer-theme-fix` | 本项目 | 旧 Beamer 模板缺 `\setsource` 等宏的修复 |

> `content-mapping-review`（内容验收）与 `video-retrospective`（复盘）见上方"核心流水线与元技能"，不重复计数。

### 参考视频理解（9）

| 技能 | 来源 | 用途 |
|---|---|---|
| `storyboard-extract` | 参考视频理解（检出改编） | 参考视频镜头拆解 |
| `storyboard-understand` | 参考视频理解（检出改编） | 参考视频叙事理解 |
| `storyboard-ocr` | 参考视频理解（检出改编） | 参考视频 OCR |
| `storyboard-transitions` | 参考视频理解（检出改编） | 参考视频转场分析 |
| `segment-evidence` | 参考视频理解（检出改编） | 视频证据分段理解 |
| `segment-storyboard` | 参考视频理解（检出改编） | 视频分段故事板 |
| `video-shots` | 参考视频理解（检出改编） | 镜头语言参考 |
| `source-media-signals` | 参考视频理解（检出改编） | 素材信号分析 |
| `video-artifact-intake` | 本项目 | 复盘前产物清点 |

### 风格演示库（5）

| 技能 | 来源 | 用途 |
|---|---|---|
| `video-shot-demos` | 风格演示库（检出） | 分镜演示风格库 |
| `swiss-shot-demos` | 风格演示库（检出） | 瑞士风格分镜演示库 |
| `phone-ui-demos` | 风格演示库（检出） | 手机 UI 演示风格库 |
| `win11-ui-demos` | 风格演示库（检出） | Win11 UI 演示风格库 |
| `ui2v-motions` | 风格演示库（检出） | GSAP 动效索引 |

## 目录结构

```
papervideo/
├── .zcode/skills/          # ⭐ 74 个技能注册处（workspace 级，与 registry 三账对齐）
├── paperpipe/              # 执行器（9 阶段 DAG / 8 状态机 / receipts 凭据 / registry/*.yaml 唯一事实源）
├── assets/lib3d/           # 3D 规范源（lib3d.js 唯一事实源 + three.js vendor + _3dentry.build.js 构建配方）
├── engines/                # 引擎检出（不入库；按 docs/REFERENCED-REPOS.md 克隆恢复）
├── docs/                   # 引用仓库清单（REFERENCED-REPOS.md）与选择器截图
├── WORKFLOW.md             # 工作流总纲（阶段/产物/门槛/排查）
├── WORKFLOW-MAP.md         # 组件地图（有什么/怎么做/具体路径速查）
├── design-picker.html      # 可视化风格选择器（单文件，61 决策维度·九区）
├── remotion-studio/        # Remotion 4 自定义动画工作台（源码入库；首次使用先 npm install）
├── output/                 # 运行产物（gitignore，不入库；按 run-id 分目录）
├── .tmp-repos/             # 上游仓库缓存（AI_Animation 为按需裁剪下载；技能本体已复制，此目录可删）
└── README.md
```

## 快速上手

在仓库根目录执行以下示例。首次运行需要能访问 arXiv，也可以把论文编号换成本地 TeX 目录或 PDF 路径。

```powershell
python -X utf8 -m paperpipe validate --target md
python -X utf8 -m paperpipe init 1706.03762 --run-id demo --target md
python -X utf8 -m paperpipe run --run-dir output/demo
python -X utf8 -m paperpipe status --json --run-dir output/demo
```

`run` 到第一个等待点即停。按 `next` 查看所需操作，依照 [派发流程](WORKFLOW.md#handoff) 完成深读、核查及技能登记，再执行 `python -X utf8 -m paperpipe resume --run-dir output/demo`。重做请另取运行编号，避免覆盖原有结果。

在根目录运行 `python -X utf8 -m unittest discover -s paperpipe/tests` 或 `python -X utf8 -m pytest -q` 检查执行器。

- **讲透一篇论文**：对 agent 说「帮我讲透这篇论文 <PDF/arXiv 链接>」→ 走 paper-xray。
- **做成讲解视频**：「把这篇论文做成讲解视频」→ paper-explain 全程，按意图路由
  （快速视频=路线 A · 定制=路线 C 默认 · 一键出片=`/paper-video`，路由表唯一事实源
  `paperpipe/registry/routes.yaml`）。
- **画模型/机制图**：「画个动画图讲清这篇论文的模型结构」→ `flowchart` / `dynamic-archify`。
- **学习笔记页**：「把这篇论文做成学霸笔记」→ `scholar-notes`。
- **自定义动画**：`remotion-studio/` 里 `npm install && npm run studio` 预览，成片由 paperpipe 在预览确认后渲染。
- **一键 B 站**：用 `paper-to-bilibili`（slides/video/bilibili 三模式）。

## 环境依赖

本地 TeX 深读使用 Python 3.11+。视觉工作流另需 Node.js 20.10+、uv，视频还需 FFmpeg 与 FFprobe。按需：MinerU（GPU，pdf-to-markdown 用）、
ffmpeg 与 edge-tts（paper-slides-to-video 用）、LaTeX（beamer 编译用）、Chrome/Chromium（anatomy 自检用，Remotion 已自带 headless shell）。
网络直连 raw.githubusercontent.com 不畅时，可用镜像前缀（如 `https://ghproxy.net/https://raw.githubusercontent.com/...`）加速补取。

## 引用的仓库

本项目引用的第三方引擎/技能上游/运行时依赖**不入本仓库**（体积与许可原因），
完整清单（上游地址·许可·恢复方式）见 **[docs/REFERENCED-REPOS.md](docs/REFERENCED-REPOS.md)**。
