# V3 隔离验收骨架（QA owner）

仅使用本工作树 API、进程内 ASGI TestClient、临时 SQLite 和 `httpx.MockTransport`。
不启动服务，不访问真实 8888，不调用 `test_ingest_integration.py`，不安装依赖。

```bash
# 调用者先指定允许使用的现有临时目录根；CI 可设为 RUNNER_TEMP。
# 本机执行须使用 OpenCode 已批准目录，不会自动回落到 /tmp。
: "${QA_TMP_ROOT:?先设置允许使用的临时目录根}"
: "${PYTHON:=python3}"
"$PYTHON" scripts/test_v3_e2e.py --tmp-root "$QA_TMP_ROOT" --suite e2e --exit-after-report

# M0/实现接入后门禁：缺 API 或未绑定用例必须失败，不接受 skip 当通过。
"$PYTHON" scripts/test_v3_e2e.py --tmp-root "$QA_TMP_ROOT" --suite e2e --require-v3 --exit-after-report

# 既有后端安全基线：仅在批准 tmp 中用原生成器准备 mock fixture。
"$PYTHON" scripts/test_v3_e2e.py --tmp-root "$QA_TMP_ROOT" --suite baseline --prepare-fixtures --exit-after-report

# 同等环境变量入口；CLI --tmp-root 优先于环境变量。
RB_V3_QA_TMP_ROOT="$QA_TMP_ROOT" "$PYTHON" scripts/test_v3_e2e.py --suite e2e --exit-after-report
```

目录根由 `--tmp-root` / `RB_V3_QA_TMP_ROOT` 显式提供，不含特定机器路径；
未配置或目录不存在时在导入 API、创建数据前退出码 2。`--artifacts` 必须是该根下的新目录。
每次执行生成独立 `v3-baseline-qa-*` tmp 目录，保留目录根、命令参数、退出码、失败原因、
网络阻断次数、Prompt 哈希和 pytest/JUnit 结果。不复用或清空现有生产数据。
`--exit-after-report` 仅绕过旧 worker 无限循环造成的解释器退出挂起，记录存活线程；
不是产品修复，也不能作为 worker 关闭验收通过的依据。

已可执行：数据/代码路径隔离、fake transport、7 份 Prompt 源码及 21 个场景实际渲染
一致性、M0 路由注册检查、普通用户/未登录的老师端 GET 鉴权检查。

未实施：`test_acceptance_skeleton.py` 的 12 个闭环/并发/安全/审计/OCR 用例。
它们当前明确 skip；严格模式 fail。待主 Agent 冻结 OpenAPI 后，绑定其真实请求字段
和 worker 执行适配器，再替换 pending 用例。不要猜测新 schema 字段或用 fake 路由充当产品。

后续接入要求：
- 模拟原 PDF/原页/答案图片，只写本次 tmp；数学/物理/英语各一份，另含重复题号和稳定小问 ID。
- 按实际 HTTP 尝试排队 fake 响应（429/500/JSON 错误/无 usage/实际 0/成功），断言次数和数据库事实。
- worker 同步泵或受控线程屏障；用事件暂停在发送前/应用前，验证锁、内容版本和发布竞争，不靠 sleep。
- 捕获真实生成请求的 system/user 内容，与原完整 Prompt 渲染一致；Lock 只限制合并，不增加 Prompt 指令。
- 用量筛选跨 GMT+8 日/月边界、父子任务、迟到重试、未知价格、币种，统计与明细同口径。
- 前端 owner 用 MSW/XHR mock 验收真实字节进度、失败保留、terminal 停轮询、工作台只读和 GMT+8；
  在 UTC/Asia-Shanghai/America-Los-Angeles 三环境跑同一时间向量，不访问开发代理。

冻结基线上的旧英语 Prompt 两个精确字串断言已知失败；本目录只验证不变性，不修复旧测试。
不得通过更改冻结 Prompt 或更新基线哈希消除既有失败。
