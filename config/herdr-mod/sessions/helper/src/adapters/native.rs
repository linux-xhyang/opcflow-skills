use super::{AgentAdapter, ForkRequest, IndexedSession, Mutation, Provider, SessionRecord};
use crate::{agent_home, home, now, SCHEMA};
use anyhow::{bail, Context, Result};
use hopback::{
    adapters, bridge,
    config::AgentId,
    index, launcher,
    model::{ForkLink, ForkMode, PermissionPolicy, Session, SessionKey},
    output::{ResumeContext, SessionOutput},
    store::Store,
};
use serde_json::{json, Value};
use std::{
    fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
};

struct NativeEngine {
    store: Store,
    snapshot_cache: Option<Vec<IndexedSession>>,
}
impl NativeEngine {
    pub fn open(dir: &Path) -> Result<Self> {
        Ok(Self {
            store: Store::open(&dir.join("hopback.db"))?,
            snapshot_cache: None,
        })
    }
}
impl NativeEngine {
    fn refresh(&mut self, archived: bool) -> Result<()> {
        self.snapshot_cache = None;
        if !archived {
            index::index_with(&mut self.store, native_adapters(), false, None)?;
        }
        Ok(())
    }
    fn cached(&mut self, archived: bool, agent: AgentId) -> Result<Vec<IndexedSession>> {
        if archived {
            return Ok(Vec::new());
        }
        if self.snapshot_cache.is_none() {
            self.snapshot_cache = Some(
                self.store
                    .list_records(true)?
                    .into_iter()
                    .map(|row| {
                        Ok(IndexedSession {
                            record: SessionRecord::from_value(base_row(&row))?,
                            content: row.session.content.clone(),
                        })
                    })
                    .collect::<Result<Vec<_>>>()?,
            );
        }
        Ok(self
            .snapshot_cache
            .as_ref()
            .unwrap()
            .iter()
            .filter(|row| row.record.cli == agent.as_str())
            .cloned()
            .collect())
    }
    fn mutate(&mut self, req: &Mutation<'_>) -> Result<()> {
        self.snapshot_cache = None;
        let store = &mut self.store;
        let agent = AgentId::resolve(&req.agent).context("未知 agent")?;
        let key = SessionKey::new(agent, req.id);
        let record = store
            .get_record(&key)?
            .context("缓存中没有该会话，请先刷新")?;
        match req.action {
            "delete" => {
                let root = deletable_root(&record.session).context("该数据源不支持日志回收删除")?;
                let source = Path::new(record.session.source_path.as_deref().unwrap());
                anyhow::ensure!(
                    fs::symlink_metadata(source)?.is_file(),
                    "只允许回收普通日志文件"
                );
                let deleted = root.join(".deleted");
                if !deleted.exists() {
                    fs::create_dir(&deleted)?;
                }
                anyhow::ensure!(
                    fs::symlink_metadata(&deleted)?.is_dir(),
                    "回收目录不能是符号链接"
                );
                fs::set_permissions(&deleted, fs::Permissions::from_mode(0o700))?;
                let target = deleted.join(format!(
                    "{}.deleted-{}",
                    source.file_name().unwrap().to_string_lossy(),
                    uuid::Uuid::new_v4()
                ));
                fs::rename(source, &target)?;
                store.delete_sessions(agent, &[req.id.to_owned()])?;
            }
            _ => bail!("该 agent 不支持 {}", req.action),
        }
        Ok(())
    }
    fn fork(&mut self, request: &ForkRequest<'_>) -> Result<Value> {
        self.snapshot_cache = None;
        native_fork(request, &mut self.store)
    }
}

fn native_adapters() -> Vec<Box<dyn adapters::Adapter>> {
    let mut all = adapters::registry::all();
    if std::env::var_os("CODEX_HOME").is_some() {
        all.retain(|a| a.id() != AgentId::Codex);
        let root = agent_home("CODEX_HOME", ".codex");
        all.push(Box::new(adapters::codex::CodexAdapter::with_paths(
            root.join("sessions"),
            root.join("session_index.jsonl"),
        )));
    }
    if std::env::var_os("CLAUDE_CONFIG_DIR").is_some() {
        all.retain(|a| a.id() != AgentId::Claude);
        all.push(Box::new(
            adapters::claude::ClaudeAdapter::with_sessions_dir(
                agent_home("CLAUDE_CONFIG_DIR", ".claude").join("projects"),
            ),
        ));
    }
    // hb's recursive JSONL walkers don't exclude the existing .deleted bin.
    // Our delete renames to a non-jsonl extension so it won't be re-indexed.
    all
}

fn base_row(record: &hopback::store::sessions::SessionRecord) -> Value {
    let mut row = serde_json::to_value(SessionOutput::new(
        record,
        ResumeContext {
            flag_yolo: false,
            policy: Some(PermissionPolicy::AlwaysNormal),
        },
    ))
    .unwrap();
    let s = &record.session;
    row["cli"] = json!(s.agent.as_str());
    row["cwd"] = json!(s.directory);
    row["createdAt"] = json!(s.timestamp);
    // Shared-database mtimes are not per-session activity times.
    let adapter = adapters::registry::all()
        .into_iter()
        .find(|a| a.id() == s.agent);
    let activity = adapter
        .as_ref()
        .filter(|a| a.mtime_is_per_session())
        .map(|_| s.mtime / 1_000_000_000);
    row["updatedAt"] = activity.map_or(Value::Null, |t| json!(t));
    row["mtime"] = json!(activity.unwrap_or(s.timestamp));
    row["timeKind"] = json!(if activity.is_some() {
        "updated"
    } else {
        "created"
    });
    row["backend"] = json!("hopback");
    row["path"] = json!(s.source_path);
    let mut forks: Vec<&str> = bridge::translated_targets(s.agent)
        .into_iter()
        .map(|a| a.as_str())
        .collect();
    if launcher::can_fork(s) {
        forks.insert(0, s.agent.as_str());
    }
    row["capabilities"] = json!({"resume":!row["resume_command"].as_array().unwrap().is_empty(),"metadata":true,"delete":deletable_root(s).is_some(),"archive":false,"fork":forks,"search":"messages"});
    row
}

fn deletable_root(s: &Session) -> Option<PathBuf> {
    let root = match s.agent {
        AgentId::Codex => agent_home("CODEX_HOME", ".codex").join("sessions"),
        AgentId::Claude => agent_home("CLAUDE_CONFIG_DIR", ".claude").join("projects"),
        AgentId::Grok => agent_home("GROK_HOME", ".grok").join("sessions"),
        AgentId::Pi => home().join(".pi/agent/sessions"),
        _ => return None,
    };
    let path = Path::new(s.source_path.as_deref()?);
    if path.extension()?.to_str()? != "jsonl" {
        return None;
    }
    let canonical = fs::canonicalize(path).ok()?;
    let root = fs::canonicalize(root).ok()?;
    if !canonical.starts_with(&root) || fs::symlink_metadata(path).ok()?.file_type().is_symlink() {
        return None;
    }
    Some(root)
}

fn native_fork(req: &ForkRequest<'_>, store: &mut Store) -> Result<Value> {
    let agent = AgentId::resolve(&req.agent).context("该 agent 不支持 fork")?;
    let target = AgentId::resolve(&req.to).context("未知 fork 目标")?;
    let parent = store
        .get_record(&SessionKey::new(agent, req.id))?
        .context("找不到源会话")?
        .session;
    let mut child = None;
    let command;
    let mode;
    let mut warnings = Vec::new();
    if target != agent {
        let result = bridge::translated_fork(
            &parent,
            target,
            &bridge::BridgeOptions {
                dry_run: req.dry_run,
                codex_home: std::env::var_os("CODEX_HOME").map(PathBuf::from),
                claude_home: std::env::var_os("CLAUDE_CONFIG_DIR").map(PathBuf::from),
                ..Default::default()
            },
        )?;
        command = launcher::resume_argv(&result.target_session, false)?;
        child = Some(result.target_session);
        mode = ForkMode::Translated;
        warnings = result.warnings;
    } else {
        let id = (agent == AgentId::Claude).then(|| uuid::Uuid::new_v4().to_string());
        command = launcher::fork_argv(&parent, id.as_deref(), None, false)?;
        if let Some(id) = id {
            let mut s = parent.clone();
            s.id = id;
            s.timestamp = now();
            s.source_path = None;
            child = Some(s);
        }
        mode = ForkMode::Native;
    }
    if !req.dry_run {
        if let Some(ref child) = child {
            if mode == ForkMode::Translated {
                store.upsert_sessions(std::slice::from_ref(child))?;
            }
        }
        store.insert_fork_link(&ForkLink {
            fork_session_id: child.as_ref().map(|s| s.id.clone()),
            parent_session_id: parent.id.clone(),
            parent_agent: agent,
            fork_agent: target,
            mode,
            directory: parent.directory.clone(),
            created: now(),
        })?;
    }
    let session = child.map(|s| {
        base_row(&hopback::store::sessions::SessionRecord {
            original_title: s.title.clone(),
            session: s,
            pinned: false,
            hidden: false,
            forked_from: Some(parent.key()),
        })
    });
    let result = json!({"schema_version":SCHEMA,"mode":mode.as_str(),"dry_run":req.dry_run,"created":mode==ForkMode::Translated && !req.dry_run,"session":session,"cwd":parent.directory,"launch_command":command,"warnings":warnings,"operation_id":req.operation_id});
    Ok(result)
}

use std::{cell::RefCell, rc::Rc};

/// One AgentAdapter instance per CLI. All native instances share the vendor
/// engine, but each exposes records and operations for exactly one provider.
pub struct NativeAgentAdapter {
    agent: AgentId,
    engine: Rc<RefCell<NativeEngine>>,
}

pub fn agent_adapters(dir: &Path) -> Result<Vec<Box<dyn AgentAdapter>>> {
    let engine = Rc::new(RefCell::new(NativeEngine::open(dir)?));
    Ok(AgentId::ALL
        .iter()
        .map(|agent| {
            Box::new(NativeAgentAdapter {
                agent: *agent,
                engine: engine.clone(),
            }) as Box<dyn AgentAdapter>
        })
        .collect())
}
impl AgentAdapter for NativeAgentAdapter {
    fn provider(&self) -> Provider {
        Provider {
            id: self.agent.as_str(),
            aliases: &[],
        }
    }
    fn refresh_group(&self) -> &'static str {
        "hopback-formats"
    }
    fn scan(&mut self, archived: bool, refresh: bool) -> Result<Vec<IndexedSession>> {
        let mut engine = self.engine.borrow_mut();
        if refresh {
            engine.refresh(archived)?;
        }
        engine.cached(archived, self.agent)
    }
    fn mutate_native(&mut self, mutation: &Mutation<'_>) -> Result<()> {
        anyhow::ensure!(
            mutation.agent == self.agent.as_str(),
            "agent 操作身份不一致"
        );
        self.engine.borrow_mut().mutate(mutation)
    }
    fn fork(&mut self, request: &ForkRequest<'_>) -> Result<Value> {
        anyhow::ensure!(
            request.agent == self.agent.as_str(),
            "agent Fork 身份不一致"
        );
        self.engine.borrow_mut().fork(request)
    }
}
