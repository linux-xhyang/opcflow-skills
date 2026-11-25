//! One index and one query/metadata implementation for every agent adapter.
use super::{IndexedSession, Mutation, SessionQuery, SessionRecord};
use anyhow::{Context, Result};
use nucleo_matcher::{
    pattern::{CaseMatching, Normalization, Pattern},
    Config, Matcher, Utf32Str,
};
use rusqlite::{params, Connection};
use sha2::{Digest, Sha256};
use std::{
    collections::{HashMap, HashSet},
    path::Path,
};

pub struct SharedIndex {
    connection: Connection,
}
impl SharedIndex {
    pub fn open(dir: &Path) -> Result<Self> {
        Self::configure(Connection::open(dir.join("sessions.db"))?)
    }
    fn configure(connection: Connection) -> Result<Self> {
        connection.busy_timeout(std::time::Duration::from_secs(5))?;
        connection.execute_batch("PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS sessions(agent TEXT,id TEXT,archived INTEGER,record TEXT,content TEXT,PRIMARY KEY(agent,id,archived));
          CREATE VIRTUAL TABLE IF NOT EXISTS session_fts USING fts5(agent UNINDEXED,id UNINDEXED,archived UNINDEXED,title,directory,content);
          CREATE TABLE IF NOT EXISTS session_overrides(agent TEXT,id TEXT,title TEXT,pinned INTEGER,hidden INTEGER,PRIMARY KEY(agent,id));
          CREATE TABLE IF NOT EXISTS snapshots(agent TEXT,archived INTEGER,PRIMARY KEY(agent,archived));
          CREATE TABLE IF NOT EXISTS fingerprints(agent TEXT,id TEXT,archived INTEGER,digest TEXT,PRIMARY KEY(agent,id,archived));")?;
        Ok(Self { connection })
    }
    pub fn has_snapshot(&self, agent: &str, archived: bool) -> Result<bool> {
        Ok(self.connection.query_row(
            "SELECT EXISTS(SELECT 1 FROM snapshots WHERE agent=?1 AND archived=?2)",
            params![agent, archived],
            |r| r.get(0),
        )?)
    }
    pub fn replace(
        &mut self,
        agent: &str,
        archived: bool,
        rows: Vec<IndexedSession>,
    ) -> Result<()> {
        let mut ids = HashSet::new();
        for row in &rows {
            anyhow::ensure!(
                row.record.cli == agent && row.record.agent == agent,
                "agent adapter 返回其他来源的会话"
            );
            anyhow::ensure!(
                ids.insert(row.record.id.clone()),
                "agent adapter 返回重复逻辑会话"
            );
        }
        let tx = self.connection.transaction()?;
        let existing: HashMap<String, Option<String>> = {
            let mut statement=tx.prepare("SELECT s.id,f.digest FROM sessions s LEFT JOIN fingerprints f ON s.agent=f.agent AND s.id=f.id AND s.archived=f.archived WHERE s.agent=?1 AND s.archived=?2")?;
            let records = statement.query_map(params![agent, archived], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?))
            })?;
            records.collect::<rusqlite::Result<_>>()?
        };
        for id in existing.keys().filter(|id| !ids.contains(*id)) {
            for table in ["sessions", "session_fts", "fingerprints"] {
                tx.execute(
                    &format!("DELETE FROM {table} WHERE agent=?1 AND id=?2 AND archived=?3"),
                    params![agent, id, archived],
                )?;
            }
        }
        for row in rows {
            let mut record = row.record;
            let source_title = if record.original_title.is_empty() {
                record.title.clone()
            } else {
                record.original_title.clone()
            };
            let alias = (record.title != source_title).then(|| record.title.clone());
            // Import legacy metadata once. Later source scans never overwrite
            // the unified backend's own pin/rename/hide state.
            tx.execute(
                "INSERT OR IGNORE INTO session_overrides VALUES(?1,?2,?3,?4,?5)",
                params![agent, record.id, alias, record.pinned, record.hidden],
            )?;
            record.title = source_title;
            record.pinned = false;
            record.hidden = false;
            record.rank = None;
            let serialized = serde_json::to_string(&record)?;
            let mut hash = Sha256::new();
            hash.update(serialized.as_bytes());
            hash.update([0]);
            hash.update(row.content.as_bytes());
            let digest = format!("{:x}", hash.finalize());
            if existing.get(&record.id).and_then(|d| d.as_ref()) == Some(&digest) {
                continue;
            }
            tx.execute(
                "INSERT OR REPLACE INTO sessions VALUES(?1,?2,?3,?4,?5)",
                params![agent, record.id, archived, serialized, row.content],
            )?;
            tx.execute(
                "DELETE FROM session_fts WHERE agent=?1 AND id=?2 AND archived=?3",
                params![agent, record.id, archived],
            )?;
            tx.execute(
                "INSERT INTO session_fts VALUES(?1,?2,?3,?4,?5,?6)",
                params![
                    agent,
                    record.id,
                    archived,
                    record.title,
                    record.cwd,
                    row.content
                ],
            )?;
            tx.execute(
                "INSERT OR REPLACE INTO fingerprints VALUES(?1,?2,?3,?4)",
                params![agent, record.id, archived, digest],
            )?;
        }
        tx.execute(
            "INSERT OR IGNORE INTO snapshots VALUES(?1,?2)",
            params![agent, archived],
        )?;
        tx.commit()?;
        Ok(())
    }
    pub fn contains(&self, agent: &str, id: &str) -> Result<bool> {
        Ok(self.connection.query_row(
            "SELECT EXISTS(SELECT 1 FROM sessions WHERE agent=?1 AND id=?2)",
            params![agent, id],
            |r| r.get(0),
        )?)
    }
    pub fn mutate_metadata(&self, mutation: &Mutation<'_>) -> Result<()> {
        anyhow::ensure!(
            self.contains(mutation.agent, mutation.id)?,
            "索引中没有该逻辑会话，请先刷新"
        );
        match mutation.action {
            "pin" | "unpin" => {
                self.connection.execute(
                    "UPDATE session_overrides SET pinned=?1 WHERE agent=?2 AND id=?3",
                    params![mutation.action == "pin", mutation.agent, mutation.id],
                )?;
            }
            "hide" | "unhide" => {
                self.connection.execute(
                    "UPDATE session_overrides SET hidden=?1 WHERE agent=?2 AND id=?3",
                    params![mutation.action == "hide", mutation.agent, mutation.id],
                )?;
            }
            "rename" => {
                self.connection.execute(
                    "UPDATE session_overrides SET title=?1 WHERE agent=?2 AND id=?3",
                    params![
                        if mutation.title.is_empty() {
                            None
                        } else {
                            Some(mutation.title)
                        },
                        mutation.agent,
                        mutation.id
                    ],
                )?;
            }
            _ => anyhow::bail!("未知会话整理操作"),
        }
        Ok(())
    }
    pub fn invalidate(&mut self, agent: &str, id: &str) -> Result<()> {
        let tx = self.connection.transaction()?;
        tx.execute(
            "DELETE FROM sessions WHERE agent=?1 AND id=?2",
            params![agent, id],
        )?;
        tx.execute(
            "DELETE FROM session_fts WHERE agent=?1 AND id=?2",
            params![agent, id],
        )?;
        tx.execute(
            "DELETE FROM fingerprints WHERE agent=?1 AND id=?2",
            params![agent, id],
        )?;
        tx.commit()?;
        Ok(())
    }
    fn fts(&self, query: &SessionQuery) -> Result<HashMap<(String, String), f64>> {
        if query.text.trim().is_empty() {
            return Ok(HashMap::new());
        }
        let expression = query
            .text
            .split_whitespace()
            .map(|word| format!("\"{}\"", word.replace('"', "\"\"")))
            .collect::<Vec<_>>()
            .join(" AND ");
        let mut statement=self.connection.prepare("SELECT agent,id,bm25(session_fts) FROM session_fts WHERE session_fts MATCH ?1 AND archived=?2")?;
        let rows = statement.query_map(params![expression, query.archived], |r| {
            Ok((
                (r.get::<_, String>(0)?, r.get::<_, String>(1)?),
                (-r.get::<_, f64>(2)?).clamp(0.0, 100.0),
            ))
        })?;
        Ok(rows.collect::<rusqlite::Result<HashMap<_, _>>>()?)
    }
    pub fn query(&self, query: &SessionQuery) -> Result<Vec<SessionRecord>> {
        let mut statement=self.connection.prepare("SELECT s.record,CASE WHEN ?3 THEN '' ELSE s.content END,o.title,COALESCE(o.pinned,0),COALESCE(o.hidden,0) FROM sessions s LEFT JOIN session_overrides o ON s.agent=o.agent AND s.id=o.id WHERE s.archived=?1 AND (?2 OR COALESCE(o.hidden,0)=0)")?;
        let rows = statement.query_map(
            params![
                query.archived,
                query.include_hidden,
                query.text.trim().is_empty()
            ],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, Option<String>>(2)?,
                    r.get::<_, bool>(3)?,
                    r.get::<_, bool>(4)?,
                ))
            },
        )?;
        let fts = self.fts(query)?;
        let pattern = Pattern::parse(&query.text, CaseMatching::Ignore, Normalization::Smart);
        let mut matcher = Matcher::new(Config::DEFAULT);
        let mut buffer = Vec::new();
        let needle = query.text.trim().to_lowercase();
        let mut result = Vec::new();
        for row in rows {
            let (record, content, alias, pinned, hidden) = row?;
            let mut record: SessionRecord =
                serde_json::from_str(&record).context("统一索引会话格式无效")?;
            if let Some(alias) = alias {
                record.title = alias;
            }
            record.pinned = pinned;
            record.hidden = hidden;
            if !filters_match(&record, query) {
                continue;
            }
            let score = if needle.is_empty() {
                Some(0.0)
            } else {
                let haystack = format!("{}\n{}", record.title, record.cwd);
                let fuzzy = pattern
                    .score(Utf32Str::new(&haystack, &mut buffer), &mut matcher)
                    .map(|score| score as f64);
                let exact = if word_bounded(&record.title.to_lowercase(), &needle) {
                    Some(1_000_000.0)
                } else if word_bounded(&content.to_lowercase(), &needle) {
                    Some(10_000.0)
                } else {
                    None
                };
                let indexed = fts.get(&(record.cli.clone(), record.id.clone())).copied();
                let id_match = record.id.to_lowercase().contains(&needle);
                if fuzzy.is_some() || exact.is_some() || indexed.is_some() || id_match {
                    Some(
                        fuzzy.unwrap_or(0.0)
                            + exact.unwrap_or(0.0)
                            + indexed.map_or(0.0, |score| 1000.0 + score)
                            + if id_match { 100.0 } else { 0.0 },
                    )
                } else {
                    None
                }
            };
            if let Some(score) = score {
                result.push((score, record));
            }
        }
        result.sort_by(|(a, ar), (b, br)| {
            b.total_cmp(a)
                .then(br.created_at.unwrap_or(0).cmp(&ar.created_at.unwrap_or(0)))
                .then(ar.cli.cmp(&br.cli))
                .then(ar.id.cmp(&br.id))
        });
        Ok(result
            .into_iter()
            .enumerate()
            .map(|(rank, (_, mut record))| {
                record.rank = Some(rank);
                record
            })
            .collect())
    }
}
fn filters_match(record: &SessionRecord, query: &SessionQuery) -> bool {
    let cwd = record.cwd.to_lowercase();
    if query
        .dirs_exclude
        .iter()
        .any(|dir| cwd.contains(&dir.to_lowercase()))
    {
        return false;
    }
    if !query.dirs_include.is_empty()
        && !query
            .dirs_include
            .iter()
            .any(|dir| cwd.contains(&dir.to_lowercase()))
    {
        return false;
    }
    if query.date_after.is_some() || query.date_before.is_some() {
        let time = record.created_at.unwrap_or(0);
        let inside = query.date_after.is_none_or(|t| time >= t)
            && query.date_before.is_none_or(|t| time < t);
        if inside == query.date_negated {
            return false;
        }
    }
    true
}
fn word_bounded(haystack: &str, needle: &str) -> bool {
    if needle.is_empty() {
        return false;
    }
    if !needle.chars().any(char::is_alphanumeric) {
        return haystack.contains(needle);
    }
    haystack.match_indices(needle).any(|(start, _)| {
        let end = start + needle.len();
        haystack[..start]
            .chars()
            .next_back()
            .is_none_or(|c| !c.is_alphanumeric())
            && haystack[end..]
                .chars()
                .next()
                .is_none_or(|c| !c.is_alphanumeric())
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    fn row(agent: &str, title: &str, content: &str) -> IndexedSession {
        IndexedSession{record:SessionRecord::from_value(json!({"id":"logical-id","agent":agent,"cli":agent,"backend":"source","title":title,"original_title":"official title","cwd":"/work/api","createdAt":20,"updatedAt":30,"mtime":30,"pinned":true,"hidden":false,"resume_command":[agent,"resume","logical-id"],"capabilities":{"resume":true,"metadata":true,"archive":true,"delete":true,"fork":[],"search":"title-preview"}})).unwrap(),content:content.into()}
    }
    #[test]
    fn legacy_metadata_imports_once_and_source_refresh_cannot_overwrite_new_metadata() {
        let dir = tempfile::tempdir().unwrap();
        let mut index = SharedIndex::open(dir.path()).unwrap();
        index
            .replace("traex", false, vec![row("traex", "legacy alias", "needle")])
            .unwrap();
        let query = SessionQuery::default();
        assert_eq!(index.query(&query).unwrap()[0].title, "legacy alias");
        index
            .mutate_metadata(&Mutation {
                agent: "traex",
                id: "logical-id",
                action: "rename",
                title: "new alias",
            })
            .unwrap();
        index
            .mutate_metadata(&Mutation {
                agent: "traex",
                id: "logical-id",
                action: "unpin",
                title: "",
            })
            .unwrap();
        index
            .replace("traex", false, vec![row("traex", "legacy alias", "needle")])
            .unwrap();
        let rows = index.query(&query).unwrap();
        assert_eq!(rows[0].title, "new alias");
        assert!(!rows[0].pinned);
        assert_eq!(rows[0].original_title, "official title");
    }
    #[test]
    fn normalized_formats_have_the_same_filters_search_and_hidden_behavior() {
        let dir = tempfile::tempdir().unwrap();
        let mut index = SharedIndex::open(dir.path()).unwrap();
        for agent in ["claude", "traex"] {
            index
                .replace(
                    agent,
                    false,
                    vec![row(agent, "official title", "preview needle")],
                )
                .unwrap();
        }
        let query = SessionQuery {
            text: "needle".into(),
            dirs_include: vec!["api".into()],
            date_after: Some(10),
            date_before: Some(40),
            ..Default::default()
        };
        assert_eq!(index.query(&query).unwrap().len(), 2);
        index
            .mutate_metadata(&Mutation {
                agent: "traex",
                id: "logical-id",
                action: "hide",
                title: "",
            })
            .unwrap();
        assert_eq!(index.query(&query).unwrap().len(), 1);
        assert_eq!(
            index
                .query(&SessionQuery {
                    include_hidden: true,
                    ..query.clone()
                })
                .unwrap()
                .len(),
            2
        );
        assert!(index
            .query(&SessionQuery {
                dirs_include: vec!["other".into()],
                ..query
            })
            .unwrap()
            .is_empty());
    }
    #[test]
    fn snapshot_rejects_duplicate_ids_before_replacing_complete_index() {
        let dir = tempfile::tempdir().unwrap();
        let mut index = SharedIndex::open(dir.path()).unwrap();
        index
            .replace(
                "claude",
                false,
                vec![row("claude", "official title", "needle")],
            )
            .unwrap();
        assert!(index
            .replace(
                "claude",
                false,
                vec![
                    row("claude", "official title", "needle"),
                    row("claude", "official title", "needle")
                ]
            )
            .is_err());
        assert_eq!(index.query(&SessionQuery::default()).unwrap().len(), 1);
    }
}

#[cfg(test)]
mod incremental_tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn unchanged_normalized_snapshot_does_not_rewrite_the_fts_index() {
        let dir = tempfile::tempdir().unwrap();
        let mut index = SharedIndex::open(dir.path()).unwrap();
        let make = || {
            IndexedSession{record:SessionRecord::from_value(json!({"id":"id","agent":"claude","cli":"claude","backend":"source","title":"same","cwd":"/work","resume_command":["claude","--resume","id"],"capabilities":{"resume":true,"metadata":true,"archive":false,"delete":false,"fork":[],"search":"messages"}})).unwrap(),content:"unchanged messages".into()}
        };
        index.replace("claude", false, vec![make()]).unwrap();
        let before = index.connection.total_changes();
        index.replace("claude", false, vec![make()]).unwrap();
        assert_eq!(index.connection.total_changes(), before);
        assert_eq!(index.query(&SessionQuery::default()).unwrap().len(), 1);
    }
}
