# 出院康复结果

登记以出院事件编号为主体，功能类别为进食和洗漱。所有患者编码、日期和测量均为合成。

项目使用 Python 3.11.2 标准库。资料按来源表以 UTF-8 JSON Lines 保存，每行是一条记录。缺失值写作 `null`，其业务含义见资料约定。列名见 `data/manifest.json`，编号由各资料表原样保留。

[资料约定](docs/materials.md)说明各表的来源、时间及关联语义；[质控口径与方法](docs/methodology.md)说明队列、校准、区间与复核生命周期的全部规则。

## 检查资料

```sh
python3 inspect_inputs.py
python3 -I -m unittest discover -s tests -t . -v
```

## 例会重跑

`--as-of` 固定本次例会的可见口径（评估上报、校准认可/暂停均按该日判定），同一资料同一 as-of 重复运行字节级一致。

```sh
# 复现上一轮例会（direct 边尚未认可、dual-b 尚未暂停的口径）
python3 -I run_qc.py run --as-of 2026-07-04 --data data --out runs/2026-07-04

# 冻结为不可变例会快照（重复冻结会被拒绝）
python3 -I run_qc.py snapshot --run runs/2026-07-04 --meeting 2026-07-04

# 新一轮例会：对照旧快照对账旧指派，可附各站并行复核请求
python3 -I run_qc.py run --as-of 2026-07-10 --data data \
  --out runs/2026-07-10 \
  --prior-snapshot meetings/2026-07-04 \
  --requests data/review_requests.jsonl

# 质控审阅范围在审阅期间发生变化时，先列新旧差异再决定
python3 -I run_qc.py scope --prior old_scope.json --current new_scope.json
```

## 输出与站点复查

每次运行在输出目录写出病例级结局（`case_results.jsonl`）、共同人群分层证据
（`stratum_evidence.jsonl`）、站点比较区间与建议（`site_comparison.jsonl`）、
旧指派对账（`action_reconciliation.jsonl`）、本期复核队列
（`review_queue.jsonl`）以及各站自己的复查表 `station_sheets/<site>.json`。
`run_manifest.json` 记录规则版本、as-of 与全部输入文件的 SHA-256 指纹。

结局分类：`death`（竞争结局，单列）、`refused`（明确拒访）、`improved`、
`not_improved`、`discordant`（认可路径跨门槛，保留分歧不平均）、
`inconvertible`（量表无法换算）、`pending`（资料未到）。
