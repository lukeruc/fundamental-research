# Operations Markdown 模板

> integration-analyst 输出格式:**结构化 Markdown**(不是 JSON)。apply_section_md.py 解析 md 后调用工具层 fn 入库。
>
> **设计理由**:LLM 写 Markdown 比 JSON 稳定得多(无需守引号/逗号/嵌套语法),且人能直接读、可调试。
>
> **替代**:本文件取代旧的 `operations-schema.md`(JSON 版本已废弃)。

---

## TL;DR(必读,v0.5.1 起)

### 标题格式:正确 vs 错误

✅ **正确**:`### op_type · type_or_metric · ref=xxx` 三级标题 + 字段列表
❌ **错误 A**:`### op-NNN: 描述`(序号 + 描述)
❌ **错误 B**:YAML 代码块(```yaml ... ```)

错误格式会让 apply_section_md.py 直接拒绝解析该文件,所有 op 全部不入库。

### 词表速查(不要造词)

**entity-types**(`vocabularies/entity-types.yaml`):
- 自然人股东/董监高 → `person`
- 上市公司 → `company_listed`
- 非上市企业/子公司/关联方 → `company_private`
- 银行/券商/基金/资管/信托/保险 → `financial_institution`
- 政府机关/国资委 → `government_entity`
- 地址 → `address`
- 产品 → `product` / 项目 → `project` / 行业节点 → `sector`

**relation-types**(`vocabularies/relation-types.yaml`):
- 股权控制 → `equity_control` / 任职 → `employment` / 供应 → `supply`
- **关联交易** → `related_party_transaction`(**不是 `related_party`**)
- 担保 → `guarantee` / 诉讼 → `litigation` / 业务关系 → `business_relation`

**gap-reasons**(严格枚举,不接受自由文本):
`not_found` / `access_denied` / `extract_failed` / `out_of_scope` / `unverified_identity` / `round_limit` / `partial` / `vocab_missing` / `scope_limited`

**禁用**:`fund` / `自然人` / `related_party` / `信息未披露` 等非词表值。

---

## 顶层结构

每份 md 对应**一个章节**或**一次 BFS 调查**的建模结果。文件命名 `<section>.md`,放在 `<案件目录>/intermediate/operations/`。

```markdown
---
section: shareholders
stock_code: 002714
fiscal_year: 2025
entity_id: <根公司 node_id>
source_chain_template:
  source_name: 002714_2025_牧原股份_2025年年度报告_2026-03-28.txt
  source_type: annual_report
  source_reliability: A
  info_credibility: "2"
  discovery_agent: integration-analyst
---

## operations

### node · company_private · 牧原集团 · ref=s1
- usci: 91411300719162088X
- aliases: 牧原实业集团
- metadata:
    - legal_representative: 秦英林
    - registered_address: 河南省南阳市

### edge · equity_control
- from: s1
- to: root
- stake_pct: 0.537
- shares_held: 2800000000
- stake_type: direct
- valid_from: 2025-12-31

### fact · revenue · 2025
- entity: root
- value: 15056000000
- unit: CNY
- scale: yuan
- params:
    - statement_type: consolidated

### event · announcement
- at: 2025-12-31
- disclosed_at: 2026-03-28
- primary_entity: root
- summary: 2025 年度分红方案
- params:
    - announcement_type: dividend
    - total_amount: 7000000000

### gap · not_found
- entity: root
- expected_field: shareholders.pledged_pct
- detail: 年报未披露前十大股东的质押比例明细

### uncertainty · extract_low_confidence
- target_type: fact
- target: fact_revenue_q1
- detail: 表格扫描质量差

### identity · multi_field_match
- node_a: <id 或 ref>
- node_b: <id 或 ref>
```

## 顶层字段约定

YAML frontmatter:

- `section`(必填):章节名或调查标识(`shareholders` / `bfs_round_1_entity_X` 等)
- `stock_code` / `fiscal_year`(可选)
- `entity_id`(必填):根公司 node_id,自动注册为 `root` ref,后续 op 可用 `to: root` / `entity: root` 引用
- `source_chain_template`(必填):本份 md 所有 op 自动继承的溯源模板,字段同 MCP 的 source_chain_entry

## `## operations` 章节

YAML frontmatter 之后,用 `## operations` 标记 op 列表开始。每个 op 是一个**三级标题**(`###`),格式:

```
### <op_type> · <type_or_metric> · <可选 标识> · <可选 ref=xxx>
```

- `<op_type>`:node / edge / fact / event / gap / uncertainty / identity(7 种,详见下文)
- `<type_or_metric>`:
  - node:entity-types 词表值(如 `company_private`)
  - edge:relation-types 词表值(如 `equity_control`)
  - fact:metrics 词表值。三层:
    - core 标准字段(`revenue / total_shares / dividend_total / auditor_opinion_type` 等 56 个,见 metrics.yaml)
    - extension 前缀(`accounting_policy_<topic> / segment_<dim> / kam_<topic> / subsidiary_stake_<ref> / guarantee_detail_<id> / litigation_detail_<id> / related_party_txn_<id> / contract_<id>`)— 前缀合规即接受
    - custom 前缀(`custom_<semantic_name>`)— 完全开放,但脚本自动 `confidence=low + params.needs_review=True`,留待主 agent 评审晋升
  - event:event-types 词表值(如 `announcement`)
  - gap:gap-reasons 词表值(如 `not_found`)
  - uncertainty:uncertainty-kinds 词表值(如 `extract_low_confidence`)
  - identity:match_basis(如 `multi_field_match`)
- `<可选 标识>`:人类可读的描述(如 `牧原集团`),脚本忽略,只用于可读性
- `<可选 ref=xxx>`:声明本 op 的 result_ref,后续 op 可引用

**示例**:

```markdown
### node · company_private · 牧原集团 · ref=s1
### edge · equity_control
### fact · revenue · 2025
### event · legal · 重大诉讼
### gap · not_found
### uncertainty · extract_low_confidence
### identity · usci_match
```

## op 字段约定

每个 op 标题下,用无序列表填字段,字段名固定。下面是 7 种 op 的字段表。

### `node` — 创建实体

```markdown
### node · <entity_type> · <描述> · ref=<result_ref>
- name: <名称>(必填)
- body: <自由文本描述,可选>
- usci: <统一社会信用代码,可选>
- aliases:
    - <别名1>
    - <别名2>
- metadata:
    - <key1>: <value1>
    - <key2>: <value2>
- confidence: high | medium | low
```

### `edge` — 创建关系

```markdown
### edge · <relation_type> · <可选描述>
- from: <node_id 或 ref>
- to: <node_id 或 ref>
- direction: directed | undirected
- body: <可选>
- valid_from: <YYYY-MM-DD 或 YYYY-MM-DDThh:mm:ss>
- valid_to: <YYYY-MM-DD 或 null>
- params:
    - <key1>: <value1>
    - stake_pct: 0.537
- confidence: high | medium | low
```

### `fact` — 写入事实

```markdown
### fact · <metric> · <可选 描述,如 period>
- entity: <node_id 或 ref>
- period: <如 2025 / 2025Q1 / 2025-12-31>(必填)
- value: <float 或 null>
- unit: <如 CNY / ratio>
- scale: <如 yuan / percent>
- as_reported_at: <YYYY-MM-DD ISO>
- params:
    - text: <文本型 metric 的内容,如审计意见原文>
    - items:
        - <列表项1>
        - <列表项2>
- confidence: high | medium | low
```

注:**派生指标**(`gross_margin`/`ROE`/`TTM`/同比/环比)被 metrics 词表 `derived_blocklist` 硬拒,不要写入。

**词表未覆盖的字段**优先级:
1. extension 前缀(语义匹配就用)
2. custom 前缀(`custom_<语义化名>`)—— 脚本自动强制 `confidence=low + params.needs_review=True`,主 agent 后期评审晋升
3. ❌ 不要 fallback 到 gap(只用于真"未披露")

### `event` — 创建事件

```markdown
### event · <event_type> · <可选 描述>
- at: <YYYY-MM-DD>(必填)
- disclosed_at: <YYYY-MM-DD>
- primary_entity: <node_id 或 ref>
- related:
    - <node_id 或 ref1>
    - <node_id 或 ref2>
- summary: <一句话描述>
- params:
    - announcement_type: dividend
    - total_amount: 7000000000
- confidence: high | medium | low
```

### `gap` — 标记缺口

```markdown
### gap · <reason> · <可选 描述>
- entity: <node_id 或 ref 或 null(全局缺口)>
- expected_field: <应有但缺失的字段名>(必填)
- detail: <说明>
- severity: high | medium | low
```

`reason` 必须在 gap-reasons 词表内(`not_found / access_denied / extract_failed / out_of_scope / unverified_identity / round_limit`)。

### `uncertainty` — 标记不确定性

```markdown
### uncertainty · <kind> · <可选 描述>
- target_type: node | edge | fact | event
- target: <node_id 或 ref>
- detail: <说明>
- severity: <0.0-1.0 浮点>
```

`kind` 必须在 uncertainty-kinds 词表内(`conflicting / unverified / inferred / identity_suspect / extract_low_confidence`)。

### `identity` — 标记疑似同一

```markdown
### identity · <match_basis> · <可选 描述>
- node_a: <node_id 或 ref>
- node_b: <node_id 或 ref>
```

由 bfs-investigator + identity-judge 触发。

## Ref 引用系统

- 在 op 标题末尾用 `ref=<name>` 声明 result_ref,该 op 创建的 node/edge/fact/event id 自动注册到 `<name>`
- 后续 op 的 `from / to / entity / primary_entity / target / node_a / node_b` 字段可以用 `<name>` 引用(脚本解析时换成真实 id)
- `root` 是特殊 ref,自动绑定到 frontmatter 的 `entity_id`(根公司)
- 引用未声明的 ref → 该 op 失败,记 `unresolved_ref` 错误,继续后续 op

## source_chain 自动注入

每个 op 不需要单独写 source_chain——脚本执行时**自动用 frontmatter 的 `source_chain_template` 构造 source_chain_entry** 传入。

只有 `node / edge / fact / event` 4 种 op 接受 source_chain_entry;`gap / uncertainty / identity` 不接受,脚本会跳过注入。

子 agent 不需要在 op 内重复 source_chain 字段。

## 正确/错误对比

### ✘ 错误:op 字段放顶层(扁平结构)

```markdown
### operations

fact_upsert:
  metric: revenue
  entity_id: root
  period: 2025
  value: 15056000000
```

这是把 YAML 当 JSON 用,违反"三级标题 + 字段列表"约定。

### ✓ 正确:三级标题 + 字段列表

```markdown
## operations

### fact · revenue · 2025
- entity: root
- value: 15056000000
- unit: CNY
```

### ✘ 错误:用 JSON 嵌套结构

```markdown
## operations

- op: fact_upsert
  args:
    metric: revenue
    entity_id: root
    value: 1e10
```

JSON 嵌套已经在旧版废弃,改用三级标题扁平结构。

### ✓ 正确:三级标题扁平

```markdown
## operations

### fact · revenue
- entity: root
- period: 2025
- value: 1e10
```

## 自检清单(integration-analyst 输出前必查)

1. ✓ frontmatter 含 `section` / `entity_id` / `source_chain_template`
2. ✓ `source_chain_template.source_name` 不是 unknown
3. ✓ 所有 op 在 `## operations` 之后
4. ✓ 每个 op 用 `### op_type · type_or_metric · ...` 三级标题开头
5. ✓ `from / to / entity / primary_entity / target / node_a / node_b` 用 ref 时,确认 ref 已在前序 op 声明(或 = `root`)
6. ✓ `metric` 在 metrics.yaml 三层词表内(core 精确 / extension 前缀 / custom 前缀),非派生量(派生量在 derived_blocklist 被拒)
7. ✓ `entity_type / relation_type / event_type / reason / kind` 在各自词表内
8. ✓ `value` 是数字或 null(文本 metric 用 `params.text`)
9. ✓ `period` 格式合法:`YYYY` / `YYYYQn` / `YYYYHn` / `YYYY-MM-DD`

自检失败时**自己重写**,不要输出错误格式期望脚本兜底。

## 反模式

1. ✘ JSON 嵌套结构 — 已废弃
2. ✘ 字段名用 snake_case 长名(`source_chain_entry` / `entity_id`)— 用简短别名(`entity / from / to`)
3. ✘ op 标题不带 `·` 分隔符 — 解析失败
4. ✘ 缺 `## operations` 章节 — 解析失败
5. ✘ 把 `params` 写成扁平字段而不是嵌套列表 — `params` 必须是 `### key: value` 子列表
6. ✘ 把同一 op 的字段拆到多个标题下 — 一个 op 一个三级标题

## 解析规则速查(脚本约定)

- frontmatter 用 YAML 解析(支持嵌套 dict / list)
- `## operations` 之后才解析 op
- 每个 `### XXX` 开启新 op,直到下一个 `###` 或文件末尾
- op 标题第一段是 op 类型(`node/edge/fact/event/gap/uncertainty/identity`)
- 第二段是 type/metric/reason/kind/match_basis(传给工具的 `type` / `metric` 等参数)
- 标题里的 `ref=XXX` 提取为 result_ref
- 字段列表:`- key: value` 顶层字段;`- key:` 后跟缩进列表为嵌套;嵌套子项再下一级
- `from / to / entity / primary_entity / target / node_a / node_b` 字段值若在 refs 字典中,解析为真实 id;否则原值透传
