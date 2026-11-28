# WEIGH RECEIPT运行手册

更换班次或复算派单时使用。先确认 `/health` 返回 `ok`，再检查以下入口和凭证中的 `run_id`。

| 文档或路由 | 用途 |
|---|---|
| `sample_data/scale_slips_sample.json` | 同时提供拟合、校准、回放和当班的样例 |
| `sample_data/scale_slips_basket.json` | 在样例上标注实称篮，覆盖同篮合查、跨窗隔离、暂停票、未确认篮 |
| `GET /api/weighttally/overview` | 默认额度和样例处置 |
| `POST /api/weighttally/run` | 用 `capacity` 和 `strategy` 调整派单，也可同时提供 `records` 与 `as_of` |
| `GET /api/weighttally/stages/<环节>` | 样例的分环节核对，可传相同额度、策略 |

导入 JSON 对象时 `records` 为 1–2500 条单据，`as_of` 为整数工日；默认第 96 日。额度接受 1–60，策略接受 `balanced` 或 `focus`。入站异常保留于第一环节。整批缺少成熟窗口时响应 422 并给出原因。

单据可选 `basket_id` 与 `basket_confirmed` 标注实称篮。带篮批次的响应多出 `basket_voucher`：逐签的校准风险、复秤归属工位单、工位余量，以及同篮合查工位单和隔离原因（`BASKET_CROSS_WINDOW`、`BASKET_NOT_CONFIRMED`、`UNDERRECORDED_TARE`）。重排时在请求体传 `started_keys`（已开工位单号字符串数组），这些工位锁定保留，其余未开工单重新编排；不传则整班新编。凭证 `run_id` 内容寻址，同输入重跑不重复占位。

```sh
docker compose exec -T app python -m weighttally.entry evaluate --input sample_data/scale_slips_sample.json --capacity 9
docker compose exec -T app python -m weighttally.entry evaluate --input sample_data/scale_slips_basket.json --capacity 9
```

在网页筛选单号、作业区或原因，点击结果中的单号查看完整字段与处置证据。下载 JSON 可检视结果、对照原始资料摘要和模型特征版本。
