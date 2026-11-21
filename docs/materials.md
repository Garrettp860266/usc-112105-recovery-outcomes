# 出院康复结果资料约定

登记以出院事件编号为主体，功能类别为进食和洗漱。所有患者编码、日期和测量均为合成。

## episodes

归属站为出院时责任站。period 指出院所属质控期，baseline 是出院时功能状态。

字段 `episode`, `person`, `period`, `site`, `discharged_on`, `severity`, `language`, `functional_item`, `baseline`。

## exams

taken_on 是实际评估日期，received_on 是质控可见日期。评估等级为 0 至 4。

字段 `exam`, `episode`, `site`, `taken_on`, `tool`, `score`, `received_on`。

## events

事件发生日与上报日分别记录。transfer 表示转站，late_packet 表示对应评估件延迟上报。

字段 `event`, `episode`, `kind`, `happened_on`, `received_on`。

## calibration

评估映射以同一语言、严重度、活动以及分数支持区间适用。daily_a 和 daily_b 是量表，bridge 是校准等级。桥接边以原分数保留在 0 至 4 等级。目标 independent 边按 independent_from 把原分归为可自主或仍需协助。认可自 approved 起可见，suspended 当天起暂停，effective 指适用评估日期。

字段 `edge`, `from_scale`, `to_scale`, `language`, `severity`, `item`, `minimum`, `maximum`, `independent_from`, `effective`, `approved`, `suspended`。

## review_policy

按 functional_item 使用每个基线分层的共同权重。最少为每期每站每共同分层可分类病例数，coverage_min 指共同分层权重之和。gap_line 是改善率较参照期的复核差值线。

字段 `row`, `functional_item`, `severity`, `weight`, `least_classified`, `coverage_min`, `gap_line`。

## case_actions

例会签收的病例动作。sources 为独立证据或校准边编号。peer_note 为独立同行意见。签收动作已有 open、done 两种状态。

字段 `action`, `meeting`, `episode`, `site`, `state`, `sources`。
