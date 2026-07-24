"""受控词表加载与校验。

词表 YAML 位于 ``investigation_graph/vocabularies/`` 下,启动时一次性加载到
``VOCABULARIES`` 全局字典。schema 层面不约束枚举,由工具层在写入时调用
``validate_against_vocabulary`` / ``validate_metric`` 拒绝非法值。

## 三类词表

1. **普通封闭枚举**(entity-types / relation-types / event-types / gap-reasons /
   uncertainty-kinds / identity-evidence-kinds):
   - YAML 用 `types: [{name, description}, ...]` 结构
   - 用 `validate_against_vocabulary(value, vocab_name)` 校验,在集合内 = True

2. **分层词表**(metrics):
   - YAML v2 用 `core / extensions / derived_blocklist / custom` 四字段
   - 用 `validate_metric(metric)` 校验,返回 `(layer, extra_action)` 二元组
   - layer ∈ {"core", "extension", "custom", "rejected"}
   - extra_action 是 dict,如 `{"force_confidence": "low", "needs_review": True}`

宽松模式:词表文件缺失或 vocab_name 不存在时返回 True,避免硬阻塞。

canonical_id 解析约定:所有跨表 entity_id 引用由调用方在写入前确保已解析为
``COALESLES(canonical_id, id)`` 的主实体 ID;工具层不做隐式解析。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

VOCAB_DIR = Path(__file__).parent / "vocabularies"


def load_vocabularies() -> dict[str, dict[str, Any]]:
    """加载所有词表 YAML。返回 {vocab_name: parsed_dict}。"""
    vocabs: dict[str, dict[str, Any]] = {}
    for yaml_file in sorted(VOCAB_DIR.glob("*.yaml")):
        vocabs[yaml_file.stem] = yaml.safe_load(yaml_file.read_text(encoding="utf-8")) or {}
    return vocabs


VOCABULARIES: dict[str, dict[str, Any]] = load_vocabularies()


# ---------------------------------------------------------------------------
# 普通封闭枚举词表
# ---------------------------------------------------------------------------


def _vocab_items(vocab: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容 ``types`` / ``kinds`` 两种 list key。"""
    items = vocab.get("types") or vocab.get("kinds") or []
    return items if isinstance(items, list) else []


def vocabulary_names(vocab_name: str) -> set[str]:
    """返回某词表的合法名称集合(只对封闭枚举词表有效)。"""
    vocab = VOCABULARIES.get(vocab_name)
    if vocab is None:
        return set()
    return {item["name"] for item in _vocab_items(vocab) if "name" in item}


def validate_against_vocabulary(value: str, vocab_name: str) -> bool:
    """校验某值是否在普通封闭枚举词表中。

    - metrics 词表是分层结构,本函数返回 False(请用 validate_metric)
    - 其他词表(entity-types / relation-types 等)用本函数
    - 词表不存在则不校验(宽松模式,返回 True)
    """
    vocab = VOCABULARIES.get(vocab_name)
    if vocab is None:
        return True
    # metrics 走分层校验,本函数不处理
    if vocab_name == "metrics":
        layer, _ = validate_metric(value)
        return layer != "rejected"
    return value in vocabulary_names(vocab_name)


# ---------------------------------------------------------------------------
# metrics 分层校验(v2)
# ---------------------------------------------------------------------------


def _compile_blocklist_patterns(blocklist: list) -> tuple[set[str], list[re.Pattern]]:
    """把 derived_blocklist 拆为(精确匹配集合, 正则模式列表)。"""
    exact: set[str] = set()
    patterns: list[re.Pattern] = []
    for item in blocklist or []:
        if isinstance(item, str):
            exact.add(item)
        elif isinstance(item, dict) and "pattern" in item:
            patterns.append(re.compile(item["pattern"]))
    return exact, patterns


def validate_metric(metric: str) -> tuple[str, dict[str, Any]]:
    """校验 metric 走哪一层。返回 (layer, extra_action)。

    层级判断顺序(短路):
    1. derived_blocklist(精确 + 正则)→ ("rejected", {"reason": "derived"})
    2. core 精确匹配 → ("core", {})
    3. extensions 前缀匹配 → ("extension", {})
    4. custom 前缀匹配 → ("custom", {"force_confidence": "low", "needs_review": True})
    5. 都不匹配 → ("rejected", {"reason": "unknown_metric",
                                  "suggestion": "用 custom_ 前缀或加入 core/extensions"})

    extra_action 字段:
    - force_confidence: 强制覆盖 args.confidence(用于 custom)
    - needs_review: True 时工具层在 params 加 needs_review=True 标记
    - reason: rejected 时的原因(供错误信息)
    - suggestion: 给 agent 的修复建议
    """
    vocab = VOCABULARIES.get("metrics")
    if vocab is None:
        # 词表缺失,宽松放行(测试或过渡期)
        return ("core", {})

    # 1. derived_blocklist(精确 + 正则)
    blocklist = vocab.get("derived_blocklist") or []
    exact_block, pattern_block = _compile_blocklist_patterns(blocklist)
    if metric in exact_block:
        return ("rejected", {"reason": "derived_blocklist_exact",
                              "suggestion": "派生量不入库,由 T4 自行计算"})
    for pat in pattern_block:
        if pat.match(metric):
            return ("rejected", {"reason": "derived_blocklist_pattern",
                                  "pattern": pat.pattern,
                                  "suggestion": "派生量不入库,由 T4 自行计算"})

    # 2. core 精确匹配
    core_items = vocab.get("core") or []
    core_names = {item["name"] for item in core_items if isinstance(item, dict) and "name" in item}
    if metric in core_names:
        return ("core", {})

    # 3. extensions 前缀匹配
    extensions = vocab.get("extensions") or []
    for ext in extensions:
        if isinstance(ext, dict) and "prefix" in ext:
            if metric.startswith(ext["prefix"]):
                return ("extension", {"prefix": ext["prefix"]})

    # 4. custom 前缀匹配
    custom_cfg = vocab.get("custom") or {}
    custom_prefix = custom_cfg.get("prefix") if isinstance(custom_cfg, dict) else None
    if custom_prefix and metric.startswith(custom_prefix):
        return ("custom", {
            "force_confidence": "low",
            "needs_review": True,
            "prefix": custom_prefix,
        })

    # 5. 都不匹配 → 拒绝,建议用 custom_ 前缀
    return ("rejected", {
        "reason": "unknown_metric",
        "suggestion": f"用 {custom_prefix or 'custom_'} 前缀,或在 metrics.yaml 的 core/extensions 内补全",
    })
