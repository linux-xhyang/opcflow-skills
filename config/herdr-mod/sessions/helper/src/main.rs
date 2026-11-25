mod adapters;
mod rpc;

use adapters::{ForkRequest, Mutation, Registry, SessionQuery};
use anyhow::{bail, Context, Result};
use clap::Parser;
use hopback::query;
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    os::unix::{fs::PermissionsExt, io::AsRawFd},
    path::{Path, PathBuf},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const SCHEMA: u32 = 1;
#[derive(Parser)]
#[command(
    version,
    about = "Herdr Sessions: local-to-host JSON API, no Python runtime"
)]
struct Cli {
    #[arg(long)]
    request: String,
}

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Request {
    op: String,
    query: String,
    agent: String,
    roots: Vec<String>,
    archived: bool,
    include_hidden: bool,
    refresh: bool,
    offset: usize,
    limit: Option<usize>,
    id: String,
    action: String,
    title: String,
    to: String,
    dry_run: bool,
    operation_id: String,
    cwd: String,
    exact_roots: bool,
    latest: bool,
    resumable: bool,
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64
}
fn home() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| ".".into()))
}
fn agent_home(var: &str, fallback: &str) -> PathBuf {
    std::env::var_os(var)
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(fallback))
}
fn state_dir() -> PathBuf {
    if let Some(path) = std::env::var_os("HERDR_SESSIONS_STATE") {
        return PathBuf::from(path);
    }
    let profile = [
        "HOME",
        "TRAE_HOME",
        "TRAECLI_HOME",
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "GROK_HOME",
    ]
    .map(|key| format!("{key}={}", std::env::var(key).unwrap_or_default()))
    .join("\n");
    let hash = format!("{:x}", Sha256::digest(profile.as_bytes()));
    std::env::var_os("XDG_CACHE_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| home().join(".cache"))
        .join("herdr-sessions")
        .join(&hash[..16])
}

// All helper processes for the same host/profile serialize index and writes.
// The kernel releases flock after crash; no stale-lock deletion is required.
fn lock(dir: &Path) -> Result<File> {
    fs::create_dir_all(dir)?;
    fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
    let file = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(dir.join("lock"))?;
    fs::set_permissions(dir.join("lock"), fs::Permissions::from_mode(0o600))?;
    anyhow::ensure!(
        unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX) } == 0,
        "索引锁失败"
    );
    Ok(file)
}

fn within(cwd: &str, roots: &[String]) -> bool {
    if roots.is_empty() {
        return true;
    }
    fn normalized(path: &Path) -> PathBuf {
        if let Ok(real) = fs::canonicalize(path) {
            return real;
        }
        let mut output = PathBuf::new();
        for part in path.components() {
            match part {
                std::path::Component::CurDir => (),
                std::path::Component::ParentDir => {
                    output.pop();
                }
                _ => output.push(part.as_os_str()),
            }
        }
        output
    }
    let path = normalized(Path::new(cwd));
    !cwd.is_empty()
        && roots
            .iter()
            .any(|root| !root.is_empty() && path.starts_with(normalized(Path::new(root))))
}

fn parsed(raw: &str, registry: &Registry) -> (query::ParsedQuery, Vec<String>, Vec<String>) {
    let spans = query::keyword_spans(raw);
    let mut text = raw.to_owned();
    let mut includes = Vec::new();
    let mut excludes = Vec::new();
    for span in spans.into_iter().rev() {
        if span.keyword == query::Keyword::Agent {
            let value = raw[span.value_start..span.end]
                .trim_matches(['\'', '"'])
                .to_lowercase();
            let list = if span.negated {
                &mut excludes
            } else {
                &mut includes
            };
            list.extend(value.split(',').map(|name| registry.canonical_agent(name)));
            text.replace_range(span.start..span.end, "");
        }
    }
    (query::parse_query(&text, now()), includes, excludes)
}

fn matches_roots(cwd: &str, req: &Request) -> bool {
    within(cwd, &req.roots)
        && (!req.exact_roots
            || req
                .roots
                .iter()
                .any(|root| Path::new(root) == Path::new(cwd)))
}

fn list(req: &Request, registry: &mut Registry) -> Result<Value> {
    let warnings = if req.refresh {
        registry.refresh(req.archived)
    } else {
        Vec::new()
    };
    let (q, includes, excludes) = parsed(&req.query, registry);
    let query = SessionQuery {
        text: q.text.clone(),
        archived: req.archived,
        include_hidden: req.include_hidden,
        dirs_include: q.filters.dirs_include,
        dirs_exclude: q.filters.dirs_exclude,
        date_after: q.filters.date_after,
        date_before: q.filters.date_before,
        date_negated: q.filters.date_negated,
    };
    let agent = registry.canonical_agent(&req.agent);
    let mut rows = registry
        .query(&query)?
        .into_iter()
        .filter(|record| {
            (agent.is_empty() || agent == "all" || agent == record.cli)
                && (includes.is_empty() || includes.contains(&record.cli))
                && !excludes.contains(&record.cli)
                && matches_roots(&record.cwd, req)
                && (!req.resumable || record.capabilities.resume)
        })
        .collect::<Vec<_>>();
    if q.text.is_empty() {
        rows.sort_by_key(|r| {
            (
                std::cmp::Reverse(!req.latest && r.pinned),
                std::cmp::Reverse(r.mtime.unwrap_or(0)),
                r.cli.clone(),
                r.id.clone(),
            )
        });
    } else {
        rows.sort_by_key(|r| !r.pinned);
    }
    let total = rows.len();
    let limit = req.limit.unwrap_or(60).clamp(1, 100);
    let page = rows
        .into_iter()
        .skip(req.offset)
        .take(limit)
        .map(|record| record.summary())
        .collect::<Vec<_>>();
    let end = req.offset + page.len();
    Ok(
        json!({"schema_version":SCHEMA,"sessions":page,"warnings":warnings,"meta":{"total":total,"offset":req.offset,"limit":limit,"next_offset":if end<total{Some(end)}else{None}},"providers":registry.providers()}),
    )
}

fn execute(req: &Request) -> Result<Value> {
    match req.op.as_str() {
        "probe" => {
            return Ok(
                json!({"schema_version":SCHEMA,"version":env!("CARGO_PKG_VERSION"),"hopback_commit":"a9e57b60388512bd53329a9ecb9e39fc665aa24a","platform":std::env::consts::OS,"arch":std::env::consts::ARCH,"python":false}),
            )
        }
        "directory" => {
            return Ok(
                json!({"schema_version":SCHEMA,"exists":!req.cwd.is_empty() && Path::new(&req.cwd).is_dir()}),
            )
        }
        _ => (),
    }
    let dir = state_dir();
    let _lock = lock(&dir)?;
    let mut registry = Registry::open(&dir)?;
    match req.op.as_str() {
        "list" => list(req, &mut registry),
        "continue" => {
            anyhow::ensure!(
                Path::new(&req.cwd).is_absolute(),
                "Continue 需要目标机器上的绝对目录"
            );
            if req.refresh {
                let _ = list(
                    &Request {
                        refresh: true,
                        limit: Some(1),
                        ..Default::default()
                    },
                    &mut registry,
                )?;
            }
            for root in Path::new(&req.cwd).ancestors() {
                let data = list(
                    &Request {
                        roots: vec![root.to_string_lossy().into()],
                        exact_roots: true,
                        latest: true,
                        resumable: true,
                        limit: Some(1),
                        ..Default::default()
                    },
                    &mut registry,
                )?;
                if let Some(session) = data["sessions"].as_array().and_then(|s| s.first()) {
                    return Ok(json!({"schema_version":SCHEMA,"session":session}));
                }
            }
            Ok(json!({"schema_version":SCHEMA,"session":null}))
        }
        "mutate" => {
            registry.mutate(&Mutation {
                agent: &req.agent,
                id: &req.id,
                action: &req.action,
                title: &req.title,
            })?;
            Ok(json!({"schema_version":SCHEMA,"action":req.action,"id":req.id,"agent":req.agent}))
        }
        "fork" => registry.fork(&ForkRequest {
            agent: &req.agent,
            id: &req.id,
            to: &req.to,
            dry_run: req.dry_run,
            operation_id: &req.operation_id,
        }),
        _ => bail!("未知操作 {}", req.op),
    }
}

fn main() {
    // Isolate this process group before starting RPC children. Deadline kills
    // only this helper and its children, even if the client disappears.
    unsafe {
        libc::setpgid(0, 0);
    }
    let group = std::process::id() as i32;
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(28));
        unsafe {
            libc::kill(-group, libc::SIGKILL);
        }
        std::process::exit(124);
    });
    let cli = Cli::parse();
    match serde_json::from_str::<Request>(&cli.request)
        .context("request JSON 无效")
        .and_then(|req| execute(&req))
    {
        Ok(value) => {
            if let Err(e) = hopback::output::print_json(&value) {
                eprintln!("{e}");
                std::process::exit(1);
            }
        }
        Err(error) => {
            eprintln!("{error:#}");
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn root_filter_retains_path_boundaries() {
        assert!(within("/work/api/src", &["/work/api".into()]));
        assert!(!within("/work/api-old", &["/work/api".into()]));
        assert!(!within("", &["/work/api".into()]));
        assert!(within("/work", &["/".into()]));
    }
    #[test]
    fn query_aliases_resolve_through_registry() {
        let dir = tempfile::tempdir().unwrap();
        let registry = Registry::open(dir.path()).unwrap();
        let (q, includes, excludes) =
            parsed("agent:trae -agent:codex dir:api date:<2d task", &registry);
        assert_eq!(includes, vec!["traex"]);
        assert_eq!(excludes, vec!["codex"]);
        assert_eq!(q.text, "task");
    }
}
