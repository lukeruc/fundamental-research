# fundamental-research

A 股上市公司基本面研究引擎。输入一个股票代码,产出该公司完整的基本面研究报告——零判断的结构化认知档案(T0-T3)与含判断的多角度分析 + 综合报告(T4-T5)。

> 当前版本 **v0.7**(2026-07-24)——分布式归并 + T4 主 agent 亲自报告。
> 本轮 v0.4-v0.7 重构背景详见 `docs/test-issues.md`(问题 5-12 已解决)。

## 项目结构

```
fundamental-research/
  README.md                              # 本文件
  CLAUDE.md                              # Claude Code 工作指南
  docs/                                  # 设计文档(source of truth)
    concept-design.md                    # 架构、第一性原理、T0-T5 流程、agent 体系
    data-model.md                        # 数据模型 schema、字段约定、词表、种子轮数据契约
    implementation.md                    # 工作流详述、agent 与脚本契约、错误处理、性能预算
    test-issues.md                       # 测试中发现的问题与修复状态
  src/
    mcp-server/                          # 图谱存储 MCP Server(fork 自 intelligence-graph)
      investigation_graph/
        db.py / models.py / queries.py / server.py / vocab.py
        tools/                           # 11 类工具(sessions/nodes/edges/identity/graph/reports/facts/events/gaps/uncertainty/bfs)
        tools/_common.py                 # v0.5 共享硬约束(字段别名/白名单/字符串归一/异常包装)
        vocabularies/                    # 7 份受控词表 YAML(metrics 是三层 v0.4)
      tests/                             # 110 个单元测试
      pyproject.toml
    skill/
      fundamental-research/              # Claude Code skill 主体
        SKILL.md                         # skill 主入口
        agents/                          # 6 个 agent(抽取层 + 建模层 + 分析层)
        references/                      # workflow / mcp-tools / operations-md-template / section-output-templates / analysis-frameworks
        scripts/                         # apply_section_md.py + financial_etl.py + metrics_mapping.py
    tools/                               # 数据预处理工具箱(种子轮上游,与图谱解耦)
      year_report_splitter.py            # 年报 TXT → 11 章节切分 JSON
      section_patterns.py                # 切分关键字表
      tests/                             # 16 个端到端测试
```

## 三层架构

| 层 | 路径 | 职责 |
|---|---|---|
| **存储层(MCP)** | `src/mcp-server/` | SQLite 图谱 + 40 个工具 + 共享硬约束(类型/词表/必填/字段白名单/字符串归一/异常包装) |
| **执行层(skill)** | `src/skill/fundamental-research/` | T0-T5 工作流编排 + 6 个 agent + 2 个脚本(apply / ETL) |
| **预处理层(tools)** | `src/tools/` | 年报 TXT 切分等纯文本处理,不入图谱 |

**核心设计原则**(详见 `data-model.md` §一原则 4 与 `CLAUDE.md` 行为铁律):

> 所有数据库交互必经 MCP 工具层。工具层是图谱合法性的唯一约束层。skill 脚本只做工作流编排(md 解析、批量入库、ref 管理、source_chain 注入)。

**抽取与建模分离**(v0.4 起):

- **抽取层**(seed-report-agent / bfs-investigator / identity-judge)只输出事实 Markdown,不调 MCP
- **建模层**(integration-analyst)读事实 md → 按 `operations-md-template.md` 输出 op md
- 主 agent 用 `apply_section_md.py` 把 op md 批量入库,所有 MCP 调用集中在主 agent

## 安装

```bash
cd src/mcp-server
conda run -n invest pip install -e .
# 启动 stdio MCP server
fundamental-research-mcp
```

## 触发一次完整研究

通过 Claude Code 主 agent:

```
分析一下 600519 的基本面
研究贵州茅台这家公司
做一次 000001.SZ 的尽调
```

主 agent 会读 `src/skill/fundamental-research/SKILL.md` 进入 T0,推进 T0-T5 六阶段。

**全流程 2-12 小时**。主 agent 每个阶段向用户同步进度。

## 关键纪律

1. **T0-T3 零判断**——采集与整理阶段严禁评价
2. **判断分两层**——T4 局部判断(角度内) / T5 综合判断(跨角度)
3. **所有数据库交互必经 MCP 工具层**(v0.5 起)
4. **溯源强制**——无 source_chain 拒绝写入
5. **种子轮极简**——年报 + 财报两条主线
6. **BFS 纯净**——所有 entity 无差别入队,3 轮上限
7. **派生不属于种子轮**——派生量(毛利率/ROE/TTM)被 metrics 词表 derived_blocklist 拒,T4 计算
8. **metrics 词表分层**(v0.4 起):core/extensions/custom 三层,custom_ 强制 low confidence + needs_review

详见 `CLAUDE.md` 与 `docs/`。

## ETL 脚本独立调用

财报 ETL 可单独跑(供调试或 T4 复用):

```bash
conda run -n invest python src/skill/fundamental-research/scripts/financial_etl.py \
    --stock-code 600519.SH \
    --entity-id <node_id> \
    --case-path <案件路径> \
    --years 2014-2026
```

## 切分脚本独立调用

年报 TXT 切分(种子轮上游):

```bash
conda run -n invest python src/tools/year_report_splitter.py \
    --input <单份 TXT 或目录> \
    --output-root <输出根目录>
```

## 设计文档

完整设计在三份 docs(修改任何代码前必读对应章节):

- `docs/concept-design.md`:第一性原理、T0-T5 流程、agent 体系、关键纪律
- `docs/data-model.md`:数据模型 schema、字段约定、词表、种子轮数据契约、工作界面原则
- `docs/implementation.md`:工作流详述、agent 与脚本契约、4 个分析角度的 schema、错误处理、性能预算
- `docs/test-issues.md`:三轮测试中发现的问题与修复状态(问题 1-8,v0.5 已解决)

## License

[MIT](./LICENSE) © 2026 lukeruc
