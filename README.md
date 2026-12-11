# 霜录 · 冰场刀刃修磨触点归因

虚构的北霜冰场每晚给少量租用冰刀整修。磨台的结束时间、租户自愿回访和场记日志由三班维护。以前相邻号码的冰刀被记为同一副，跨班次的门口回访也易倒填。霜录关联打磨台时间与实际回访，向前台交付当次服务可信反馈及下次轮检提示。

查询围绕滑具修磨结束反馈触点，交付按修磨批次聚合的下次保养提示阈值。跨滑具触点及超窗回访不进入概率分母。

## 启动和复盘

需要 Python 3.11.2。以下命令在仓库根目录运行。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app order-window
python3 -m app call grind-feedback-window --role viewer --body '{"code":"TOUCH-16"}'
python3 -m unittest
docker compose up -d --build --wait
curl http://127.0.0.1:19838/health
```

服务 HTTP 的 `POST /session` 接受 `role` 和 `password` 并发放短期令牌。以 `Authorization: Bearer` 提交到 `POST /commands/<命令>`。`GET /commands` 列出当前权限范围。演示账号为 `admin`、`operator`、`viewer`，默认密码分别为 `admin-demo`、`operator-demo`、`viewer-demo`。

## 业务命令

| 模块 | 命令 | 用途 |
|---|---|---|
| 双刀冰鞋登记 | `skate-inspection-budget` | 根据累计上冰时间确定下一次例行检查的余量。 |
| 修磨台批次 | `checkout-clock` | 把磨台结束时刻转换成批内时钟及回访截止。 |
| 归还与试滑触点 | `grind-feedback-window` | 合并同一副冰刀与修磨版本，仅已复查服务可产生回访窗。 |
| 修磨回访证据 | `attribute-grind-batch` | 按回访时钟和冰刀实物码排除重复与越窗回答，分类修磨满意度。 |
| 轮检阈值规则 | `recommend-next-skate-check` | 结合实时余量和批次回访阈值，给当前滑具安排下次复检。 |
| 借刀牌换挂 | `grind-order-window` | 查原磨单的截止、借刀牌封存状态与逐单收件结论；场地改名不改变截止。 |

在线算法采用阶段时钟连接、超窗去重和小样本保守阈值。有效记录、修订证据和操作回执经 SQLite WAL 持久化；命令执行和审计提交在同一事务。接口可用相应 `get-*`、`browse-*` 和 `revisions-*` 命令复核旧值与修订来源。

借刀牌换挂与原磨单收件见 [原磨单回访窗](docs/order-window.md)：截止只认交刀时刻与交班时钟，场地名改多少次都不变；借刀牌换挂期间的原话单暂收、封牌到交班，认清刀后按换刀记录分账。

`fixtures/day.json` 包含虚构业务样例、操作和预期响应。第二次运行 `seed` 保留在线修订。`demo` 使用独立临时数据库并逐步输出 JSON。

容器包含 API、HTTP 网关、后台检查、SQLite 一致性备份与审计处理。默认数据库为 `data/service.sqlite3`。本地操作与容器的配置方法见 [运行手册](docs/operating.md)。项目采用 [MIT License](LICENSE)。
