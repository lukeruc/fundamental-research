"""parquet 字段名 → metrics.yaml metric 名的映射表。

数据源:/home/luke/projects/investment/data/fundamental/{income,balance,cashflow}/
字段命名依据:data/fundamental/README.md §二 + 实测列名探测(2026-07-22)。

实测发现 README 与 parquet 列名存在三个变体,本表已对齐:
  - short_loan → shortterm_loan
  - long_loan → long_term_loans
  - account_payable → accounts_payable

未收录的 metrics.yaml 字段(因 parquet 无可靠对应):
  - operating_cost / notes_receivable / prepaid / cip
  - auditor_* / kam_list / ar_aging 等年报章节抽取字段(不属于 ETL 范围)
"""

from __future__ import annotations

# 三表各自的 {parquet_field: metric} 映射
INCOME_MAP: dict[str, str] = {
    "revenue": "revenue",
    "sale_expense": "selling_expense",
    "less_gerl_admin_exp": "administrative_expense",
    "financial_expense": "financial_expense",
    "research_expenses": "rd_expense",
    "less_taxes_surcharges_ops": "operating_tax_surcharges",
    "less_impair_loss_assets": "asset_impairment_loss",
    "oper_profit": "operating_profit",
    "plus_non_oper_rev": "non_operating_income",
    "less_non_oper_exp": "non_operating_expense",
    "net_profit_incl_min_int_inc": "net_profit",
    "net_profit_excl_min_int_inc": "net_profit_parent",
    "minority_int_inc": "minority_interest_profit",
}

BALANCE_MAP: dict[str, str] = {
    "tot_assets": "total_assets",
    "total_current_assets": "total_current_assets",
    "account_receivable": "accounts_receivable",
    "inventories": "inventory",
    "goodwill": "goodwill",
    "intang_assets": "intangible_assets",
    "fix_assets": "fixed_assets",
    "tot_liab": "total_liabilities",
    "total_current_liability": "total_current_liabilities",
    "shortterm_loan": "short_term_loan",
    "long_term_loans": "long_term_loan",
    "bonds_payable": "bonds_payable",
    "accounts_payable": "accounts_payable",
    "total_equity": "total_equity",
    "tot_shrhldr_eqy_excl_min_int": "equity_parent",
    "undistributed_profit": "undistributed_profit",
    "cap_rsrv": "capital_reserve",
    "surplus_rsrv": "surplus_reserve",
}

CASHFLOW_MAP: dict[str, str] = {
    "net_cash_flows_oper_act": "operating_cash_flow",
    "net_cash_flows_inv_act": "investing_cash_flow",
    "net_cash_flows_fnc_act": "financing_cash_flow",
    "cash_cash_equ_end_period": "cash_equivalents_end",
}

# 三表入口字典,主脚本按此迭代
STATEMENT_MAPS: dict[str, dict[str, str]] = {
    "income": INCOME_MAP,
    "balance": BALANCE_MAP,
    "cashflow": CASHFLOW_MAP,
}
