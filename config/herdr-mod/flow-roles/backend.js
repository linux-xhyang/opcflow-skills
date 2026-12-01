const SCHEMA_VERSION = 1;
const ROLES = Object.freeze([
  "coordinator", "researcher", "scope", "document", "developer", "reviewer", "tester",
]);
const AGENT_SOURCES = new Set(["project", "global-role", "global-default"]);
const MODEL_SOURCES = new Set(["project", "global-role", "agent-default", "cli-default"]);

function invalid(detail) {
  throw new Error(`角色配置响应不兼容（${detail}）；请更新目标机器上的 opc-agent-model`);
}

function isText(value) {
  return typeof value === "string" && value.length > 0;
}

function validateTarget(target, where) {
  if (!target || !isText(target.path) || !isText(target.canonical_path) ||
      typeof target.exists !== "boolean" || !(target.symlink === null || typeof target.symlink === "string") ||
      !(target.digest === null || isText(target.digest)))
    invalid(`${where} 无效`);
}

function validateConfigured(value, field, agents) {
  if (!value || !isText(value.kind)) invalid(`configured.${field} 缺失`);
  const kinds = field === "agent" ? ["inherit", "set"] : ["inherit", "native", "set"];
  if (!kinds.includes(value.kind)) invalid(`configured.${field}.kind 无效`);
  if (value.kind === "set") {
    if (!isText(value.value)) invalid(`configured.${field}.value 缺失`);
    if (field === "agent" && !agents.has(value.value)) invalid("configured.agent 未定义");
  } else if (Object.hasOwn(value, "value")) invalid(`configured.${field}.value 不应存在`);
}

export function validateResponse(data) {
  if (!data || data.schema_version !== SCHEMA_VERSION) invalid("schema_version 无效");
  if (!isText(data.workspace) || !["project", "global"].includes(data.scope)) invalid("scope/workspace 无效");
  if (!Array.isArray(data.agents) || !data.agents.length || data.agents.some((agent) => !isText(agent)))
    invalid("agents 无效");
  const agents = new Set(data.agents);
  if (agents.size !== data.agents.length) invalid("agents 重复");
  if (!Array.isArray(data.roles) || data.roles.length !== ROLES.length) invalid("roles 数量无效");
  const seen = new Set();
  for (const row of data.roles) {
    if (!row || !ROLES.includes(row.role) || seen.has(row.role)) invalid("role 缺失、未知或重复");
    seen.add(row.role);
    if (!isText(row.agent) || !agents.has(row.agent) || !isText(row.upper_agent) || !agents.has(row.upper_agent))
      invalid(`${row.role}.agent 无效`);
    if (!(row.model === null || isText(row.model)) || !(row.upper_model === null || isText(row.upper_model)))
      invalid(`${row.role}.model 无效`);
    if (!AGENT_SOURCES.has(row.agent_source) || !MODEL_SOURCES.has(row.model_source))
      invalid(`${row.role} 来源无效`);
    if (!row.configured) invalid(`${row.role}.configured 缺失`);
    validateConfigured(row.configured.agent, "agent", agents);
    validateConfigured(row.configured.model, "model", agents);
  }
  if (seen.size !== ROLES.length || ROLES.some((role) => !seen.has(role))) invalid("roles 成员不完整");
  validateTarget(data.target, "target");
  if (!data.revision || data.revision.scope !== data.scope || !Array.isArray(data.revision.dependencies))
    invalid("revision 无效");
  validateTarget(data.revision.target, "revision.target");
  if (!(data.backup_path === undefined || data.backup_path === null || isText(data.backup_path)))
    invalid("backup_path 无效");
  return data;
}

export function validateCatalogResponse(data, agent) {
  const statuses = ["available", "partial", "cached", "aliases", "unavailable"];
  if (!data || data.schema_version !== SCHEMA_VERSION || data.op !== "models" || data.agent !== agent ||
      !statuses.includes(data.status) || !isText(data.source) || typeof data.complete !== "boolean" ||
      !(data.freshness === null || data.freshness === undefined || typeof data.freshness === "string" || typeof data.freshness === "number") ||
      !(data.message === null || data.message === undefined || typeof data.message === "string") || !Array.isArray(data.models))
    invalid("model catalog 无效");
  const values = new Set();
  for (const item of data.models) {
    if (!item || !isText(item.label) || typeof item.selectable !== "boolean" || !["model", "alias"].includes(item.kind))
      invalid("model catalog entry 无效");
    if (item.selectable) {
      if (!isText(item.value) || values.has(item.value)) invalid("model catalog selector 无效或重复");
      values.add(item.value);
    } else if (item.value !== null) invalid("display-only model must not have selector");
  }
  return data;
}

async function invoke(exec, target, request, timeout) {
  if (!target?.workspace) throw new Error("当前 Space 没有源 workspace");
  const payload = JSON.stringify({ ...request, workspace: target.workspace });
  let result;
  try {
    result = await exec("opc-agent-model", ["config-json", "--request", payload], {
      on: target.machine ?? null, timeout,
    });
  } catch (error) {
    const host = target.machine ? `远端机器 ${target.machine}` : "本机";
    throw new Error(`${host} 无法运行 opc-agent-model / Python：${error}`);
  }
  if (result.code !== 0) {
    const detail = (result.stderr || result.stdout || `退出码 ${result.code}`).trim();
    throw new Error(`目标机器角色配置入口不可用：${detail}`);
  }
  try { return JSON.parse(result.stdout); }
  catch (error) { throw new Error(`目标机器返回了无效 JSON：${error.message}`); }
}

export function createBackend(exec) {
  return {
    async request(target, request) {
      return validateResponse(await invoke(exec, target, request, 30000));
    },
    async catalog(target, agent) {
      return validateCatalogResponse(await invoke(exec, target, { op: "models", agent }, 10000), agent);
    },
  };
}
