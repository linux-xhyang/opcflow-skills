//! A bounded, short-lived client for TRAE's official JSONL app-server.
use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

pub struct Rpc {
    child: Child,
    input: Option<ChildStdin>,
    messages: Receiver<Result<Value>>,
    deadline: Instant,
    seq: u64,
}

pub fn executable() -> String {
    std::env::var("HERDR_SESSIONS_TRAE").unwrap_or_else(|_| "traecli".into())
}

impl Rpc {
    pub fn connect(timeout: Duration) -> Result<Self> {
        let mut command = Command::new(executable());
        command.args(["app-server", "--stdio"]);
        Self::start(command, timeout)
    }

    fn start(mut command: Command, timeout: Duration) -> Result<Self> {
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .context("启动 TRAE app-server")?;
        let input = child.stdin.take();
        let stdout = child.stdout.take().unwrap();
        let stderr = child.stderr.take().unwrap();
        let (send, messages) = mpsc::channel();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut line = Vec::new();
                match reader
                    .by_ref()
                    .take(8 * 1024 * 1024 + 1)
                    .read_until(b'\n', &mut line)
                {
                    Ok(0) => break,
                    Ok(n) if n > 8 * 1024 * 1024 => {
                        let _ = send.send(Err(anyhow::anyhow!("TRAE RPC 消息过大")));
                        break;
                    }
                    Ok(_) => {
                        if line.iter().all(u8::is_ascii_whitespace) {
                            continue;
                        }
                        if send
                            .send(serde_json::from_slice(&line).map_err(Into::into))
                            .is_err()
                        {
                            break;
                        }
                    }
                    Err(e) => {
                        let _ = send.send(Err(e.into()));
                        break;
                    }
                }
            }
        });
        // Drain stderr continuously; a chatty server must not deadlock stdout.
        std::thread::spawn(move || {
            let _ = std::io::copy(&mut BufReader::new(stderr), &mut std::io::sink());
        });
        let mut rpc = Self {
            child,
            input,
            messages,
            deadline: Instant::now() + timeout,
            seq: 0,
        };
        rpc.request("initialize", json!({"clientInfo":{"name":"herdr_sessions","version":env!("CARGO_PKG_VERSION")},"capabilities":{"experimentalApi":true}}))?;
        rpc.send(json!({"method":"initialized"}))?;
        Ok(rpc)
    }

    fn send(&mut self, message: Value) -> Result<()> {
        let input = self.input.as_mut().context("TRAE stdin 已关闭")?;
        serde_json::to_writer(&mut *input, &message)?;
        input.write_all(b"\n")?;
        input.flush()?;
        Ok(())
    }

    pub fn request(&mut self, method: &str, params: Value) -> Result<Value> {
        self.seq += 1;
        let id = self.seq;
        self.send(json!({"id":id,"method":method,"params":params}))?;
        loop {
            let wait = self.deadline.saturating_duration_since(Instant::now());
            if wait.is_zero() {
                bail!("TRAE 会话读取超时");
            }
            let message = self
                .messages
                .recv_timeout(wait)
                .context("TRAE app-server 超时或退出")??;
            if message.get("method").is_some() {
                if let Some(server_id) = message.get("id") {
                    self.send(json!({"id":server_id,"error":{"code":-32601,"message":"Read-only session list client"}}))?;
                }
                continue;
            }
            if message["id"] != id {
                continue;
            }
            if let Some(error) = message.get("error") {
                bail!("TRAE RPC: {}", error);
            }
            return message
                .get("result")
                .cloned()
                .context("TRAE RPC 缺少 result");
        }
    }
}

impl Drop for Rpc {
    fn drop(&mut self) {
        self.input.take();
        for _ in 0..10 {
            if self.child.try_wait().ok().flatten().is_some() {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub fn manage(action: &str, id: &str) -> Result<()> {
    uuid::Uuid::parse_str(id).context("TRAE 操作需要逻辑 UUID，不能使用历史路径")?;
    anyhow::ensure!(
        ["archive", "unarchive", "delete"].contains(&action),
        "未知 TRAE 操作"
    );
    let mut command = Command::new(executable());
    command.args([action, id]);
    if action == "delete" {
        command.arg("--force");
    }
    let output = command.output().context("执行 TRAE 官方管理命令")?;
    anyhow::ensure!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(if output.stderr.is_empty() {
            &output.stdout
        } else {
            &output.stderr
        })
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_path_as_official_id() {
        assert!(manage("delete", "/rollout.jsonl").is_err());
    }
    #[test]
    fn timeout_reaps_server() {
        let mut command = Command::new("sh");
        command.args(["-c", "exec sleep 20"]);
        let started = Instant::now();
        assert!(Rpc::start(command, Duration::from_millis(80)).is_err());
        assert!(started.elapsed() < Duration::from_secs(2));
    }
    #[test]
    fn ignores_notifications_and_rejects_server_requests() {
        let mut command = Command::new("sh");
        command.args([
            "-c",
            r#"read init
printf '%s\n' '{"method":"notice"}' '{"id":99,"method":"approval"}' '{"id":1,"result":{}}'
read reject
read initialized
read list
printf '%s\n' '{"id":2,"result":{"data":[],"nextCursor":null}}'
read eof"#,
        ]);
        let mut rpc = Rpc::start(command, Duration::from_secs(2)).unwrap();
        assert_eq!(
            rpc.request("thread/list", json!({})).unwrap()["data"],
            json!([])
        );
    }
}
