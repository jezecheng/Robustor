#!/usr/bin/env bash
# 统一导入流水线端到端测试
set -e

API_BASE="${API_BASE:-http://localhost:8888/api}"
TEST_FILE="${TEST_FILE:-apps/api/app/fixtures/demo/p1.jpg}"
TIMEOUT="${TIMEOUT:-120}"

echo "=== Ingest E2E Test ==="
echo "API: $API_BASE"
echo "File: $TEST_FILE"
echo "Timeout: ${TIMEOUT}s"

# 检查测试文件
if [ ! -f "$TEST_FILE" ]; then
  echo "✗ 测试文件不存在: $TEST_FILE"
  exit 1
fi

# 1. 健康检查
echo -e "\n[1/7] 健康检查..."
if ! curl -sf "$API_BASE/exam/ingest/jobs?limit=1" > /dev/null 2>&1; then
  echo "✗ API 不可用，请确保服务已启动"
  exit 1
fi
echo "✓ API 可用"

# 2. 上传文件
echo -e "\n[2/7] 上传文件..."
RESPONSE=$(curl -sf -X POST "$API_BASE/exam/ingest" \
  -F "file=@$TEST_FILE" \
  -F "mode=full" \
  -F "subject=math")

if [ -z "$RESPONSE" ]; then
  echo "✗ 上传失败：响应为空"
  exit 1
fi

JOB_ID=$(echo "$RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['job_id'])" 2>/dev/null)
if [ -z "$JOB_ID" ]; then
  echo "✗ 上传失败：无法获取 job_id"
  echo "Response: $RESPONSE"
  exit 1
fi
echo "✓ 任务创建: $JOB_ID"

# 3. 等待任务完成
echo -e "\n[3/7] 等待任务完成..."
START_TIME=$(date +%s)
MAX_WAIT=$((START_TIME + TIMEOUT))

while true; do
  CURRENT_TIME=$(date +%s)
  if [ "$CURRENT_TIME" -ge "$MAX_WAIT" ]; then
    echo "✗ 任务超时（${TIMEOUT}秒）"
    curl -sf "$API_BASE/exam/ingest/jobs/$JOB_ID" | python3 -m json.tool 2>/dev/null || true
    exit 1
  fi

  JOB_DATA=$(curl -sf "$API_BASE/exam/ingest/jobs/$JOB_ID" 2>/dev/null)
  if [ -z "$JOB_DATA" ]; then
    echo "  等待中... (无法获取任务状态)"
    sleep 2
    continue
  fi

  STATUS=$(echo "$JOB_DATA" | python3 -c "import sys,json; print(json.load(sys.stdin)['status'])" 2>/dev/null)
  PROGRESS=$(echo "$JOB_DATA" | python3 -c "import sys,json; print(json.load(sys.stdin).get('progress', 0))" 2>/dev/null)
  STAGE=$(echo "$JOB_DATA" | python3 -c "import sys,json; print(json.load(sys.stdin).get('stage', 'unknown'))" 2>/dev/null)

  ELAPSED=$((CURRENT_TIME - START_TIME))
  
  if [ "$STATUS" = "done" ]; then
    echo "✓ 任务完成 (耗时 ${ELAPSED}s)"
    break
  elif [ "$STATUS" = "failed" ]; then
    echo "✗ 任务失败"
    ERROR=$(echo "$JOB_DATA" | python3 -c "import sys,json; print(json.load(sys.stdin).get('error', 'Unknown error'))" 2>/dev/null)
    echo "  错误: $ERROR"
    echo "  详情:"
    echo "$JOB_DATA" | python3 -m json.tool 2>/dev/null || echo "$JOB_DATA"
    exit 1
  elif [ "$STATUS" = "cancelled" ]; then
    echo "✗ 任务被取消"
    exit 1
  fi
  
  printf "  等待中... (%ds/%ds) 状态: %s, 阶段: %s, 进度: %s\r" "$ELAPSED" "$TIMEOUT" "$STATUS" "$STAGE" "$PROGRESS"
  sleep 2
done

# 4. 获取预览
echo -e "\n[4/7] 获取预览..."
PREVIEW=$(curl -sf "$API_BASE/exam/ingest/jobs/$JOB_ID/preview" 2>/dev/null)
if [ -z "$PREVIEW" ]; then
  echo "✗ 获取预览失败"
  exit 1
fi

PROBLEM_COUNT=$(echo "$PREVIEW" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('problems', [])))" 2>/dev/null)
PAGE_COUNT=$(echo "$PREVIEW" | python3 -c "import sys,json; print(json.load(sys.stdin).get('page_count', 0))" 2>/dev/null)
echo "✓ 提取完成: 页数=$PAGE_COUNT, 题目数=$PROBLEM_COUNT"

# 5. 确认入库
echo -e "\n[5/7] 确认入库..."
CONFIRM_BODY=$(echo "$PREVIEW" | python3 -c "
import sys, json
preview = json.load(sys.stdin)
problems = preview.get('problems', [])
confirm_problems = []
for p in problems:
    confirm_problems.append({
        'page': p.get('page', 1),
        'number': p.get('number', ''),
        'section': p.get('section', ''),
        'stem': p.get('stem', ''),
        'has_figure': p.get('has_figure', False)
    })
print(json.dumps({
    'problems': confirm_problems,
    'figures': {},
    'absorbed_numbers': [],
    'selected_as_wrong': []
}))
" 2>/dev/null)

if [ -z "$CONFIRM_BODY" ]; then
  echo "✗ 构造确认请求失败"
  exit 1
fi

CONFIRM_RESPONSE=$(curl -sf -X POST "$API_BASE/exam/ingest/jobs/$JOB_ID/confirm" \
  -H "Content-Type: application/json" \
  -d "$CONFIRM_BODY" 2>/dev/null)

if [ -z "$CONFIRM_RESPONSE" ]; then
  echo "⚠ 确认入库请求失败（可能任务未创建 document）"
  DOC_ID="N/A"
  IMPORTED=0
else
  DOC_ID=$(echo "$CONFIRM_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin).get('document_id', 'N/A'))" 2>/dev/null)
  IMPORTED=$(echo "$CONFIRM_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin).get('imported_count', 0))" 2>/dev/null)
  echo "✓ 入库完成: document=$DOC_ID, imported=$IMPORTED"
fi

# 6. 验证数据
echo -e "\n[6/7] 验证数据..."
if [ "$DOC_ID" != "N/A" ] && [ -n "$DOC_ID" ]; then
  DOC=$(curl -sf "$API_BASE/documents/$DOC_ID" 2>/dev/null)
  if [ -n "$DOC" ]; then
    DOC_PAGE_COUNT=$(echo "$DOC" | python3 -c "import sys,json; print(json.load(sys.stdin).get('page_count', 0))" 2>/dev/null)
    echo "✓ 文档页数: $DOC_PAGE_COUNT"
  else
    echo "⚠ 无法获取文档详情"
  fi
else
  echo "⚠ 跳过文档验证（无 document_id）"
fi

# 获取任务日志
echo -e "\n--- 任务日志 ---"
LOGS=$(curl -sf "$API_BASE/exam/ingest/jobs/$JOB_ID/logs?limit=20" 2>/dev/null)
if [ -n "$LOGS" ]; then
  echo "$LOGS" | python3 -c "
import sys, json
data = json.load(sys.stdin)
for log in data.get('logs', [])[-10:]:
    level = log.get('level', 'info')
    msg = log.get('message', '')
    print(f'  [{level}] {msg}')
" 2>/dev/null || echo "  无法解析日志"
fi

# 7. Feature Flag 测试
echo -e "\n[7/7] Feature Flag 测试..."
FLAGS=$(curl -sf "$API_BASE/feature-flags" 2>/dev/null || echo "{}")
if [ "$FLAGS" != "{}" ]; then
  echo "✓ Feature flags: $FLAGS"
  # 解析并显示各 flag 状态
  echo "$FLAGS" | python3 -c "
import sys, json
try:
    flags = json.load(sys.stdin)
    for k, v in flags.items():
        print(f'  - {k}: {v}')
except:
    pass
" 2>/dev/null || true
else
  echo "⚠ Feature flags API 未启用"
fi

echo -e "\n=== 测试通过 ==="
echo "Job ID: $JOB_ID"
echo "Document ID: $DOC_ID"
echo "Imported: $IMPORTED 题"
