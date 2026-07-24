# 工作流(T0-T5)

> 本文件是主 agent 的执行手册。每个阶段的"执行者 / 输入 / 动作 / 产物"按以下模板组织。配合 `mcp-tools.md`(图谱工具速查)与各 `agents/*.md`(子 agent 定义)使用。

## 纪律速查(贯穿全程)

1. **T0-T3 零判断**:所有子 agent 在采集与整理阶段严禁评价性输出
2. **判断分两层**:T4 局部判断(角度内) / T5 综合判断(跨角度)
3. **溯源强制**:无 `source_chain_entry` 的对象拒绝写入
4. **种子轮极简**:年报 + 财报两条主线
5. **BFS 纯净**:无筛选、无优先级、3 轮上限
6. **缺口显式化**:所有"应该有但没有"通过 `gap_create` 显式记录
7. **审计红旗单向使用**:意见异常是强信号,意见正常不构成无风险背书
8. **派生不属于种子轮**:派生指标(毛利率 / ROE / TTM / 同比)属于 T4 分析动作

## 调度规则(主 agent 必读)

- **主 agent 不亲自解读信息、不下判断**:只做调度、收新实体清单、决定是否入队、机械执行归并
- **子 agent 分派方式**:本 skill 的 `agents/*.md` 不是注册类型。一律用 `Agent(subagent_type="general-purpose")`,prompt 开头放对应 `.md` 全文(先 Read 再注入)
- **不传 `isolation: "worktree"`**:案件目录可能不是 git 仓库
- **不主动跑全流程**:用户明确要求时才启动,完成后向用户同步
- **每完成一个阶段向用户汇报**:全流程 2-12 小时,黑盒不可接受

## 案件目录结构

```
{timestamp}-{company_name}/
  case.db                              # SQLite 数据库
  intermediate/
    bfs_log.jsonl                      # BFS 调度日志(主 agent 写)
  reports/
    analyses/
      financial_quality.md             # T4 角度 1 产出
      governance_related_party.md      # T4 角度 2 产出
      business_competition.md          # T4 角度 3 产出
      compliance_risk.md               # T4 角度 4 产出
    research_report.md                 # T5 最终报告
  case.meta.json                       # 案件元信息
```

## T0 · 案件初始化

**执行者**:主 agent

**输入**:股票代码(如 `600519.SH`)、用户配置(可选:年份范围、是否跑 BFS、是否出综合报告)

**动作**:

1. 解析股票代码 → 公司名(通过财务数据库的 `income` parquet 或用户告知)
2. 调 `mcp__investigation_graph__session_create(workspace_path=<工作区>, name=<公司名>, goal=<研究目标>)` → 得到 `case_path`
3. 调 `mcp__investigation_graph__node_create(type="company_listed", name=<公司名>, usci=..., aliases=[<股票代码>], metadata={sw_l1, listing_date, ...}, source_chain_entry={source_name: "年报/数据库"})` 写根实体
4. 写 `case.meta.json`:`{case_id, created_at, stock_code, company_name, status: "t0_init", config: {depth_limit, concurrency, annual_report_years}}`

**产物**:案件目录、初始图谱(1 个根实体)、`case.meta.json`

**耗时**:秒级

**下一阶段**:T1

---

## T1 · 种子轮(三线并行)

**执行者**:3 条主线并行

- 主线 A、B:年报处理**两步流水线**(seed-report-agent 抽取 → integration-analyst 建模 → apply 脚本入库)
- 主线 C:`scripts/financial_etl.py`(主 agent 通过 Bash 调用)

**前置**:

- 财务数据库已备齐(`data/fundamental/{income,balance,cashflow}/`)
- **年报 TXT 已切分为章节 JSON**——主 agent 先调 `src/tools/year_report_splitter.py` 把单 TXT 切成 11 章节结构(对齐 data-model.md §9.1):

  ```bash
  conda run -n invest python src/tools/year_report_splitter.py \
      --input <单份 TXT 路径> \
      --output-root <案件目录>/year-report-split
  ```

  输出:`{output_root}/{stock_code}/{year}.json`,含 `sections.{11 个章节键}`。
  金融业年报自动跳过(返回 `skipped=true`),主 agent 调 `gap_create(reason="out_of_scope")` 记录缺口。

### 主线 A:最新一期年报完整处理(两步流水线)

**输入**:股票代码、最新年份、已切分的章节 JSON 路径、根实体 entity_id

#### 步骤 A1:章节抽取(可 11 章节并行)

对每个章节,主 agent 分派一个 seed-report-agent Task:

1. Read `agents/seed-report-agent.md` + `references/section-output-templates.md` 的对应章节模板
2. `Agent(subagent_type="general-purpose")`,prompt 注入:
   - agent 定义全文
   - 章节模板片段
   - `annual_report_json_path`
   - `sections`(本次抽取的章节列表,建议单次 1 章节避免上下文过大)
   - `output_dir`(`<案件目录>/intermediate/sections/<stock_code>_<year>/`)
3. agent 输出 `<output_dir>/<section>.md`(按模板填字段)
4. agent 返回简短摘要:`{status, sections_processed, output_files, field_fill_stats}`

可并发分派 8-10 路(大章节独立,小章节合并),瓶颈为最慢的章节(accounting_policies / financial_notes 通常 30-50K 字符)。

#### 步骤 A2:章节建模(可 11 章节并行)

对每个章节的 md,主 agent 分派一个 integration-analyst Task:

1. Read `agents/integration-analyst.md` + `references/operations-md-template.md`
2. `Agent(subagent_type="general-purpose")`,prompt 注入:
   - agent 定义全文
   - 模板全文
   - `input_files`([`<output_dir>/<section>.md`])
   - `entity_id`(根实体)
   - `output_path`(`<案件目录>/intermediate/operations/<section>.md`)
3. agent 输出 `<section>.md`(op 列表,严格守模板 + 词表)
4. agent 返回简短摘要:`{status, output_path, op_count, preview, vocab_warnings}`

#### 步骤 A3:批量入库

主 agent 调 `apply_section_md.py` 把所有章节 op md 一次性写入图谱:

```bash
conda run -n invest python src/skill/fundamental-research/scripts/apply_section_md.py \
    --case-path <案件目录> \
    --input <案件目录>/intermediate/operations/
```

脚本自动按 op 顺序执行、维护 ref 字典、注入 source_chain、词表校验,失败的 op 收集到 summary。

**关键约束**:

- 抽取 agent 不做评价、不做派生、不决定 metric
- 建模 agent 不调 MCP,只产 op md
- 顶层科目(revenue / net_profit / ...)不在此入库——由主线 C 搬运
- 附注明细(账龄、构成、计提比例)在主线 A 入库

### 主线 B:近 5 年年报审计章节处理

对每年年报的 `audit_report` 章节重复主线 A 流程,5 年 × 1 章节 = 5 路(可并行)。

**核心纪律**:

- **只抽取每年的 raw 审计信息,不做跨年派生**
- "意见是否恶化""KAM 是否新增 / 消失"等跨年比对属于 T4

### 主线 C:财报 ETL 脚本

**输入**:股票代码、entity_id(根实体)、案件路径、年份范围

**分派**:`Bash`:

```bash
conda run -n invest python src/skill/fundamental-research/scripts/financial_etl.py \
    --stock-code 600519.SH \
    --entity-id <根实体 node_id> \
    --case-path <案件路径> \
    --years 2014-2026
```

**关键纪律**:

- 纯 pandas 搬运,**零 LLM 调用**
- 不做派生、不做异常标注

**产物**:5-10 年三表时序原始字段入库

### 三线并行

主线 A、B、C 完全独立,可并行启动。瓶颈在主线 A(年报抽取 + 建模,15-30 分钟)。

**状态推进**:`case.meta.json.status = "t1_seed"`

**下一阶段**:T2

---

## T2 · 种子轮合并与 BFS 初始化(v0.6 分布式归并)

**执行者**:主 agent + 规则化脚本 + identity-judge agent

**v0.6 变更**:归并从"主 agent 自由发挥"改为"三层证据强度规则化 + 三阶段执行"。详见 `implementation.md` §十二。

### T2.1 规则化归并(主 agent 调脚本)

主 agent 通过 Bash 调用规则化归并脚本,实现三层证据强度的 deterministic 匹配:

```bash
conda run -n invest python src/skill/fundamental-research/scripts/merge_seed.py \
    --case-path <case_path> \
    --scope all
```

脚本内部三层规则(详见 `implementation.md` §12.2):

- **强证据**:USCI 一致 → `node_merge(reason="usci_match", evidence_signals=[...])`
- **中证据**:同公司 + 同名 + 同 type ∈ {company_private, company_listed, person} + 至少 1 项 metadata 重叠 → `node_merge(reason="name_plus_metadata_match")`
- **弱证据**:仅同名 / 金融产品同名 / 不同 type / 跨根公司 → `identity_edge_create(match_basis="name_only")`

**主 agent 不做判断**,只 Bash 执行 + 读脚本输出 JSON 看匹配数。

**可选 dry-run**(评审模式):

```bash
conda run -n invest python src/skill/fundamental-research/scripts/merge_seed.py \
    --case-path <case_path> --dry-run
```

### T2.2 identity-judge agent 批量处理弱证据

主 agent 完成 T2.1 后,把脚本产出的 weak identity_edge 列表(连同两端 node snapshot)打包,**一次性 Task → identity-judge agent (mode=batch)**。

agent 输出 `decisions` 列表(confirmed / rejected / insufficient_evidence),主 agent 机械执行:

```python
for d in decisions:
    if d["verdict"] == "confirmed":
        node_merge(node_ids=[a, b], reason="identity_judge_confirmed",
                   identity_edge_id=d["identity_edge_id"],
                   evidence_signals=d["evidence_signals"])
    elif d["verdict"] == "rejected":
        identity_edge_update(identity_edge_id=d["identity_edge_id"],
                             verification_status="rejected")
    # insufficient_evidence:保留 unverified
```

详见 `agents/identity-judge.md` 批量模式。

### 关联校验

跨主线交叉校验一致性(年报 vs 财务数据库):

- 年报前十大股东 vs 财务数据库股权结构
- 年报分红方案 vs 财务数据库分红支付现金流
- 年报披露的股本 vs 财务数据库 cap_stk

**不一致处理**:调 `mcp__investigation_graph__uncertainty_create(kind="conflicting", target_type="fact", target_id=..., detail=..., severity=...)`,不自动消解。

### BFS 队列初始化

```sql
SELECT id FROM nodes WHERE id != <seed_node_id> AND canonical_id IS NULL
```

对每个 entity 调 `mcp__investigation_graph__bfs_enqueue(node_id=..., round=1, parent_node_id=<seed>, parent_edge_id=None)`。

**关键纪律**(v0.6 修订):
- 所有"未被归并吸收的"entities 入队,**无一例外、无优先级、无筛选**
- **被 `node_merge` 吸收的 node(canonical_id 非空)不入队**——`bfs_enqueue` 工具层会自动重定向到主节点并 warning,避免浪费 BFS 调用

**状态推进**:`case.meta.json.status = "t2_merge"`

**下一阶段**:T3

---

## T3 · BFS 循环(最多 3 轮,v0.6 每轮末归并)

**执行者**:主 agent(调度) + BFS 调查 agent(抽取层) + 归并裁判 agent(抽取层) + integration-analyst(建模层)

**架构说明**:BFS 与 T1 主线 A 同样采用两步流水线——抽取层(bfs-investigator)输出事实 md → integration-analyst 转 op md → 主 agent 调 apply_section_md 入库。

**v0.6 变更**:每轮 BFS 末加 §T3 主循环步骤 5(轮末归并),与 T2.1/T2.2 同一规则。

### 主循环

```
for round in 1..depth_limit (默认 3):
    log("第 {round} 轮开始")

    batch = bfs_next(round=round, limit=10)
    while batch:
        # 步骤 1:抽取层并行(每个 entity 一个 bfs-investigator Task,最多 10 路并发)
        bfs_md_paths = []
        for entity in batch:
            Read agents/bfs-investigator.md
            Agent(subagent_type="general-purpose"):
                prompt = agent 定义全文 + entity_id + entity_context + output_path
                output_path = <案件目录>/intermediate/bfs/<round>/<entity_id>.md
            bfs_md_paths.append(output_path)

        # 步骤 2:建模层并行(每份 md 一个 integration-analyst Task)
        bfs_op_paths = []
        for md_path in bfs_md_paths:
            Read agents/integration-analyst.md
            Agent(subagent_type="general-purpose"):
                prompt = agent 定义全文 + op md 模板 + input_files=[md_path]
                         + 案件已有图谱 snapshot(供建模时去重)
                output_path = <案件目录>/intermediate/bfs/<round>/<entity_id>.md
            bfs_op_paths.append(output_path)

        # 步骤 3:主 agent 批量入库
        Bash:
            apply_section_md.py --case-path <案件> --input <案件>/intermediate/bfs/<round>/

        # 步骤 4:主 agent 收集本轮新发现的 entity(从 bfs-investigator 返回摘要 + op md preview 提取)
        new_entities = []
        for each bfs_task_result:
            new_entities.extend(result.new_entities_discovered)
        new_entities_unique = dedup(new_entities)
        for ne in new_entities_unique:
            bfs_enqueue(node_id=ne.id, round=round+1, parent_node_id=current_entity)

        # 步骤 5 (v0.6):轮末归并(分布式归并)
        # 与 T2.1/T2.2 同一规则,只是 scope 限定为"本轮新增 nodes"
        Bash:
            merge_seed.py --case-path <case> --scope round_new --round <round>
        # 脚本完成 strong + mid 规则化归并 + 写 weak identity_edge
        
        # 把脚本产出的 weak identity_edge 列表打包,一次性 Task → identity-judge (mode=batch)
        weak_edges = read_from_merge_seed_output()
        if weak_edges:
            Read agents/identity-judge.md
            Agent(subagent_type="general-purpose"):
                prompt = agent 定义全文 + mode=batch + unverified_edges + 两端 snapshot
                output = decisions 列表 (confirmed/rejected/insufficient_evidence)
            # 主 agent 机械执行 decisions
            for d in decisions:
                if d.verdict == "confirmed":
                    node_merge(node_ids=[a, b], reason="identity_judge_confirmed",
                               identity_edge_id=d.identity_edge_id,
                               evidence_signals=d.evidence_signals)
                elif d.verdict == "rejected":
                    identity_edge_update(identity_edge_id=d.identity_edge_id,
                                         verification_status="rejected")

        # 步骤 6:本轮完成
        bfs_mark_done(node_id=...) for each completed entity
        batch = bfs_next(round=round, limit=10)

    if 本轮无新发现: break
```

### BFS 调查抽取 agent 分派

Read `agents/bfs-investigator.md` → `Agent(subagent_type="general-purpose")`,prompt 注入 agent 定义 + `entity_id` + 轻量上下文(name / type / usci / 与原公司的关系) + `output_path`。agent 输出 md + 返回摘要(含 new_entities_discovered / potential_identity_merges)。

### 轮末归并(v0.6 替换原"归并裁判 agent 触发")

**原 v0.5 做法**(已废弃):扫描 bfs md 的"疑似同一实体"小节,逐对 Task → identity-judge 单对模式。

**v0.6 新做法**:每轮 BFS 末跑 `merge_seed.py`(脚本三层规则化)+ 一次 identity-judge 批量模式。

理由:
- BFS 调查 agent 写入新实体时可能撞已有,需要在轮末批量处理而非逐对
- merge_seed.py 是 deterministic 规则,strong+mid 不需要 agent 判断
- 仅 weak 走 identity-judge 批量,降低 agent 启动开销

### 收敛条件

任一满足即停:

1. 3 轮跑完(达到 depth_limit)
2. 某轮无新发现(visited 不增长)
3. 用户主动停止

### 中断恢复

`bfs_queue` 表持久化,任何时刻中断,重启后从 `status='pending'` 继续。已 `processing` 但未完成的(异常退出留下)调 `bfs_reset_round(round=...)` 重置为 pending。

### 资源预算兜底

- 单 entity 采集超时:5 分钟
- 单轮总时长:2 小时
- 总时长:6 小时

超限触发优雅停止(完成当前任务后冻结)。

**状态推进**:`case.meta.json.status = "t3_bfs"`

**下一阶段**:T4

---

## T4 · 多角度分析(v0.7 主 agent 亲自执行)

**执行者**:主 agent(不再分派子 agent)

> **v0.7 变更**:从"分派 4 个 analyst-agent 子 agent"改为"主 agent 自己按 4 角度串行写 4 份 md"。理由:子 agent 并发收益有限(md 往返吃掉大半),且子 agent 失去 T1-T3 上下文反而损失判断质量;T4 数据来自结构化图谱,单 agent 完全装得下。详见 `docs/test-issues.md` 问题 12。

### 定位

T4 基于 T3 完成的图谱,**按 4 个分析角度分别做深度整理与局部判断**。产物是 **4 份独立的 Markdown 文档**,写入 `reports/analyses/`。

### Step 1:上下文清理

进入 T4 前,主 agent 主动整理上下文:

- **保留**:案件路径、根 entity_id、关键事实清单、归并历史、uncertainty 标记
- **压缩**:T1-T3 章节抽取日志、错误诊断、BFS 调查细节(摘要形式)
- **丢弃**:agent 分派日志、单条 op 执行结果、中间 md 路径

理由:避免 T1-T3 噪音污染 T4 判断,降低上下文压力。

### Step 2:按 4 角度串行分析

读 `references/analysis-frameworks.md`,按以下顺序逐个角度分析。

| 角度 | 主要 MCP 工具 | 产出文件 |
|---|---|---|
| `financial_quality`(财务质量) | `fact_series`(revenue/net_profit/...)/ `event_list`(分红) | `reports/analyses/financial_quality.md` |
| `governance_related_party`(治理与关联方) | `edges_from_node`(equity_control/employment) / `event_list`(担保/诉讼) | `governance_related_party.md` |
| `business_competition`(业务与竞争) | `fact_series`(segment_*/custom_*)/ 读 BFS 调查 md | `business_competition.md` |
| `compliance_risk`(合规与风险) | `event_list`(legal/regulatory) / `gap_list` / `uncertainty_list` | `compliance_risk.md` |

每份 md 严格按 framework 的"产出 schema":
- **事实陈述**:可追溯到图谱对象(用 `[node_id|fact_id|event_id]` 引用)
- **局部判断**:用 `> **【判断】** ...` 形式显式标注,附依据与缺口
- **派生计算**:T4 允许派生(毛利率/ROE/同比/集中度等),**只在 md 中表达,不入图谱**(派生量被 metrics 词表 derived_blocklist 拒)
- **信息缺口**:列在文档末尾

### Step 3:状态推进

4 份 md 写完后,调 `session_update(status="t4_analyses")`。

**关键纪律**:
- T4 是**局部判断层**(角度内),不做跨角度综合(综合留给 T5)
- 风险信号分析**只陈列事实**,不下"风险高"的综合结论
- 所有事实陈述可追溯到图谱对象
- 信息缺口显式列出(后续主 agent 读 md 后统一 `gap_create` 入库)

**下一阶段**:T5

---

## T5 · 报告生成

**执行者**:报告生成 agent

### 定位

T5 基于 T4 的 4 份角度分析,做**跨角度的综合判断**。报告生成 agent **不直接读图谱**——它读 T4 的产出。

### 分派方式

Read `agents/report-synthesizer.md` → `Agent(subagent_type="general-purpose")`,prompt 注入 agent 定义 + 案件路径(含 T4 产出的 4 份文档)。

### 综合判断的边界

- 跨角度矛盾调和(如财务质量优秀 vs 治理风险高)
- 全局评价(投资价值、风险等级)
- 必须显式区分:**事实陈述** / **局部判断**(来自 T4) / **综合判断**(T5 新产生)

### 报告结构

```markdown
# {公司名} · 研究报告

## 一、公司概览          ← 事实
## 二、财务质量评价       ← 引用 T4 角度 1,加综合判断
## 三、治理与关联方评价   ← 引用 T4 角度 2,加综合判断
## 四、业务与竞争评价     ← 引用 T4 角度 3,加综合判断
## 五、合规与风险评价     ← 引用 T4 角度 4,加综合判断
## 六、综合判断           ← 跨角度的全局评价
## 七、信息缺口与不确定性 ← 缺口披露
## 八、信息源索引         ← 完整溯源
```

### 判断的格式约定

```markdown
> **【综合判断】** 公司具备定价权较强的护城河,但治理复杂度上升带来隐忧。
>
> **依据**:
> - [T4 财务质量]:毛利率 91% 近 5 年稳定,ROE 30%
> - [T4 治理]:近 3 年关联交易金额增长 200%
> - [T4 业务]:客户集中度低
> - [T4 合规]:无重大监管问询
>
> **缺口**:竞争对手的毛利率数据未充分采集
```

**状态推进**:`case.meta.json.status = "completed"`

**交付物**:`reports/research_report.md`

---

## 性能预算(粗估)

| 阶段 | 耗时 |
|---|---|
| T0 案件初始化 | 秒级 |
| T1 种子轮(瓶颈在主线 A 年报处理) | 10-20 分钟 |
| T3 BFS(典型公司) | 1.5-5 小时 |
| T4 多角度分析(4 角度并行) | 15-30 分钟 |
| T5 报告生成 | 5-15 分钟 |
| **典型公司总耗时** | **2-6 小时** |
| **复杂公司总耗时** | **6-12 小时** |

## 错误处理与降级

| 场景 | 处理 |
|---|---|
| 年报章节抽取失败 | `gap_create(reason="extract_failed")`,其他章节继续 |
| 财务数据库字段缺失 | `gap_create(reason="not_found")`,其他字段继续 |
| BFS WebFetch 失败 | `gap_create(reason="access_denied")`,不阻塞该 entity 其他源采集 |
| agent 找不到信息 | `gap_create(reason="not_found")`,不算错误 |
| agent 抽取置信度低 | `uncertainty_create(kind="extract_low_confidence")`,仍入库但标记 |
| 同名不同人(无法判定) | 保守新建 + `identity_edge_create` 疑似标记 |
| 多源 fact 值不同 | 多版本并列存储 + `uncertainty_create(kind="conflicting")` |
| 种子轮某主线失败 | 其他主线继续,失败部分进 gaps |
| BFS 某 entity 超时 | `bfs_mark_failed`,retry_count++,3 次后转 failed |

**严禁自动消解矛盾**——T4 / T5 在分析中显式选择权威值或披露矛盾。
