const SCHEMA_VERSION = 1;

function invalid(detail) {
  throw new Error(`specs 响应不兼容（${detail}）；请更新目标机器上的 opc-specs`);
}

function isText(value) {
  return typeof value === "string" && value.length > 0;
}

function isNullableText(value) {
  return value === null || value === undefined || isText(value);
}

function validateSpecEntry(entry) {
  if (!entry || !isText(entry.directory) || !isText(entry.name) ||
      typeof entry.active !== "boolean" || !isText(entry.path) || !isText(entry.index_path) ||
      !isNullableText(entry.branch) || !isText(entry.created_at) || !isText(entry.updated_at))
    invalid("spec 项无效");
}

function validateTrashEntry(entry) {
  if (!entry || !isText(entry.directory) || !isText(entry.name) || !isNullableText(entry.branch))
    invalid("回收站项无效");
}

export function validateResponse(data, request) {
  if (!data || data.schema_version !== SCHEMA_VERSION) invalid("schema_version 无效");
  if (data.op !== request.op) invalid("op 不匹配");
  const op = data.op;
  if (op === "list") {
    if (!isNullableText(data.root) || !isNullableText(data.git_branch) ||
        !isNullableText(data.active) || !Array.isArray(data.specs))
      invalid("list 字段无效");
    data.specs.forEach(validateSpecEntry);
  } else if (op === "trash") {
    if (!isNullableText(data.root) || !Array.isArray(data.items)) invalid("trash 字段无效");
    data.items.forEach(validateTrashEntry);
  } else if (op === "create" || op === "update") {
    validateSpecEntry(data.spec);
    if (!isNullableText(data.active)) invalid(`${op} active 无效`);
    if (op === "create" && !isText(data.root)) invalid("create root 无效");
  } else if (op === "activate" || op === "restore" || op === "delete") {
    if (!isNullableText(data.active) && op !== "delete") invalid(`${op} active 无效`);
    if (op === "delete" && !isText(data.deleted)) invalid("delete deleted 无效");
  } else if (op === "purge" || op === "index") {
    if (!isText(data.directory)) invalid(`${op} directory 无效`);
  }
  return data;
}

async function invoke(exec, target, request, timeout) {
  if (!target?.workspace) throw new Error("当前 Space 没有源 workspace");
  const payload = JSON.stringify({ ...request, workspace: target.workspace });
  let result;
  try {
    result = await exec("opc-specs", ["--request", payload], {
      on: target.machine ?? null, timeout,
    });
  } catch (error) {
    const host = target.machine ? `远端机器 ${target.machine}` : "本机";
    throw new Error(`${host} 无法运行 opc-specs / Python：${error}`);
  }
  if (result.code !== 0) {
    const detail = (result.stderr || result.stdout || `退出码 ${result.code}`).trim();
    throw new Error(`目标机器 specs 入口不可用：${detail}`);
  }
  try { return JSON.parse(result.stdout); }
  catch (error) { throw new Error(`目标机器返回了无效 JSON：${error.message}`); }
}

export function createBackend(exec) {
  return {
    async request(target, request) {
      return validateResponse(await invoke(exec, target, request, 30000), request);
    },
  };
}
