// Shared across panel copies. No host calls are made at module load.
const queues = new Map();
const LAUNCH =
  'if [ -n "${HERDR_SESSIONS_BIN:-}" ]; then exec "$HERDR_SESSIONS_BIN" "$@"; elif command -v herdr-sessions >/dev/null 2>&1; then exec herdr-sessions "$@"; else exec "$HOME/.local/bin/herdr-sessions" "$@"; fi';

export function validateResponse(data, request) {
  if (data?.schema_version !== 1)
    throw new Error(
      "会话 helper 协议不兼容，请更新目标机器上的 herdr-sessions",
    );
  if (request.op === "list") {
    if (
      !Array.isArray(data.sessions) ||
      !data.meta ||
      !Number.isInteger(data.meta.total)
    )
      throw new Error("会话列表响应格式无效");
    if (
      data.sessions.some(
        (s) =>
          typeof s.id !== "string" ||
          typeof s.cli !== "string" ||
          typeof s.title !== "string" ||
          typeof s.cwd !== "string",
      )
    )
      throw new Error("会话列表字段无效");
    if (
      data.meta.next_offset != null &&
      (!Number.isInteger(data.meta.next_offset) ||
        data.meta.next_offset <= request.offset)
    )
      throw new Error("会话分页游标未前进");
  }
  return data;
}

export function createBackend(exec) {
  return {
    async request(context, request, cx) {
      const machine = context.machine ?? null;
      const key = JSON.stringify(machine);
      const before = queues.get(key) ?? Promise.resolve();
      // The request and target are captured now, rather than after queue wait.
      const payload = JSON.stringify(request);
      const job = before
        .catch(() => {})
        .then(async () => {
          let active = true;
          const deadline = new Promise((_, reject) =>
            cx.timer.after(33000, () => {
              if (active) reject(new Error("会话请求超时，请检查目标机器连接"));
            }),
          );
          try {
            const result = await Promise.race([
              exec("sh", ["-c", LAUNCH, "sessions", "--request", payload], {
                on: machine,
                timeout: 30000,
              }),
              deadline,
            ]);
            if (result.code !== 0)
              throw new Error(
                (result.stderr || `helper 退出码 ${result.code}`).trim(),
              );
            return validateResponse(
              JSON.parse(result.stdout),
              JSON.parse(payload),
            );
          } finally {
            active = false;
          }
        });
      const settled = job.catch(() => {});
      queues.set(key, settled);
      try {
        return await job;
      } finally {
        if (queues.get(key) === settled) queues.delete(key);
      }
    },
  };
}
