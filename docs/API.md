# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 按报码分页检索手册

| 动作 | 作用 |
| --- | --- |
| open_code_search | 按 `fault_code` 打开一次检索，冻结按型号排序的命中范围；可重放 |
| issue_code_search_page | 顺序发下一页，跳过已撤回或现行版删码的手册并向后补足 |
| read_code_search_page | 回读已发页，只回当页原有且仍命中的机型，失效机型列入 `dropped` |

`open_code_search` 支持 Idempotency-Key，重试返回同一检索；两个翻页/回读动作按最新状态
重新读取，不接受幂等键。已发页的页码与版次在发页确认时定格，重试返回原快照（`issued=false`），
不会重新占位或改写。回读不补位：`entries` 仅含仍命中的机型，`dropped` 标注
`manual-withdrawn` 或 `fault-code-removed`。页号须从 1 起顺序递增，`page_size` 取 1–20。
