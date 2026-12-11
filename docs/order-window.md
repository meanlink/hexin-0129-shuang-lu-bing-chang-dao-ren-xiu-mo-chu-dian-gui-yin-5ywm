# 原磨单回访窗、借刀牌换挂与柜台收件

本文把题面故事映射为可运行的实现与验收契约。代码在 [`domain/order_windows.py`](../domain/order_windows.py)，
表结构在 [`domain/migrations/05_blade_swaps.sql`](../domain/migrations/05_blade_swaps.sql)，
验收测试在 [`tests/test_order_windows.py`](../tests/test_order_windows.py)。

## 1. 截止时刻为什么不随场地名消失

磨台在第 535 分交刀，原单写着回访收到第 580 分。回访窗只由两项决定：

```
start    = service_touches.finished                       -- 535
deadline = finished + grind_batches.max_follow_up         -- 535 + 45 = 580
```

`grind_batches.clock_start <= finished <= clock_end` 只用来确认交刀确实落在本班
磨台时段内。场地名 `grind_batches.desk`、冰刀 `skate_pairs.home` 与回访窗无关。

冰刀身份也不再比 `revision`。原实现用 `skate_pairs.revision != service_touches.skate_seen`
判断换刀，于是**改一次场地名**（场地名与其它字段共用同一条修订号）就把原单
判成 `reissued_skate`，`deadline` 变成 `null`。现在只比交刀时那个修订里的
**实物号** `inventory`：原刀留在客人脚上时实物号不变，改多少次场地名，原单都
照收到第 580 分。`tests/test_order_windows.py` 连续改 256 次场地名后断言
`(status, deadline) == ('accept_feedback', 580)`。

## 2. 借刀牌换挂：两次点名之间的原话单怎么收

借刀牌从旧刀挂到替刀，但场记第 545 分看见客人还穿着旧刀、第 555 分看见他
已穿上替刀。客人会在这段里补报两次点名之间的试滑感受，而散客匿名，退回的
原话就找不回来了——所以柜台不能直接拒收。

一张换刀记录（`register-blade-swap`）记下：

| 字段 | 含义 |
|---|---|
| `from_skate` / `to_skate` | 借刀牌换挂前后的两副刀 |
| `tag` | 借刀牌号 |
| `seen_old` / `seen_new` | 两次点名：545 见旧刀、555 见替刀 |
| `sealed_until` | 交班时刻，借刀牌随单封存到此 |
| `effective` | 晚到换刀记录认定的生效分钟；未认定时为 `NULL` |

`effective IS NULL`（尚未认清刀）时，落在 `[seen_old, seen_new)` 的原话单
判为 `pending_identity`：

* **柜台可以暂收**：`accepted_at_counter = true`，原话原样留档，不丢弃；
* **借刀牌随单封存到交班**：`seal = sealed_with_order`、`tag_borrowable = true`，
  这段时间客人仍可凭牌借鞋；
* **不算进本批**：`counted = false`，在认清刀之前不进任何批次的分母。

`reported >= seen_new` 且尚未认清刀的原话同样先收下，判为
`unrecognised_identity`（暂收、待认、不计入）。

## 3. 交班时晚到换刀记录：549 与 550

`verify-blade-swap` 提交晚到换刀记录，把 `effective` 固定为第 550 分
（必须落在 `[seen_old, seen_new]` 内，否则 409 `effective_outside_checks`）。
落定后逐单重判：

| 原话单 | `reported` | 结论 | 计入原磨单 |
|---|---:|---|---|
| `FB-549` | 549 | `accept` | 是 |
| `FB-550` | 550 | `after_blade_swap` | 否，留作换刀后的记录 |

出口在换刀消息传来前已收的两张原话单因此分开：549 分那张算在原磨单，550 分
那张留作换刀后的记录，不算在原磨单。`attribute-grind-batch` 的 `evidence`
恰好等于原磨单的 `counted`，两边不会一边算人、一边不算。

**挂回不回算**：即使之后借刀牌又挂回旧刀（新增一条 `from_skate=替刀`、
`to_skate=旧刀` 的记录并认定它），`effective` 取所有已认定记录里的**最早**值，
550 分那段已经被第一条换刀记录封存，仍判 `after_blade_swap`，不回算。

## 4. 一次查询拿到什么

`grind-order-window`（命令面）或 `GET /grind/orders/<touch>/window`（快查面）
返回同一份快照：

```json
{
  "touch": "TOUCH-16", "batch": "GS-9",
  "start": 535, "deadline": 580, "status": "accept_feedback",
  "blade_swap": {"code": "SWAP-01", "phase": "verified", "effective": 550,
                  "sealed_until": 600, "seal": "released", "tag_borrowable": false},
  "counted": ["FB-549"],
  "pending": [], "post_swap": ["FB-550"],
  "receipts": [
    {"code": "FB-549", "reported": 549, "verdict": "accept",
     "accepted_at_counter": true, "counted": true, "reason": null},
    {"code": "FB-550", "reported": 550, "verdict": "after_blade_swap",
     "accepted_at_counter": false, "counted": false, "reason": "after_blade_swap"}
  ]
}
```

柜员查这一张原磨单就知道当下收不收：`verdict` 与 `accepted_at_counter` 逐单
回答，`counted` 是能算进本批的回访，`pending` 是待认、`post_swap` 是换刀后。

## 5. 4 毫秒 SLO

题面要求同一副刀 256 次场地更名后，柜台接连查原磨单 100 次，至少 95 次从
查回访窗到拿到收件结果 ≤ 4 毫秒。原先每请求新开连接、每次提交 fsync 的
dispatch 路径实测单次 7–17ms，达不到。

工程上从两处收紧：

* **连接复用**：每个工作线程按数据库复用一条连接，事务仍是逐次
  `BEGIN`/`COMMIT`，失败照常回滚。默认 SQLite `synchronous=NORMAL`（WAL 下
  进程崩溃不丢已提交事务），命令面实测 `grind-feedback-window` 100 回中 99–100
  回 ≤ 4ms，p95 约 0.2–0.4ms。
* **专用快查**：`OrderWindowBoard` 是无线程 I/O 的内存读模型，
  `run_latency_check` 100 回实测 100/100 ≤ 4ms；`GET /grind/orders/<touch>/window`
  复用一条只读连接（`query_only`），不写审计，循环 100 回实测 100/100 ≤ 4ms。

需要逐提交 fsync 的部署设置 `SERVICE_SYNC=full`，此时命令面回到每写几毫秒，
快查与内存读模型仍满足预算。

## 6. 一致性

内存板与 SQLite 命令层共用 `window`、`classify`、`build_report` 等纯函数。
`OrderWindowBoard.query()` 在同一把锁内组装报告，`fast_window` 在同一个读事务
内组装：换刀落定与查询并发时，任何调用方看到的截止时刻、逐单结论与计入集合
都来自同一个状态，不会出现“截止还是空、收件已按换刀判”的撕裂组合。
`test_concurrent_query_and_verify_never_tear` 在换刀落定期间持续查询校验。

## 7. 命令清单

| 命令 | 角色 | 用途 |
|---|---|---|
| `register-blade-swap` | admin/operator | 登记借刀牌换挂（两次点名、封存到交班） |
| `revise-blade-swap` | admin/operator | 修订换刀记录（乐观版本号） |
| `withdraw-blade-swap` | admin | 撤回换刀记录 |
| `verify-blade-swap` | admin/operator | 交班晚到记录认定生效分钟；同记录重试回放 |
| `get-blade-swap` | 全部角色 | 查单条换刀记录 |
| `browse-blade-swap` | 全部角色 | 分页浏览换刀记录 |
| `revisions-blade-swap` | admin/operator | 查换刀记录的修订证据 |
| `grind-order-window` | 全部角色 | 查原磨单的截止、换刀状态与逐单收件结论 |

## 8. 怎么运行

```sh
python3 -m app order-window          # 题面换刀自检（含 100 回计时）
python3 -m unittest tests.test_order_windows -v
python3 -m unittest discover -q      # 全部测试
```

HTTP 快查需要 Bearer 会话，与其它命令一致：

```sh
curl -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:19838/grind/orders/TOUCH-16/window
```
