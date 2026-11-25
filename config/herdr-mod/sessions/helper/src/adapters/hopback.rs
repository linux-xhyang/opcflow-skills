//! Shared normalized index. Agent adapters only collect/parse native data.
use super::{
    native, shared_index::SharedIndex, trae, AgentAdapter, ForkRequest, Mutation, Provider,
    SessionAdapter, SessionQuery, SessionRecord,
};
use anyhow::{bail, Context, Result};
use serde_json::Value;
use std::{collections::HashMap, path::Path};

pub struct HopbackAdapter {
    agents: Vec<Box<dyn AgentAdapter>>,
    routes: HashMap<String, usize>,
    index: SharedIndex,
}
impl HopbackAdapter {
    pub fn open(dir: &Path) -> Result<Self> {
        let mut agents = native::agent_adapters(dir)?;
        agents.push(Box::new(trae::TraeAdapter::open(dir)?));
        let mut backend = Self::new(agents, SharedIndex::open(dir)?)?;
        // Import old complete snapshots/metadata once; this never starts RPC.
        for adapter in &mut backend.agents {
            let id = adapter.provider().id;
            for archived in [false, true] {
                if !backend.index.has_snapshot(id, archived)? {
                    let rows = adapter.scan(archived, false)?;
                    backend.index.replace(id, archived, rows)?;
                }
            }
        }
        Ok(backend)
    }
    fn new(agents: Vec<Box<dyn AgentAdapter>>, index: SharedIndex) -> Result<Self> {
        let mut routes = HashMap::new();
        for (slot, adapter) in agents.iter().enumerate() {
            let provider = adapter.provider();
            for id in std::iter::once(provider.id).chain(provider.aliases.iter().copied()) {
                anyhow::ensure!(
                    routes.insert(id.into(), slot).is_none(),
                    "重复的 agent adapter：{id}"
                );
            }
        }
        Ok(Self {
            agents,
            routes,
            index,
        })
    }
    fn resolve(&self, agent: &str) -> Result<usize> {
        self.routes
            .get(agent)
            .copied()
            .context("未知 agent adapter")
    }
}
impl SessionAdapter for HopbackAdapter {
    fn name(&self) -> &'static str {
        "hopback"
    }
    fn providers(&self) -> Vec<Provider> {
        self.agents
            .iter()
            .map(|adapter| adapter.provider())
            .collect()
    }
    fn refresh(&mut self, archived: bool) -> Result<()> {
        let mut groups = HashMap::new();
        let mut errors = Vec::new();
        for adapter in &mut self.agents {
            let group = adapter.refresh_group();
            if groups.get(group) == Some(&false) {
                continue;
            }
            let refresh = !groups.contains_key(group);
            match adapter.scan(archived, refresh) {
                Ok(rows) => {
                    groups.insert(group, true);
                    if let Err(error) = self.index.replace(adapter.provider().id, archived, rows) {
                        errors.push(format!("{}: {error:#}", adapter.provider().id));
                    }
                }
                Err(error) => {
                    if refresh {
                        groups.insert(group, false);
                    }
                    errors.push(format!("{}: {error:#}", adapter.provider().id));
                }
            }
        }
        if !errors.is_empty() {
            bail!("{}", errors.join("\n"));
        }
        Ok(())
    }
    fn query(&self, query: &SessionQuery) -> Result<Vec<SessionRecord>> {
        self.index.query(query)
    }
    fn mutate(&mut self, mutation: &Mutation<'_>) -> Result<()> {
        let slot = self.resolve(mutation.agent)?;
        let agent = self.agents[slot].provider().id;
        let request = Mutation {
            agent,
            id: mutation.id,
            action: mutation.action,
            title: mutation.title,
        };
        if ["pin", "unpin", "rename", "hide", "unhide"].contains(&request.action) {
            return self.index.mutate_metadata(&request);
        }
        anyhow::ensure!(
            self.index.contains(agent, request.id)?,
            "索引中没有该逻辑会话，请先刷新"
        );
        self.agents[slot].mutate_native(&request)?;
        self.index.invalidate(agent, request.id)
    }
    fn fork(&mut self, request: &ForkRequest<'_>) -> Result<Value> {
        let slot = self.resolve(request.agent)?;
        let agent = self.agents[slot].provider().id;
        let result = self.agents[slot].fork(&ForkRequest {
            agent,
            ..request.clone()
        })?;
        if result["created"].as_bool() == Some(true) {
            let target = result["session"]["cli"].as_str().unwrap_or(request.to);
            let target_slot = self.resolve(target)?;
            let rows = self.agents[target_slot].scan(false, false)?;
            self.index.replace(target, false, rows)?;
        }
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::adapters::IndexedSession;
    use serde_json::json;
    use std::{cell::RefCell, rc::Rc};
    struct SpyAgent {
        id: &'static str,
        group: &'static str,
        calls: Rc<RefCell<Vec<String>>>,
    }
    impl AgentAdapter for SpyAgent {
        fn provider(&self) -> Provider {
            Provider {
                id: self.id,
                aliases: &[],
            }
        }
        fn refresh_group(&self) -> &'static str {
            self.group
        }
        fn scan(&mut self, _archived: bool, refresh: bool) -> Result<Vec<IndexedSession>> {
            self.calls
                .borrow_mut()
                .push(format!("{}.scan({refresh})", self.id));
            Ok(vec![IndexedSession {
                record: SessionRecord::from_value(
                    json!({"id":"logical-id","agent":self.id,"cli":self.id,"backend":"test","title":"shared needle","original_title":"shared needle","cwd":"/work","createdAt":1,"mtime":1,"resume_command":[self.id,"resume","logical-id"],"capabilities":{"resume":true,"metadata":true,"archive":true,"delete":true,"fork":[],"search":"title-preview"}}),
                )?,
                content: "common indexed content".into(),
            }])
        }
        fn mutate_native(&mut self, _mutation: &Mutation<'_>) -> Result<()> {
            self.calls.borrow_mut().push(format!("{}.native", self.id));
            Ok(())
        }
    }
    #[test]
    fn claude_and_trae_feed_one_index_and_query_never_calls_source_adapters() {
        let calls = Rc::new(RefCell::new(Vec::new()));
        let dir = tempfile::tempdir().unwrap();
        let mut backend = HopbackAdapter::new(
            vec![
                Box::new(SpyAgent {
                    id: "claude",
                    group: "native",
                    calls: calls.clone(),
                }),
                Box::new(SpyAgent {
                    id: "traex",
                    group: "rpc",
                    calls: calls.clone(),
                }),
            ],
            SharedIndex::open(dir.path()).unwrap(),
        )
        .unwrap();
        backend.refresh(false).unwrap();
        let before = calls.borrow().clone();
        let query = SessionQuery {
            text: "indexed content".into(),
            ..Default::default()
        };
        let rows = backend.query(&query).unwrap();
        assert_eq!(rows.len(), 2);
        assert_eq!(
            *calls.borrow(),
            before,
            "query must read the shared index, not CLI source caches"
        );
        for agent in ["claude", "traex"] {
            backend
                .mutate(&Mutation {
                    agent,
                    id: "logical-id",
                    action: "pin",
                    title: "",
                })
                .unwrap();
        }
        assert!(backend.query(&query).unwrap().iter().all(|row| row.pinned));
        assert_eq!(
            *calls.borrow(),
            before,
            "pin/rename/hide must be common backend operations"
        );
        for agent in ["claude", "traex"] {
            backend
                .mutate(&Mutation {
                    agent,
                    id: "logical-id",
                    action: "delete",
                    title: "",
                })
                .unwrap();
        }
        assert!(backend.query(&query).unwrap().is_empty());
        assert_eq!(
            *calls.borrow(),
            vec![
                "claude.scan(true)",
                "traex.scan(true)",
                "claude.native",
                "traex.native"
            ]
        );
    }
    #[test]
    fn shared_source_index_refreshes_once_but_each_cli_is_normalized() {
        let calls = Rc::new(RefCell::new(Vec::new()));
        let dir = tempfile::tempdir().unwrap();
        let mut backend = HopbackAdapter::new(
            vec![
                Box::new(SpyAgent {
                    id: "claude",
                    group: "native",
                    calls: calls.clone(),
                }),
                Box::new(SpyAgent {
                    id: "codex",
                    group: "native",
                    calls: calls.clone(),
                }),
            ],
            SharedIndex::open(dir.path()).unwrap(),
        )
        .unwrap();
        backend.refresh(false).unwrap();
        assert_eq!(
            *calls.borrow(),
            vec!["claude.scan(true)", "codex.scan(false)"]
        );
    }
    #[test]
    fn real_backend_registers_sixteen_per_cli_agent_adapters() {
        let dir = tempfile::tempdir().unwrap();
        let backend = HopbackAdapter::open(dir.path()).unwrap();
        assert_eq!(backend.agents.len(), 16);
        assert_eq!(
            backend.agents[backend.resolve("claude").unwrap()]
                .provider()
                .id,
            "claude"
        );
        assert_eq!(
            backend.agents[backend.resolve("traecli").unwrap()]
                .provider()
                .id,
            "traex"
        );
        assert!(dir.path().join("sessions.db").exists());
    }
}
