use super::{AgentAdapter, IndexedSession, Mutation, Provider, SessionRecord};
use crate::{now, rpc};
use anyhow::{Context, Result};
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    path::Path,
    time::Duration,
};

pub struct TraeAdapter {
    connection: Connection,
}
impl TraeAdapter {
    pub fn open(dir: &Path) -> Result<Self> {
        Ok(Self {
            connection: metadata(dir)?,
        })
    }
}
impl AgentAdapter for TraeAdapter {
    fn provider(&self) -> Provider {
        Provider {
            id: "traex",
            aliases: &["trae", "traecli"],
        }
    }
    fn refresh_group(&self) -> &'static str {
        "traex-rpc"
    }
    fn scan(&mut self, archived: bool, refresh: bool) -> Result<Vec<IndexedSession>> {
        if refresh {
            refresh_trae(&mut self.connection, archived)?;
        }
        read_snapshot(&self.connection, archived)
    }
    fn mutate_native(&mut self, req: &Mutation<'_>) -> Result<()> {
        uuid::Uuid::parse_str(req.id).context("需要 TRAE 逻辑 UUID")?;
        let exists: bool = self.connection.query_row(
            "SELECT EXISTS(SELECT 1 FROM threads WHERE id=?1)",
            [req.id],
            |r| r.get(0),
        )?;
        anyhow::ensure!(exists, "源缓存中没有该 TRAE 会话，请先刷新");
        rpc::manage(req.action, req.id)?;
        self.connection
            .execute("DELETE FROM threads WHERE id=?1", [req.id])?;
        Ok(())
    }
}

fn metadata(dir: &Path) -> Result<Connection> {
    let connection = Connection::open(dir.join("trae.db"))?;
    connection.busy_timeout(Duration::from_secs(5))?;
    connection.execute_batch("PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS threads(id TEXT, archived INTEGER, data TEXT, PRIMARY KEY(id,archived));
      CREATE TABLE IF NOT EXISTS overrides(id TEXT PRIMARY KEY, title TEXT, pinned INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0);
      CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);")?;
    Ok(connection)
}

fn refresh_trae(connection: &mut Connection, archived: bool) -> Result<()> {
    let mut rpc = rpc::Rpc::connect(Duration::from_secs(20))?;
    let mut cursor: Option<String> = None;
    let mut cursors = HashSet::new();
    let mut threads = HashMap::new();
    loop {
        let mut params = json!({"archived":archived,"limit":100,"sortKey":"updated_at","sortDirection":"desc","useStateDbOnly":true});
        if let Some(ref cursor) = cursor {
            params["cursor"] = json!(cursor);
        }
        let page = rpc.request("thread/list", params)?;
        for thread in page["data"]
            .as_array()
            .context("TRAE thread/list data 格式错误")?
        {
            let id = thread["id"].as_str().context("TRAE 缺少逻辑 id")?;
            threads.insert(id.to_owned(), thread.clone());
        }
        cursor = page["nextCursor"].as_str().map(str::to_owned);
        if let Some(ref value) = cursor {
            anyhow::ensure!(cursors.insert(value.clone()), "TRAE 重复分页游标");
        } else {
            break;
        }
    }
    // Replace only a complete scan. A failed page never destroys prior cache.
    let tx = connection.transaction()?;
    tx.execute("DELETE FROM threads WHERE archived=?1", [archived])?;
    for (id, thread) in threads {
        tx.execute(
            "INSERT INTO threads VALUES(?1,?2,?3)",
            params![id, archived, thread.to_string()],
        )?;
    }
    tx.execute(
        "INSERT OR REPLACE INTO settings VALUES(?1,?2)",
        params![format!("refresh:{archived}"), now().to_string()],
    )?;
    tx.commit()?;
    Ok(())
}

fn read_snapshot(connection: &Connection, archived: bool) -> Result<Vec<IndexedSession>> {
    let mut statement=connection.prepare("SELECT t.data,o.title,COALESCE(o.pinned,0),COALESCE(o.hidden,0) FROM threads t LEFT JOIN overrides o ON t.id=o.id WHERE t.archived=?1")?;
    let data = statement.query_map([archived], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, Option<String>>(1)?,
            r.get::<_, bool>(2)?,
            r.get::<_, bool>(3)?,
        ))
    })?;
    data.map(|entry| {
        let (data, alias, pinned, hidden) = entry?;
        let thread: Value = serde_json::from_str(&data)?;
        parse_thread(&thread, archived, alias, pinned, hidden)
    })
    .collect()
}

fn parse_thread(
    thread: &Value,
    archived: bool,
    alias: Option<String>,
    pinned: bool,
    hidden: bool,
) -> Result<IndexedSession> {
    let id = thread["id"].as_str().context("TRAE 缺少逻辑 id")?;
    let original = thread["name"]
        .as_str()
        .filter(|name| !name.is_empty())
        .or_else(|| thread["preview"].as_str().filter(|text| !text.is_empty()))
        .unwrap_or(id);
    let record = SessionRecord::from_value(
        json!({"cli":"traex","agent":"traex","backend":"trae","id":id,"title":alias.unwrap_or_else(||original.into()),"original_title":original,"cwd":thread["cwd"].as_str().unwrap_or(""),"createdAt":thread["createdAt"],"updatedAt":thread["updatedAt"],"mtime":thread["updatedAt"],"timeKind":"updated","archived":archived,"pinned":pinned,"hidden":hidden,"resume_command":["traecli","resume",id],"capabilities":{"resume":!archived,"metadata":true,"delete":true,"archive":true,"fork":[],"search":"title-preview"}}),
    )?;
    Ok(IndexedSession {
        record,
        content: thread["preview"].as_str().unwrap_or("").into(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rpc_snapshot_is_backend_normalized_and_keeps_preview_coverage() {
        let dir = tempfile::tempdir().unwrap();
        let mut adapter = TraeAdapter::open(dir.path()).unwrap();
        let id = "00111111-2222-4333-8444-555555555555";
        adapter.connection.execute("INSERT INTO threads VALUES(?1,0,?2)",params![id,json!({"id":id,"name":"official title","preview":"preview needle","cwd":"/work/api","createdAt":20,"updatedAt":30}).to_string()]).unwrap();
        adapter
            .connection
            .execute("INSERT INTO overrides VALUES(?1,'legacy alias',1,1)", [id])
            .unwrap();
        let rows = adapter.scan(false, false).unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].record.cli, "traex");
        assert_eq!(rows[0].record.original_title, "official title");
        assert_eq!(rows[0].record.title, "legacy alias");
        assert_eq!(rows[0].content, "preview needle");
        assert_eq!(rows[0].record.capabilities.search, "title-preview");
        assert!(rows[0].record.capabilities.fork.is_empty());
    }
}
