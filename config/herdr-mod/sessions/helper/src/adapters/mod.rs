//! Session-level adapters. Transport/format knowledge stays behind this trait.
mod agent;
mod hopback;
mod native;
mod shared_index;
mod trae;
pub use agent::AgentAdapter;

use anyhow::{bail, Context, Result};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::{collections::HashMap, path::Path};

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Capabilities {
    pub resume: bool,
    pub metadata: bool,
    pub delete: bool,
    pub archive: bool,
    pub fork: Vec<String>,
    pub search: String,
}

/// Mandatory fields shared by every adapter; provider-specific display fields
/// are preserved for wire compatibility. No caller has to decode a native log.
#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct SessionRecord {
    pub id: String,
    pub cli: String,
    pub agent: String,
    pub backend: String,
    pub title: String,
    #[serde(default)]
    pub original_title: String,
    pub cwd: String,
    #[serde(default)]
    pub pinned: bool,
    #[serde(default)]
    pub hidden: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub archived: Option<bool>,
    #[serde(default, rename = "createdAt")]
    pub created_at: Option<i64>,
    #[serde(default, rename = "updatedAt")]
    pub updated_at: Option<i64>,
    #[serde(default)]
    pub mtime: Option<i64>,
    pub resume_command: Vec<String>,
    pub capabilities: Capabilities,
    #[serde(flatten)]
    pub details: Map<String, Value>,
    /// Internal ordering from a shared search engine; never serialized.
    #[serde(skip)]
    pub rank: Option<usize>,
}

/// Backend-normalized data: identical shape for a JSONL transcript or RPC thread.
/// Content is indexed on its owning host and is omitted from UI summaries.
#[derive(Clone)]
pub struct IndexedSession {
    pub record: SessionRecord,
    pub content: String,
}
impl SessionRecord {
    pub fn from_value(value: Value) -> Result<Self> {
        let record: Self = serde_json::from_value(value).context("adapter 返回无效会话记录")?;
        anyhow::ensure!(
            !record.id.is_empty() && record.cli == record.agent,
            "adapter 会话身份不一致"
        );
        Ok(record)
    }
    pub fn summary(mut self) -> Value {
        self.title = self.title.chars().take(200).collect();
        self.original_title = self.original_title.chars().take(200).collect();
        self.details.remove("preview");
        serde_json::to_value(self).expect("serializable session record")
    }
}

#[derive(Default, Clone, PartialEq, Eq)]
pub struct SessionQuery {
    pub text: String,
    pub archived: bool,
    pub include_hidden: bool,
    pub dirs_include: Vec<String>,
    pub dirs_exclude: Vec<String>,
    pub date_after: Option<i64>,
    pub date_before: Option<i64>,
    pub date_negated: bool,
}

pub struct Mutation<'a> {
    pub agent: &'a str,
    pub id: &'a str,
    pub action: &'a str,
    pub title: &'a str,
}

#[derive(Clone)]
pub struct ForkRequest<'a> {
    pub agent: &'a str,
    pub id: &'a str,
    pub to: &'a str,
    pub dry_run: bool,
    pub operation_id: &'a str,
}

pub struct Provider {
    pub id: &'static str,
    pub aliases: &'static [&'static str],
}

/// One implementation can own multiple format adapters sharing an index.
/// Refresh and query preserve provider identity; unsupported operations return
/// an error. Native file paths and RPC handles never appear in the interface.
pub trait SessionAdapter {
    fn name(&self) -> &'static str;
    fn providers(&self) -> Vec<Provider>;
    fn refresh(&mut self, archived: bool) -> Result<()>;
    fn query(&self, query: &SessionQuery) -> Result<Vec<SessionRecord>>;
    fn mutate(&mut self, mutation: &Mutation<'_>) -> Result<()>;
    fn fork(&mut self, request: &ForkRequest<'_>) -> Result<Value> {
        bail!(
            "{} 不支持 {} → {} Fork",
            self.name(),
            request.agent,
            request.to
        )
    }
}

/// Dispatch, identity validation and the operation journal are shared for all
/// adapters. Adding a provider implementation does not alter CLI list/mutate.
pub struct Registry {
    adapters: Vec<Box<dyn SessionAdapter>>,
    routes: HashMap<String, usize>,
    providers: Vec<String>,
    journal: Connection,
}
impl Registry {
    pub fn open(dir: &Path) -> Result<Self> {
        let adapters: Vec<Box<dyn SessionAdapter>> =
            vec![Box::new(hopback::HopbackAdapter::open(dir)?)];
        let journal = Connection::open(dir.join("operations.db"))?;
        let mut registry = Self::new(adapters, journal)?;
        registry.migrate_legacy_journal(dir)?;
        Ok(registry)
    }
    fn new(adapters: Vec<Box<dyn SessionAdapter>>, journal: Connection) -> Result<Self> {
        journal.busy_timeout(std::time::Duration::from_secs(5))?;
        journal.pragma_update(None, "journal_mode", "WAL")?;
        journal.execute_batch(
            "CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, request TEXT, result TEXT)",
        )?;
        let mut routes = HashMap::new();
        let mut providers = Vec::new();
        for (index, adapter) in adapters.iter().enumerate() {
            for provider in adapter.providers() {
                for key in std::iter::once(provider.id).chain(provider.aliases.iter().copied()) {
                    anyhow::ensure!(
                        routes.insert(key.into(), index).is_none(),
                        "重复的 adapter 来源或别名：{key}"
                    );
                }
                providers.push(provider.id.to_owned());
            }
        }
        Ok(Self {
            adapters,
            routes,
            providers,
            journal,
        })
    }
    fn migrate_legacy_journal(&mut self, dir: &Path) -> Result<()> {
        let version: i64 = self
            .journal
            .pragma_query_value(None, "user_version", |r| r.get(0))?;
        if version >= 1 {
            return Ok(());
        }
        let legacy = Connection::open_with_flags(
            dir.join("trae.db"),
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        )?;
        let present: bool = legacy.query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations')",
            [],
            |r| r.get(0),
        )?;
        let mut receipts = Vec::new();
        if present {
            let mut statement = legacy.prepare("SELECT id,request,result FROM operations")?;
            receipts = statement
                .query_map([], |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, Option<String>>(2)?,
                    ))
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
        }
        let tx = self.journal.transaction()?;
        for (id, request, result) in receipts {
            tx.execute(
                "INSERT OR IGNORE INTO operations VALUES(?1,?2,?3)",
                params![id, request, result],
            )?;
        }
        tx.pragma_update(None, "user_version", 1)?;
        tx.commit()?;
        Ok(())
    }
    pub fn providers(&self) -> &[String] {
        &self.providers
    }
    pub fn canonical_agent(&self, name: &str) -> String {
        self.routes
            .get(name)
            .and_then(|index| {
                self.adapters[*index]
                    .providers()
                    .into_iter()
                    .find(|p| p.id == name || p.aliases.contains(&name))
            })
            .map_or_else(|| name.into(), |p| p.id.into())
    }
    pub fn refresh(&mut self, archived: bool) -> Vec<String> {
        self.adapters
            .iter_mut()
            .filter_map(|adapter| {
                adapter
                    .refresh(archived)
                    .err()
                    .map(|error| format!("{} 刷新未完成，显示缓存：{error}", adapter.name()))
            })
            .collect()
    }
    pub fn query(&self, query: &SessionQuery) -> Result<Vec<SessionRecord>> {
        let mut rows = Vec::new();
        for (index, adapter) in self.adapters.iter().enumerate() {
            for record in adapter.query(query)? {
                anyhow::ensure!(
                    self.routes.get(&record.cli) == Some(&index)
                        && self.providers.contains(&record.cli),
                    "adapter 返回其他来源的会话：{}",
                    record.cli
                );
                rows.push(record);
            }
        }
        Ok(rows)
    }
    pub fn mutate(&mut self, mutation: &Mutation<'_>) -> Result<()> {
        let index = *self
            .routes
            .get(mutation.agent)
            .context("未知会话 adapter")?;
        self.adapters[index].mutate(mutation)
    }
    pub fn fork(&mut self, request: &ForkRequest<'_>) -> Result<Value> {
        let index = *self.routes.get(request.agent).context("未知会话 adapter")?;
        if request.dry_run {
            return self.adapters[index].fork(request);
        }
        uuid::Uuid::parse_str(request.operation_id).context("fork 需要 operation_id UUID")?;
        let signature = json!({"agent":request.agent,"id":request.id,"to":request.to}).to_string();
        if let Some((saved, result)) = self
            .journal
            .query_row(
                "SELECT request,result FROM operations WHERE id=?1",
                [request.operation_id],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?)),
            )
            .optional()?
        {
            anyhow::ensure!(saved == signature, "operation_id 已用于另一个 fork");
            return serde_json::from_str(
                &result.context("上次 fork 结果不确定；请核查源/目标会话，不能自动重做")?,
            )
            .map_err(Into::into);
        }
        // Capability/format failure must not create an ambiguous receipt.
        self.adapters[index].fork(&ForkRequest {
            dry_run: true,
            ..request.clone()
        })?;
        self.journal.execute(
            "INSERT INTO operations VALUES(?1,?2,NULL)",
            params![request.operation_id, signature],
        )?;
        let result = self.adapters[index].fork(request)?;
        self.journal.execute(
            "UPDATE operations SET result=?1 WHERE id=?2",
            params![result.to_string(), request.operation_id],
        )?;
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{cell::RefCell, rc::Rc};
    struct ExampleAdapter {
        id: &'static str,
        output: &'static str,
        calls: Rc<RefCell<Vec<&'static str>>>,
    }
    impl SessionAdapter for ExampleAdapter {
        fn name(&self) -> &'static str {
            self.id
        }
        fn providers(&self) -> Vec<Provider> {
            vec![Provider {
                id: self.id,
                aliases: &[],
            }]
        }
        fn refresh(&mut self, _archived: bool) -> Result<()> {
            self.calls.borrow_mut().push("refresh");
            Ok(())
        }
        fn query(&self, _query: &SessionQuery) -> Result<Vec<SessionRecord>> {
            self.calls.borrow_mut().push("query");
            Ok(vec![SessionRecord::from_value(
                json!({"id":"logical-id","cli":self.output,"agent":self.output,"backend":"example","title":"example","cwd":"/work","resume_command":[self.output,"resume","logical-id"],"capabilities":{"resume":true,"metadata":true,"delete":false,"archive":false,"fork":[],"search":"title"}}),
            )?])
        }
        fn mutate(&mut self, _mutation: &Mutation<'_>) -> Result<()> {
            self.calls.borrow_mut().push("mutate");
            Ok(())
        }
    }
    fn example(
        id: &'static str,
        output: &'static str,
        calls: Rc<RefCell<Vec<&'static str>>>,
    ) -> Box<dyn SessionAdapter> {
        Box::new(ExampleAdapter { id, output, calls })
    }
    #[test]
    fn new_adapter_uses_the_same_refresh_query_mutation_dispatch() {
        let calls = Rc::new(RefCell::new(Vec::new()));
        let mut registry = Registry::new(
            vec![example("example", "example", calls.clone())],
            Connection::open_in_memory().unwrap(),
        )
        .unwrap();
        assert_eq!(registry.providers(), &["example"]);
        assert!(registry.refresh(false).is_empty());
        assert_eq!(
            registry.query(&SessionQuery::default()).unwrap()[0].cli,
            "example"
        );
        registry
            .mutate(&Mutation {
                agent: "example",
                id: "logical-id",
                action: "pin",
                title: "",
            })
            .unwrap();
        assert_eq!(*calls.borrow(), vec!["refresh", "query", "mutate"]);
    }
    #[test]
    fn rejects_duplicate_registration() {
        let calls = Rc::new(RefCell::new(Vec::new()));
        assert!(Registry::new(
            vec![
                example("same", "same", calls.clone()),
                example("same", "same", calls)
            ],
            Connection::open_in_memory().unwrap()
        )
        .is_err());
    }
    #[test]
    fn rejects_foreign_provider_rows() {
        let calls = Rc::new(RefCell::new(Vec::new()));
        let registry = Registry::new(
            vec![example("example", "foreign", calls)],
            Connection::open_in_memory().unwrap(),
        )
        .unwrap();
        assert!(registry.query(&SessionQuery::default()).is_err());
    }
    #[test]
    fn unsupported_fork_does_not_reserve_an_ambiguous_operation() {
        let calls = Rc::new(RefCell::new(Vec::new()));
        let mut registry = Registry::new(
            vec![example("example", "example", calls)],
            Connection::open_in_memory().unwrap(),
        )
        .unwrap();
        assert!(registry
            .fork(&ForkRequest {
                agent: "example",
                id: "logical-id",
                to: "example",
                dry_run: false,
                operation_id: "00111111-2222-4333-8444-555555555555"
            })
            .is_err());
        let count: i64 = registry
            .journal
            .query_row("SELECT COUNT(*) FROM operations", [], |r| r.get(0))
            .unwrap();
        assert_eq!(count, 0);
    }
    #[test]
    fn real_registry_includes_trae_and_all_hopback_formats() {
        let dir = tempfile::tempdir().unwrap();
        let registry = Registry::open(dir.path()).unwrap();
        assert_eq!(
            registry.adapters.len(),
            1,
            "all CLIs must enter one common backend"
        );
        assert_eq!(registry.routes["claude"], registry.routes["traex"]);
        assert_eq!(
            registry.adapters[registry.routes["traex"]].name(),
            "hopback"
        );
        assert_eq!(registry.providers().len(), 16);
        for agent in ["traex", "claude", "codex", "cursor", "grok", "pi"] {
            assert!(registry.providers().iter().any(|id| id == agent));
        }
        assert_eq!(registry.canonical_agent("traecli"), "traex");
        assert_eq!(registry.canonical_agent("trae"), "traex");
    }
}

#[cfg(test)]
mod migration_tests {
    use super::*;
    #[test]
    fn completed_and_unknown_legacy_forks_survive_journal_migration() {
        let dir = tempfile::tempdir().unwrap();
        let old = Connection::open(dir.path().join("trae.db")).unwrap();
        old.execute_batch("CREATE TABLE operations(id TEXT PRIMARY KEY,request TEXT,result TEXT)")
            .unwrap();
        let complete = "00111111-2222-4333-8444-555555555555";
        let unknown = "00111111-2222-4333-8444-666666666666";
        let signature = json!({"agent":"codex","id":"source","to":"claude"}).to_string();
        let receipt = json!({"schema_version":1,"created":true,"operation_id":complete});
        old.execute(
            "INSERT INTO operations VALUES(?1,?2,?3)",
            params![complete, signature, receipt.to_string()],
        )
        .unwrap();
        old.execute(
            "INSERT INTO operations VALUES(?1,?2,NULL)",
            params![unknown, signature],
        )
        .unwrap();
        let mut registry = Registry::open(dir.path()).unwrap();
        let request = ForkRequest {
            agent: "codex",
            id: "source",
            to: "claude",
            dry_run: false,
            operation_id: complete,
        };
        assert_eq!(registry.fork(&request).unwrap(), receipt);
        let error = registry
            .fork(&ForkRequest {
                operation_id: unknown,
                ..request
            })
            .unwrap_err();
        assert!(error.to_string().contains("结果不确定"));
        let old_count: i64 = old
            .query_row("SELECT COUNT(*) FROM operations", [], |r| r.get(0))
            .unwrap();
        assert_eq!(old_count, 2);
        assert!(dir.path().join("operations.db").exists());
    }
}
