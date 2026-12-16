#!/bin/sh
# 简记 NAS 健康自检（R7 审计 D8-003）：在 fnOS 上注册 cron 定时执行，
# 服务不健康时推一条 ntfy 通知并落日志。启用方法见 docs/fnos.md「健康自检与告警」。
#
#   crontab 示例（每 5 分钟）：
#   */5 * * * * JIANJI_URL=http://127.0.0.1:18008 NTFY_URL=https://ntfy.example.com/jianji-alert /usr/local/bin/fnos-health-alert.sh >> /var/log/jianji-health-alert.log 2>&1
#
# 环境变量：JIANJI_URL（默认本机 18008，即 manifest 的 service_port）、
#           NTFY_URL（不配则只落日志不推送）、TIMEOUT（curl 超时秒，默认 5）。
JIANJI_URL="${JIANJI_URL:-http://127.0.0.1:18008}"
NTFY_URL="${NTFY_URL:-}"
TIMEOUT="${TIMEOUT:-5}"

ok=$(curl -s -o /dev/null -w '%{http_code}' -m "$TIMEOUT" "$JIANJI_URL/api/health" 2>/dev/null || echo 000)
if [ "$ok" = "200" ]; then
  exit 0
fi

msg="简记健康检查失败：HTTP $ok（$JIANJI_URL/api/health）。容器可能已停止，请打开飞牛应用中心查看。"
echo "$(date '+%F %T') $msg"
if [ -n "$NTFY_URL" ]; then
  curl -s -m "$TIMEOUT" -H "Title: jianji unhealthy" -d "$msg" "$NTFY_URL" >/dev/null 2>&1 || true
fi
exit 1
