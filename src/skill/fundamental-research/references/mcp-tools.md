# MCP 工具速查

> 全部 40 个 MCP 工具(`mcp__investigation_graph__*` 前缀)的简短用途与典型调用场景。完整签名见 `src/mcp-server/investigation_graph/tools/*.py` 的 docstring。
>
> **scope 说明**(v0.7 起):
> - **T0-T3 阶段**:工具调用集中在主 agent(通过 `apply_section_md.py` 批量入库),子 agent(seeds/bfs/integration/identity-judge)不直接调 MCP
> - **T4 阶段(v0.7 简化)**:**主 agent 直接调本文件列出的工具**(fact_series / edges_from_node / event_list / gap_list / uncertainty_list 等),不再分派 analyst-agent 子 agent
> - **T5 阶段**:报告生成 agent 不调 MCP,主 agent Read T4 4 份 md 后可选调 MCP 补充跨角度数据
>
> 通用约定:
> - 所有图谱工具默认作用于**当前活跃案件**(`session_create` / `session_open` 设定)
> - 凡创建对象均接受可选 `source_chain_entry`(溯源链),**无溯源拒绝写入**(种子轮 discipline)
> - type / metric / event_type / relation_type 必须在词表内(vocabularies/*.yaml),否则返回 `invalid_type` / `invalid_metric`
> - period 格式:`2024`(年报) / `2024Q1` / `2024H1` / `2024Q3` / `YYYY-MM-DD`

---

## sessions(3)——案件会话

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `session_create(workspace_path, name, goal, depth_limit)` | 创建新案件目录 + case.db | T0 启动 |
| `session_open(case_path)` | 打开已有案件,切换活跃 | 中断恢复、CLI 调 ETL 前开 |
| `session_get` | 查当前活跃案件状态 | 调试 |

---

## nodes(5)——实体

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `node_create(type, name, body, usci, aliases, metadata, confidence, source_chain_entry)` | 新建实体 | 年报股东 / 子公司 / 董监高 |
| `node_get(node_id)` | 读实体 + 关联边 + 源链 | T4 分析、agent 调查前看上下文 |
| `node_update(node_id, ...)` | 增量更新 body / usci / aliases / metadata / exploration_status / anomaly_flags | BFS 后补全字段 |
| `node_search(type, name_pattern, usci, limit)` | 搜索实体(支持 usci 精确匹配) | 跨主线归并前查重 |
| `node_list_gaps(type)` | 列出 exploration_status 非终态的实体 | BFS 队列进度查看 |

实体类型词表:`company_listed / company_private / person / address / product / project / sector`。

---

## edges(4)——关系

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `edge_create(source_id, target_id, type, direction, body, params, valid_from, valid_to, confidence, source_chain_entry)` | 新建关系(自动去重 + 无向边规范化) | 股权 / 任职 / 关联交易 / 担保 / 诉讼 |
| `edge_get(edge_id)` | 读关系 + 源链 | T4 关联交易明细 |
| `edge_update(edge_id, ...)` | 更新 body / params / valid_from/to / verification_status / anomaly_flags | T4 后补 certainty |
| `edges_from_node(node_id, edge_type, direction, as_of)` | 查某节点的边,支持 `as_of` 时态过滤 | 历史股东结构、当前在职 |

关系类型词表:`equity_control / employment / related_party_transaction / guarantee / litigation / supply / business_relation / identity`。

---

## facts(3)——时序事实

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `fact_upsert(entity_id, metric, period, value, unit, scale, params, as_reported_at, confidence, source_chain_entry)` | UPSERT 一条事实(metric 必须在词表,派生指标被拒) | 财报 ETL、年报顶层科目 |
| `fact_get(entity_id, metric, period)` | 读单条事实 | T4 单点查证 |
| `fact_series(entity_id, metric, from_period, to_period)` | 时序查询(period 字典序排序) | T4 多年趋势 |

metric 词表(metrics.yaml)只收**原始字段**;派生量(毛利率 / ROE / TTM / 同比)由 T4 自行计算,**不入库**。

---

## events(4)——独立事件

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `event_create(at, type, primary_entity_id, related_ids, summary, params, disclosed_at, confidence, source_chain_entry)` | 新建事件 | 监管问询 / 并购 / 处罚 / 业绩披露 / 股权质押变动 |
| `event_get(event_id)` | 读单条事件 | T4 风险点溯源 |
| `event_list(entity_id, type, from_at, to_at, limit)` | 列出事件(entity 既匹配 primary 也匹配 related_ids) | T4 三年问询函清单 |
| `event_timeline(entity_id, from_at, to_at)` | 多类型混合时间轴(at 升序) | T4 公司大事记 |

事件类型词表:`announcement / regulatory_query / earnings / m_and_a / policy / legal / management_change / pledge_change`。

---

## identity / merge(4)——归并

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `identity_edge_create(node_a_id, node_b_id, match_basis)` | 标记两个实体疑似同一(soft merge) | 弱证据归并留给 T3 |
| `identity_edge_update(identity_edge_id, evidence_entry, verification_status)` | 加证据 + 更新状态 | T3 归并裁判后 |
| `node_merge(node_ids, reason)` | 硬归并(吸收实体 canonical_id 指向主) | 强证据(USCI 匹配)归并 |
| `node_unmerge(node_id, merge_event_index)` | 撤销最近一次归并的 canonical_id 标记 | 误归并回滚 |

---

## graph(3)——图查询

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `graph_snapshot` | 全图摘要(node/edge 计数、按 type/status 分布、top 中心节点) | T4 入口看图规模 |
| `graph_path(source_node_id, target_node_id, max_depth)` | BFS 最短路径 | 实控人穿透路径 |
| `graph_neighbors(node_id, depth)` | 指定深度内的邻居 | 关联方网络 |

---

## reports(1)——节点摘要

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `report_summary(node_id)` | 以某节点为中心聚合关系 / 来源 / 异常 / 缺口 | T4 角度分析起点 |

---

## gaps(3)——缺口

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `gap_create(entity_id, expected_field, reason, detail, severity)` | 显式记录"应该有但没有"(reason 在词表内) | 年报章节缺失、WebFetch 拒访 |
| `gap_list(entity_id, reason)` | 列出缺口 | T4 信息缺口披露 |
| `gap_update(gap_id, detail, severity, reason)` | 增量更新 | 严重度升级 |

reason 词表:`not_found / access_denied / extract_failed / out_of_scope / unverified_identity / round_limit`。

---

## uncertainty(3)——不确定性

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `uncertainty_create(kind, target_type, target_id, detail, severity)` | 标记图谱对象的"互相矛盾 / 单源未验证 / 推理得出 / 身份可疑 / 抽取低置信" | 多源营收冲突、归并裁判无法判定 |
| `uncertainty_list(target_type, target_id)` | 列出某对象的所有不确定性记录 | T4 不确定性披露 |
| `uncertainty_by_kind(kind)` | 按 kind 全局聚合 | 看 conflicting 总览 |

kind 词表:`conflicting / unverified / inferred / identity_suspect / extract_low_confidence`。severity 是 0-1 浮点。

---

## bfs(7)——BFS 调度

| 工具 | 用途 | 典型场景 |
|---|---|---|
| `bfs_enqueue(node_id, round, parent_node_id, parent_edge_id)` | 入队(同 node+round 去重) | T2 初始化、T3 收新实体 |
| `bfs_next(round, limit)` | 取 pending 并事务内置 processing | T3 主循环 |
| `bfs_mark_processing(ids)` | 显式批量置 processing(一般不用,`bfs_next` 自动) | 异常恢复 |
| `bfs_mark_done(node_id)` | 标记完成(同时推进 nodes.exploration_status='explored') | T3 单 entity 完成 |
| `bfs_mark_failed(node_id, reason)` | 标记失败,retry_count++,3 次后转 failed | T3 agent 超时 |
| `bfs_progress` | (round, status) 分组计数 | 阶段进度汇报 |
| `bfs_reset_round(round)` | 异常恢复:把某轮 processing 全部回 pending | 重启时清理 |

BFS 状态机:`pending → processing → done / failed / skipped`。

---

## 常见陷阱

1. **`source_chain_entry` 字段**:不是字符串,是 dict。最小可用:`{"source_name": "..."}`
2. **period 排序**:`2023` 排在 `2023H1` 之前(字典序),按需调整 ORDER 方向
3. **canonical_id 解析**:跨表引用 entity_id 时,调用方负责传主 ID(归并后);工具层不做隐式解析
4. **balance 表口径**:财务数据库 balance 是母公司口径,ETL 已在 source_chain_entry 的 `discovery_context` 写警告,T4 分析净资产绝对值时要知晓
5. **派生指标被拒**:`fact_upsert(metric="gross_margin")` 会返回 `invalid_metric`——派生量是 T4 计算产物,不入库
