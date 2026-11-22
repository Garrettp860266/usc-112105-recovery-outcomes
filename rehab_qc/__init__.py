"""出院康复自主能力恢复质控工具。

仅使用 Python 3.11 标准库。所有口径见 docs/methodology.md，
规则版本记录在 RULE_VERSION，随每次例会运行写入输出清单。
"""

RULE_VERSION = "2026-11-22.1"

# 观察窗：出院日后第 25 至第 30 日（含边界）
WINDOW_START_DAY = 25
WINDOW_END_DAY = 30

# 病例结局分类（互斥）
OUTCOME_DEATH = "death"                    # 观察边界前死亡：竞争结局
OUTCOME_REFUSED = "refused"                # 已明确拒访
OUTCOME_IMPROVED = "improved"              # 所有认可路径一致判为自主
OUTCOME_NOT_IMPROVED = "not_improved"      # 所有认可路径一致判为仍需协助
OUTCOME_DISCORDANT = "discordant"          # 认可路径跨自主门槛，保留分歧
OUTCOME_INCONVERTIBLE = "inconvertible"    # 有评估但无适用校准
OUTCOME_PENDING = "pending"                # 资料未到（失联/延迟未到等）

# 可分类（有明确自主判定）的结局
CONCORDANT_OUTCOMES = frozenset({OUTCOME_IMPROVED, OUTCOME_NOT_IMPROVED})
# 未分类但仍可能改变改善结论、需进入区间的结局
SWING_OUTCOMES = frozenset(
    {OUTCOME_DISCORDANT, OUTCOME_INCONVERTIBLE, OUTCOME_PENDING}
)
# 未分类且不进入改善区间（明确拒访、竞争结局）
EXCLUDED_FROM_RATE = frozenset({OUTCOME_DEATH, OUTCOME_REFUSED})

# 站点比较建议
REC_REVIEW = "quality_review"      # 区间全部低于复核线
REC_VERIFY = "verify_records"      # 样本/覆盖不足，或区间跨过复核线
REC_NONE = "no_action"             # 区间不低于复核线
