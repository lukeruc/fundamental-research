---
name: fundamental-research
description: "A 股上市公司基本面研究引擎。输入一个股票代码,产出该公司完整的基本面研究报告——含零判断的结构化认知档案(T0-T3 阶段)与含判断的多角度分析 + 综合报告(T4-T5 阶段)。覆盖财务质量、治理与关联方、业务与竞争、合规与风险四个分析角度。触发场景:'分析一下 600519'、'研究贵州茅台的基本面'、'给我一份 XXX 的研究报告'、'这家公司基本面怎么样'、'做一次 XXX 的尽调'、'XXX 这家公司值得投资吗'、'基本面分析'。"
---

# 基本面研究引擎（Fundamental Research）

输入一个 A 股股票代码,产出该公司完整的基本面研究报告——事实层的结构化认知档案 + 判断层的多角度分析与综合报告。

## 核心理念

研究分两层:**事实层**(零判断)与**判断层**(显式标注)。

- T0-T3 阶段(采集与整理)**严禁任何评价性输出**
- T4 在 4 个分析角度内做**局部判断**(财务 / 治理 / 业务 / 合规)。**v0.7 起主 agent 亲自执行**(不再分派 analyst-agent 子 agent)
- T5 跨角度做**综合判断**

判断的两层都必须显式标注立场、引用事实依据、披露不确定性。详见 `references/workflow.md` 的纪律速查。

## 工作方式

全程 T0-T5 六阶段,主 agent(本 Claude Code 实例)统筹调度。**两层架构**(关键设计——绕开 Claude Code 子 agent 无 MCP 权限的限制):

- **抽取层**(seed-report-agent / bfs-investigator / identity-judge):读章节文本或网页 → 输出 **Markdown**(结构化事实陈述)。**不调 MCP 工具**,不做建模决策
- **建模层**(integration-analyst):读抽取层输出的 md → 按 `references/operations-md-template.md` 输出 **op Markdown**(不是 JSON,LLM 写 md 更稳)。**不调 MCP 工具**,只产 md

主 agent 通过 Bash 调用 `scripts/apply_section_md.py` 把 op md 批量写入图谱。**所有 MCP 调用集中在主 agent**——子 agent 无 MCP 权限,这是 Claude Code 的隔离设计。

**关键纪律**:

- **主 agent 只做调度与机械执行**(创建案件、分派子 agent、收 md、调 apply 脚本、决定 BFS 入队),不亲自解读信息、不下判断
- **子 agent 不调 MCP**:抽取层输出事实 md,建模层输出 op md,主 agent 统一入库
- **判断的唯一出口是 T4/T5**,T0-T3 严禁评价性输出
- **种子轮极简**:年报 + 财报两条主线,其他信息源降级到 BFS 阶段
- **BFS 纯净**:所有 entity 无差别入队,无优先级、无筛选、最多 3 轮
- **派生不属于本项目**:毛利率 / ROE / TTM / 同比等派生量被 metrics 词表 `derived_blocklist` 硬拒,属于 T4 分析动作。**调查中发现词表未覆盖的字段不要硬塞 gap**,优先用 extension 前缀(`accounting_policy_*` / `segment_*` 等)或 `custom_*` 命名(`custom_*` 自动 confidence=low + needs_review=True,留待主 agent 评审晋升)
- **不主动跑全流程**:种子轮 + 3 轮 BFS + T4 + T5 全程耗时 2-12 小时。**只在用户明确要求时启动,不要主动开跑**

## 文件索引

本技能拆分为以下文件,按需 Read:

| 文件(相对本 SKILL.md) | 何时读取 |
|---|---|
| `references/workflow.md` | 执行任何阶段前 Read,含 T0-T5 全部步骤、调度规则、产物路径 |
| `references/mcp-tools.md` | 主 agent 调 MCP 前速查,40 个工具的简短用途 |
| `references/operations-md-template.md` | integration-analyst 必读,op Markdown 格式严格约定 |
| `references/section-output-templates.md` | seed-report-agent / bfs-investigator 必读,11 章节的 md 模板 |
| `references/analysis-frameworks.md` | T4 主 agent 执行前 Read,4 个分析角度的关注范围 / 方法论 / 产出 schema |
| `agents/seed-report-agent.md` | T1 主线 A/B 抽取层分派前 Read |
| `agents/integration-analyst.md` | T1/T3 建模层分派前 Read |
| `agents/bfs-investigator.md` | T3 BFS 调查抽取层分派前 Read |
| `agents/identity-judge.md` | T2.2 / T3 轮末归并批量判定分派前 Read |
| `agents/report-synthesizer.md` | T5 报告生成分派前 Read |

## 快速启动

用户说"分析一下 XXX" / "做一次 XXX 的基本面研究" / "出一份 XXX 的研究报告"时:

1. 解析股票代码(如 `600519.SH`、`000001.SZ`),向用户确认目标公司与数据范围(年份、是否跑 BFS、是否出综合报告)
2. **必读** `references/workflow.md`,按 T0 启动
3. 读 `references/mcp-tools.md` 与 `agents/seed-report-agent.md` 进入 T1
4. 按 workflow 的步骤推进,**每完成一个阶段向用户汇报进度**(全流程数小时,阶段性同步避免黑盒)
5. 全程严守 T0-T3 零判断纪律,T4/T5 才解锁判断

## 子 agent 的分派方式

**重要**:本 skill 的 `agents/*.md` 是**定义文件**,不是注册的 agent 类型。分派时一律用 `Agent(subagent_type="general-purpose")`,把对应 `.md` 全文 Read 后放在 prompt 开头。

分派时**不要传 `isolation: "worktree"`**——案件目录不一定是 git 仓库,会报错。

## 外部依赖

- **MCP Server**:`investigation-graph`(包名 `investigation_graph`,通过项目级 `~/.claude.json` 配置的工具前缀调用,如 `mcp__investigation_graph__session_create`)
- **数据预处理工具**:`src/tools/`(项目级工具箱,与 skill 平级)
  - `year_report_splitter.py`——T1 主线 A/B 前置:把单份年报 TXT 切成 11 章节结构 JSON(对齐 data-model.md §9.1),金融业自动跳过
  - `financial_etl.py`(在 `scripts/` 下)——T1 主线 C:财报 ETL,见上
  - `merge_seed.py`(在 `scripts/` 下,v0.6)——T2.1 + T3 每轮末:三层证据强度规则化归并(强 USCI 直接 merge / 中 name+type+metadata merge+留痕 / 弱 仅 name 留 identity_edge)
- **数据源**:财务数据库 `/home/luke/projects/investment/data/fundamental/`;年报 TXT 由外部预处理模块提供(本项目消费,不实现获取);BFS 阶段的工商 / 司法 / 监管 / 新闻通过 WebSearch / WebFetch 直接消费
