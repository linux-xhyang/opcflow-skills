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

const TIMEOUT_ERROR = "会话请求超时，请检查目标机器连接";
// One deadline per request, counted from when it enters the queue. The host is
// asked to stop the helper after 30s, but that dispatch is asynchronous, so
// the queue gate also waits this long after a launch before it stops waiting
// for the exec promise.
const DEADLINE_MS = 33000;

// A timer that outlives every view: closing the panel can neither cancel it
// nor leave a request waiting for ever. It is cancelled once it is not needed.
function detachedTimer(cx, ms, fire) {
  let active = true,
    task;
  const promise = new Promise((resolve, reject) => {
    task = cx.timer.after(
      ms,
      () => {
        if (active) fire(resolve, reject);
      },
      { owner: null },
    );
  });
  return {
    promise,
    cancel() {
      active = false;
      task?.cancel?.();
    },
  };
}

export function createBackend(exec) {
  return {
    async request(context, request, cx) {
      const machine = context.machine ?? null;
      const key = JSON.stringify(machine);
      const before = queues.get(key) ?? Promise.resolve();
      // The request and target are captured now, rather than after queue wait.
      const payload = JSON.stringify(request);
      // The deadline is also kept as a moment in time. A timer callback can be
      // delivered after the queue opens, so admission checks the clock as well.
      const expires = Date.now() + DEADLINE_MS;
      let abandoned = false,
        run;
      // The gate opens when this request's turn is over: once its command has
      // settled, or after the fallback period if the exec promise never does.
      // A caller that stops waiting never opens it early, so same-host
      // commands cannot overlap. It resolves to false when nothing was launched.
      const gate = before
        .catch(() => {})
        .then(async () => {
          // A request whose deadline passed in the queue never launches.
          if (abandoned || Date.now() >= expires) return false;
          const host = detachedTimer(cx, DEADLINE_MS, (resolve) => resolve());
          run = (async () => {
            try {
              const result = await exec(
                "sh",
                ["-c", LAUNCH, "sessions", "--request", payload],
                { on: machine, timeout: 30000 },
              );
              if (result.code !== 0)
                throw new Error(
                  (result.stderr || `helper 退出码 ${result.code}`).trim(),
                );
              return validateResponse(
                JSON.parse(result.stdout),
                JSON.parse(payload),
              );
            } finally {
              host.cancel();
            }
          })();
          // The gate only tracks completion; the caller reports the command's error.
          await Promise.race([run.catch(() => {}), host.promise]);
          return true;
        });
      // The tail always fulfills, so the cleanup below can never reject.
      const tail = gate.catch(() => {});
      queues.set(key, tail);
      tail.then(() => {
        if (queues.get(key) === tail) queues.delete(key);
      });
      const deadline = detachedTimer(cx, DEADLINE_MS, (_, reject) => {
        abandoned = true;
        reject(new Error(TIMEOUT_ERROR));
      });
      try {
        // The caller never waits past the deadline, in the queue or in the command.
        const launched = await Promise.race([gate, deadline.promise]);
        if (!launched) throw new Error(TIMEOUT_ERROR);
        return await run;
      } finally {
        deadline.cancel();
      }
    },
  };
}
