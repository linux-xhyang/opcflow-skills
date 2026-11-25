//! Per-CLI collection/normalization, below the common index and query engine.
use super::{ForkRequest, IndexedSession, Mutation, Provider};
use anyhow::{bail, Result};
use serde_json::Value;

pub trait AgentAdapter {
    fn provider(&self) -> Provider;
    fn refresh_group(&self) -> &'static str;
    /// With refresh=true fetch native files/RPC first; false imports the last
    /// complete source snapshot. Both return the same backend-normalized format.
    fn scan(&mut self, archived: bool, refresh: bool) -> Result<Vec<IndexedSession>>;
    fn mutate_native(&mut self, mutation: &Mutation<'_>) -> Result<()>;
    fn fork(&mut self, request: &ForkRequest<'_>) -> Result<Value> {
        bail!(
            "{} 不支持 {} → {} Fork",
            self.provider().id,
            request.agent,
            request.to
        )
    }
}
