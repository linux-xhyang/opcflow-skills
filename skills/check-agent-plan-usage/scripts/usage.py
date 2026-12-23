#!/usr/bin/env python3
"""查询 Agent Plan 企业版实时额度并打印到 stdout（单文件独立脚本，只读，不写任何表格）。

链路：
  bytedcli 取 ByteCloud JWT
    -> byted-arkcli plans get-seat-info
    -> byted-arkcli usage plan --mode all （基础月额 windows + 加油包 booster）
    -> stdout 打印 JSON（raw 用量字段 + title + summary）

展示优先级（可在 TIERS / BOOSTER_TIERS 改文案）：
  1. 基础月额 remaining > 0：只显示月额，不提加油包；
  2. 月额耗尽且有加油包余额：显示加油包（标题展示「已烧」额度）；
  3. 加油包也耗尽：双池耗尽文案；
  4. 月额耗尽且没有加油包：月粮断供文案。

不需要配置文件，也不需要任何飞书多维表字段。
仅依赖 Python 3.8+ 标准库。用法：
  python3 usage.py
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal, ROUND_HALF_UP

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BEIJING = dt.timezone(dt.timedelta(hours=8))

# 站点与方舟套餐页地址的默认值（没有配置文件，固定写死）。
DEFAULT_SITE = "cn"
DEFAULT_ARK_URL = "https://ark.bytedance.net/subscription/agent-plan-enterprise"

# ---------------------------------------------------------------------------
# 文案配置：想改话术，只改这里即可（emoji / tag / flavor）。
# upper = 该档的剩余比例上限，pct < upper 时落入此档；0% 走 EXHAUSTED。
# ---------------------------------------------------------------------------
TIERS = [
    {"upper": 5,   "emoji": "🔥", "tag": "即将断粮", "flavor": "见底预警，省着点烧，撑到重置"},
    {"upper": 20,  "emoji": "😰", "tag": "电量告急", "flavor": "余量不多，优先留给关键任务"},
    {"upper": 50,  "emoji": "🥺", "tag": "消耗过半", "flavor": "开始留意用量，别太浪"},
    {"upper": 80,  "emoji": "😊", "tag": "余粮充足", "flavor": "节奏稳健，可持续输出"},
    {"upper": 101, "emoji": "🥳", "tag": "粮草满仓", "flavor": "额度充裕，放开手脚造"},
]
EXHAUSTED = {"emoji": "🫠", "tag": "额度耗尽", "flavor": "已经空血，等待重置或续费"}

# 月额耗尽、改烧加油包时的文案（打工人梗；标题展示加油包「已烧」）。
BOOSTER_TIERS = [
    {"upper": 5,   "emoji": "🔥", "tag": "打工额度见底", "flavor": "加油包也快烧穿了，再烧就要卖身打工"},
    {"upper": 20,  "emoji": "😰", "tag": "钱包告急", "flavor": "付费打工余额不足，优先干正事"},
    {"upper": 50,  "emoji": "🥺", "tag": "钱包在滴血", "flavor": "加油包已烧掉一半，每一行代码都是钱"},
    {"upper": 80,  "emoji": "😊", "tag": "自费加班中", "flavor": "月粮已光，靠加油包续命，还能再战三百回合"},
    {"upper": 101, "emoji": "💸", "tag": "付费打工", "flavor": "基础包已烧光，加油包到位，自费打工火力全开"},
]
BOOSTER_EXHAUSTED = {"emoji": "🫠", "tag": "打工破产", "flavor": "月粮和加油包都烧光了，打工生涯暂时结束"}
NO_BOOSTER = {"emoji": "🫠", "tag": "月粮断供", "flavor": "基础月额已烧完，还没囤加油包"}


class UsageError(Exception):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# 可执行文件定位（可用环境变量 BYTEDCLI_BIN / ARK_CLI_BIN 覆盖）
# ---------------------------------------------------------------------------
def find_bytedcli():
    override = os.environ.get("BYTEDCLI_BIN")
    if override and os.path.isfile(override):
        return override
    found = shutil.which("bytedcli")
    if found:
        return found
    candidate = os.path.expanduser("~/.local/bin/bytedcli")
    if os.path.isfile(candidate):
        return candidate
    raise UsageError("找不到 bytedcli，请先安装并执行 `bytedcli auth login`", "binary_missing")


def find_ark_cli():
    override = os.environ.get("ARK_CLI_BIN")
    if override:
        p = os.path.expanduser(override)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
        raise UsageError(f"指定的 ark 二进制不可用: {override}", "binary_missing")
    local = os.path.join(SCRIPT_DIR, "bin", "byted-arkcli")
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return local
    found = shutil.which("byted-arkcli")
    if found:
        return found
    raise UsageError(
        "找不到 byted-arkcli。可运行 install.sh 自动下载，或 `npm i -g @byted-aml/ark-cli`",
        "binary_missing",
    )


# ---------------------------------------------------------------------------
# 子进程
# ---------------------------------------------------------------------------
ENV_PASSTHROUGH = (
    "PATH", "LANG", "LC_ALL", "TMPDIR", "HOME",
    "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
    "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
)


def run_cmd(argv, env=None, timeout=60):
    try:
        return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise UsageError(f"命令超时: {argv[0]}", "timeout") from None
    except FileNotFoundError:
        raise UsageError(f"找不到可执行文件: {argv[0]}", "binary_missing") from None


def get_jwt():
    """优先用环境里现成的 JWT；否则用 bytedcli 换取（会自动刷新）。"""
    env_jwt = os.environ.get("BYTECLOUD_CLI_JWT_TOKEN") or os.environ.get("BYTECLOUD_JWT_TOKEN")
    if env_jwt:
        return env_jwt.strip()
    proc = run_cmd([find_bytedcli(), "--json", "auth", "get-bytecloud-jwt-token"], timeout=30)
    if proc.returncode != 0:
        raise UsageError("获取 ByteCloud JWT 失败：" + (proc.stderr or proc.stdout)[:300], "jwt")
    try:
        jwt = json.loads(proc.stdout)["data"]["jwt"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise UsageError("JWT 响应解析失败", "jwt") from None
    if not jwt:
        raise UsageError("JWT 为空，bytedcli 登录可能已过期，请重新 `bytedcli auth login`", "jwt")
    return jwt


def ark_env(jwt):
    env = {}
    for key in ENV_PASSTHROUGH:
        if os.environ.get(key):
            env[key] = os.environ[key]
    env["BYTECLOUD_CLI_JWT_TOKEN"] = jwt
    env["ARKCLI_NO_UPDATE_NOTIFIER"] = "1"
    env["ARKCLI_BINARY_ONLY"] = "1"
    ark_home = os.path.join(SCRIPT_DIR, ".ark-home")
    os.makedirs(ark_home, exist_ok=True)
    env["HOME"] = ark_home
    return env


def ark_json(args, jwt):
    proc = run_cmd([find_ark_cli(), *args, "--format", "json"], env=ark_env(jwt), timeout=45)
    if proc.returncode != 0:
        combined = (proc.stderr or "") + (proc.stdout or "")
        low = combined.lower()
        if any(k in low for k in ("not logged in", "jwt unavailable", "unauthorized", "invalid token")):
            raise UsageError("Ark 登录态失效，请刷新 bytedcli 登录后重试", "login_expired")
        raise UsageError("arkcli 调用失败: " + combined[:300], "arkcli")
    try:
        return json.loads(proc.stdout.strip())
    except json.JSONDecodeError:
        raise UsageError("arkcli 返回非 JSON", "invalid_response") from None


# ---------------------------------------------------------------------------
# 解析与格式化
# ---------------------------------------------------------------------------
def dec(value):
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def money(d):
    return format(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def beijing_dt(value):
    if not value:
        return None
    try:
        v = float(value)
        if v > 1e12:
            v /= 1000.0
        return dt.datetime.fromtimestamp(v, BEIJING)
    except (ValueError, TypeError, OSError):
        return None


def tier_for(pct, table=None, exhausted=None):
    table = table or TIERS
    exhausted = exhausted or EXHAUSTED
    if pct is None:
        return {"emoji": "🤔", "tag": "状态未知", "flavor": "暂未取到额度"}
    if pct <= 0:
        return exhausted
    for tier in table:
        if pct < Decimal(tier["upper"]):
            return tier
    return table[-1]


def booster_tier_for(pct):
    return tier_for(pct, BOOSTER_TIERS, BOOSTER_EXHAUSTED)


def parse_windows(usage):
    out = []
    for row in usage.get("windows") or []:
        quota, used, remaining = dec(row.get("quota_amount")), dec(row.get("used_amount")), dec(row.get("remaining_amount"))
        if quota is None or quota <= 0 or remaining is None:
            continue
        out.append({
            "level": row.get("level"),
            "quota": quota, "used": used, "remaining": remaining,
            "rem_pct": remaining * 100 / quota,
            "used_pct": (used * 100 / quota) if used is not None else None,
            "reset_at": beijing_dt(row.get("reset_time")),
        })
    seen, unique = set(), []
    for w in out:  # monthly 与 subscribe_window 常完全相同，去重
        key = (w["quota"], w["used"], w["remaining"], w["reset_at"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(w)
    return unique


def parse_booster(raw):
    if not isinstance(raw, dict):
        return None
    total, remaining = dec(raw.get("total_amount")), dec(raw.get("remaining_amount"))
    if total is None or remaining is None:
        return None
    used = dec(raw.get("used_amount"))
    if used is None:
        used = total - remaining
    return {
        "total": total, "remaining": remaining, "used": used,
        "pct": (remaining * 100 / total) if total > 0 else Decimal(0),
        "package_count": raw.get("package_count"),
    }


def updated_str(now):
    return now.strftime("%m-%d %H:%M")


def format_base(w, now, force_exhausted=False):
    pct = Decimal(0) if force_exhausted else w["rem_pct"]
    tier = EXHAUSTED if force_exhausted or w["remaining"] <= 0 else tier_for(w["rem_pct"])
    reset_str = w["reset_at"].strftime("%Y-%m-%d %H:%M") if w["reset_at"] else "未知"
    pct_str = pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    used_pct_str = f"{w['used_pct'].quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%" if w["used_pct"] is not None else "未知"
    title = f"{tier['emoji']} Agent Plan {tier['tag']} · 余 {money(w['remaining'])} USD"
    summary = (
        f"{tier['flavor']}｜剩余 {pct_str}% · 已用 {money(w['used'])} / {money(w['quota'])} USD（{used_pct_str}）"
        f" · {reset_str} 重置 · {updated_str(now)} 更新"
    )
    raw = {"remaining": money(w["remaining"]), "rem_pct": str(pct_str),
           "used": money(w["used"]), "quota": money(w["quota"]), "reset": reset_str}
    return title, summary, raw


def format_booster(b, now):
    """月额耗尽、正在烧加油包：标题显示「已烧」而非剩余。"""
    tier = booster_tier_for(b["pct"])
    pct_str = b["pct"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    title = f"{tier['emoji']} Agent Plan {tier['tag']} · 加油包已烧 {money(b['used'])} USD"
    pkg = f" · {b['package_count']} 个包" if b.get("package_count") not in (None, "", 0) else ""
    summary = (
        f"{tier['flavor']}｜月额已空，进入付费打工模式 · 加油包剩余 {pct_str}% "
        f"{money(b['remaining'])} / {money(b['total'])} USD（已烧 {money(b['used'])}{pkg}）"
        f" · {updated_str(now)} 更新"
    )
    raw = {"remaining": money(b["remaining"]), "rem_pct": str(pct_str),
           "used": money(b["used"]), "quota": money(b["total"]), "packages": b.get("package_count")}
    return title, summary, raw


def format_no_booster(base, now):
    reset_full = base["reset_at"].strftime("%Y-%m-%d %H:%M") if base["reset_at"] else "未知"
    reset_md = base["reset_at"].strftime("%m-%d") if base["reset_at"] else "重置日"
    title = f"{NO_BOOSTER['emoji']} Agent Plan {NO_BOOSTER['tag']} · {reset_md} 开饭"
    summary = (
        f"基础月额 {money(base['quota'])} USD 已烧完，还没囤加油包"
        f"｜{reset_full} 重置开饭；等不及可去方舟控制台加个餐 · {updated_str(now)} 更新"
    )
    raw = {"remaining": "0.00", "rem_pct": "0.00", "used": money(base["used"]),
           "quota": money(base["quota"]), "reset": reset_full}
    return title, summary, raw


def format_both_exhausted(base, booster, now):
    reset_full = base["reset_at"].strftime("%Y-%m-%d %H:%M") if base["reset_at"] else "未知"
    title = f"{BOOSTER_EXHAUSTED['emoji']} Agent Plan {BOOSTER_EXHAUSTED['tag']} · 等开饭/充钱"
    summary = (
        f"{BOOSTER_EXHAUSTED['flavor']}｜月额 {money(base['quota'])}、加油包 {money(booster['total'])} USD 全烧光"
        f" · 月额 {reset_full} 重置开饭，或现在充一包继续打工 · {updated_str(now)} 更新"
    )
    raw = {"remaining": "0.00", "rem_pct": "0.00", "used": money(booster["used"]),
           "quota": money(booster["total"]), "reset": reset_full, "packages": booster.get("package_count")}
    return title, summary, raw


def build_payload():
    jwt = get_jwt()
    seat = ark_json(["plans", "get-seat-info"], jwt)
    seat_id = seat.get("seat_id")
    site = seat.get("control_plane") or DEFAULT_SITE
    if not seat_id:
        raise UsageError("未取到 seat_id（当前账号可能没有 Agent Plan 席位）", "no_seat")
    if site not in ("cn", "i18n-bd"):
        raise UsageError(f"暂不支持的站点: {site}", "site")
    usage = ark_json(["usage", "plan", "--mode", "all", "--site", site, "--seat-id", str(seat_id)], jwt)
    windows = parse_windows(usage)
    if not windows:
        raise UsageError("usage 中没有可用额度窗口", "no_windows")
    booster = parse_booster(usage.get("booster"))
    base = min(windows, key=lambda x: x["rem_pct"])
    now = dt.datetime.now(BEIJING)

    if base["remaining"] > 0:
        title, summary, raw, pool = *format_base(base, now), "base"
    elif booster is not None and booster["total"] > 0 and booster["remaining"] > 0:
        title, summary, raw, pool = *format_booster(booster, now), "booster"
    elif booster is not None and booster["total"] > 0:
        title, summary, raw, pool = *format_both_exhausted(base, booster, now), "both_exhausted"
    else:
        title, summary, raw, pool = *format_no_booster(base, now), "no_booster"

    raw["pool"] = pool
    raw["booster_remaining"] = money(booster["remaining"]) if booster else None
    return {"title": title, "summary": summary, "raw": raw}


def main():
    try:
        payload = build_payload()
        out = dict(payload["raw"])
        out["title"] = payload["title"]
        out["summary"] = payload["summary"]
        print(json.dumps(out, ensure_ascii=False, indent=2))
    except UsageError as exc:
        print(json.dumps({"ok": False, "error": exc.code, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": type(exc).__name__, "message": str(exc)[:300]},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
