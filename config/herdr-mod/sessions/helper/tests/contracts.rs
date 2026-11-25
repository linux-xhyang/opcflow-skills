use serde_json::{json, Value};
use std::{fs, os::unix::fs::PermissionsExt, path::Path, process::Command};
use tempfile::TempDir;

struct Fixture {
    dir: TempDir,
}
impl Fixture {
    fn new() -> Self {
        Self {
            dir: tempfile::tempdir().unwrap(),
        }
    }
    fn path(&self, p: &str) -> std::path::PathBuf {
        self.dir.path().join(p)
    }
    fn write(&self, p: &str, text: &str) {
        let path = self.path(p);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, text).unwrap();
    }
    fn trae(&self, pages: Vec<Value>) {
        let mut source=String::from("#!/bin/sh\nif [ \"$1\" != app-server ]; then printf '%s\\n' \"$*\" >> \"$RPC_LOG\"; exit 0; fi\npage=0\nwhile IFS= read -r line; do\ncase \"$line\" in\n*'\"method\":\"initialize\"'*) printf '%s\\n' '{\"id\":1,\"result\":{}}';;\n*'thread/list'*) page=$((page+1)); case \"$page\" in\n");
        for (i, page) in pages.into_iter().enumerate() {
            source += &format!(
                "{}) printf '%s\\n' '{}';;\n",
                i + 1,
                json!({"id":i+2,"result":page})
                    .to_string()
                    .replace('\'', "'\\''")
            );
        }
        source+="*) printf '%s\\n' '{\"id\":9,\"result\":{\"data\":[],\"nextCursor\":null}}';;\nesac;;\nesac\ndone\n";
        self.write("trae", &source);
        fs::set_permissions(self.path("trae"), fs::Permissions::from_mode(0o755)).unwrap();
    }
    fn command(&self, request: Value) -> Command {
        let mut c = Command::new(env!("CARGO_BIN_EXE_herdr-sessions"));
        c.args(["--request", &request.to_string()]);
        c.env("HOME", self.dir.path())
            .env("HERDR_SESSIONS_STATE", self.path("state"))
            .env("HERDR_SESSIONS_TRAE", self.path("trae"))
            .env("CODEX_HOME", self.path("custom-codex"))
            .env("CLAUDE_CONFIG_DIR", self.path(".claude"))
            .env("RPC_LOG", self.path("rpc.log"));
        for key in [
            "TRAE_HOME",
            "TRAECLI_HOME",
            "GROK_HOME",
            "XDG_CACHE_HOME",
            "XDG_CONFIG_HOME",
        ] {
            c.env_remove(key);
        }
        c
    }
    fn call(&self, r: Value) -> Value {
        let output = self.command(r).output().unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        serde_json::from_slice(&output.stdout).unwrap()
    }
}
const ID: &str = "01a1e430-bb9e-76d1-b5aa-4b6200e8ed6a";
fn thread(id: &str, cwd: &str) -> Value {
    json!({"id":id,"name":"official name","preview":"original prompt","cwd":cwd,"createdAt":1700000000,"updatedAt":1800000000})
}
fn codex(f: &Fixture) -> std::path::PathBuf {
    let content = format!(
        "{}\n{}\n{}\n",
        json!({"timestamp":"2026-11-19T10:00:00Z","type":"session_meta","payload":{"id":ID,"cwd":"/work/api","timestamp":"2026-11-19T10:00:00Z"}}),
        json!({"type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"first prompt"}]}}),
        json!({"type":"response_item","payload":{"type":"message","role":"assistant","content":[{"type":"output_text","text":"needle-only-in-assistant"}]}})
    );
    let file = format!("custom-codex/sessions/2026/11/19/rollout-2026-11-19T10-00-00-{ID}.jsonl");
    f.write(&file, &content);
    f.write(
        "custom-codex/session_index.jsonl",
        &(json!({"id":ID,"thread_name":"renamed by Codex","updated_at":"2026-11-19T10:05:00Z"})
            .to_string()
            + "\n"),
    );
    f.path(&file)
}
#[test]
fn logical_trae_paging_filters_before_limit_without_scanning_fragments() {
    let f = Fixture::new();
    let many = (0..500)
        .map(|i| thread(&format!("other-{i}"), "/other"))
        .collect::<Vec<_>>();
    f.trae(vec![
        json!({"data":many,"nextCursor":"page-two"}),
        json!({"data":[thread(ID,"/work/api"),thread(ID,"/work/api")],"nextCursor":null}),
    ]);
    f.write(".trae/cli/sessions/fragment-a.jsonl", "broken");
    f.write(".trae/cli/sessions/fragment-b.jsonl", "broken");
    let r = f.call(json!({"op":"list","refresh":true,"roots":["/work/api"],"limit":1}));
    assert_eq!(r["sessions"].as_array().unwrap().len(), 1);
    assert_eq!(r["meta"]["total"], 1);
    assert_eq!(r["sessions"][0]["id"], ID);
    assert_eq!(r["sessions"][0]["title"], "official name");
    assert_eq!(r["sessions"][0]["capabilities"]["search"], "title-preview");
}
#[test]
fn codex_custom_home_native_id_title_and_fulltext() {
    let f = Fixture::new();
    let _ = codex(&f);
    f.trae(vec![json!({"data":[],"nextCursor":null})]);
    let r=f.call(json!({"op":"list","refresh":true,"query":"needle-only-in-assistant","agent":"codex","roots":["/work/api"]}));
    assert_eq!(r["meta"]["total"], 1);
    let row = &r["sessions"][0];
    assert_eq!(row["id"], ID);
    assert_eq!(row["cwd"], "/work/api");
    assert_eq!(row["title"], "renamed by Codex");
    assert!(row.get("messages").is_none());
    assert_eq!(row["resume_command"][2], ID);
    let mismatch = f.call(json!({"op":"list","roots":["/work/ap"],"agent":"codex"}));
    assert_eq!(mismatch["meta"]["total"], 0);
}
#[test]
fn official_delete_uses_uuid_not_rollout_and_removes_cache() {
    let f = Fixture::new();
    f.trae(vec![json!({"data":[thread(ID,"/work")],"nextCursor":null})]);
    f.write(".trae/cli/sessions/fragment.jsonl", "preserve me");
    f.call(json!({"op":"list","refresh":true}));
    f.call(json!({"op":"mutate","agent":"traex","id":ID,"action":"delete"}));
    assert_eq!(
        fs::read_to_string(f.path("rpc.log")).unwrap(),
        format!("delete {ID} --force\n")
    );
    assert_eq!(
        fs::read_to_string(f.path(".trae/cli/sessions/fragment.jsonl")).unwrap(),
        "preserve me"
    );
    assert_eq!(f.call(json!({"op":"list"}))["meta"]["total"], 0);
}
#[test]
fn native_delete_recycles_and_does_not_reappear_after_index_refresh() {
    let f = Fixture::new();
    let original = codex(&f);
    f.trae(vec![json!({"data":[],"nextCursor":null})]);
    f.call(json!({"op":"list","refresh":true}));
    f.call(json!({"op":"mutate","agent":"codex","id":ID,"action":"delete"}));
    assert!(!original.exists());
    assert_eq!(
        fs::read_dir(f.path("custom-codex/sessions/.deleted"))
            .unwrap()
            .count(),
        1
    );
    assert_eq!(
        f.call(json!({"op":"list","refresh":true}))["meta"]["total"],
        0
    );
}
#[test]
fn metadata_hide_is_not_official_archive_and_rename_preserves_name() {
    let f = Fixture::new();
    f.trae(vec![json!({"data":[thread(ID,"/work")],"nextCursor":null})]);
    f.call(json!({"op":"list","refresh":true}));
    for (action, title) in [("pin", ""), ("rename", "my alias"), ("hide", "")] {
        f.call(json!({"op":"mutate","agent":"traex","id":ID,"action":action,"title":title}));
    }
    assert!(!f.path("rpc.log").exists());
    assert_eq!(f.call(json!({"op":"list"}))["meta"]["total"], 0);
    let r = f.call(json!({"op":"list","include_hidden":true}));
    assert_eq!(r["sessions"][0]["title"], "my alias");
    assert_eq!(r["sessions"][0]["original_title"], "official name");
    assert_eq!(r["sessions"][0]["archived"], false);
    f.call(json!({"op":"mutate","agent":"traex","id":ID,"action":"archive"}));
    assert_eq!(
        fs::read_to_string(f.path("rpc.log")).unwrap(),
        format!("archive {ID}\n")
    );
}
#[test]
fn failed_rpc_does_not_replace_previous_complete_cache() {
    let f = Fixture::new();
    f.trae(vec![json!({"data":[thread(ID,"/work")],"nextCursor":null})]);
    f.call(json!({"op":"list","refresh":true}));
    fs::remove_file(f.path("trae")).unwrap();
    let r = f.call(json!({"op":"list","refresh":true}));
    assert_eq!(r["meta"]["total"], 1);
    assert!(!r["warnings"].as_array().unwrap().is_empty());
}
#[test]
fn translated_fork_is_replayable_and_never_writes_source() {
    let f = Fixture::new();
    let original = codex(&f);
    let before = fs::read(&original).unwrap();
    f.trae(vec![json!({"data":[],"nextCursor":null})]);
    f.call(json!({"op":"list","refresh":true}));
    let dry = f.call(json!({"op":"fork","agent":"codex","id":ID,"to":"claude","dry_run":true}));
    assert_eq!(dry["created"], false);
    let operation = "00111111-2222-4333-8444-555555555555";
    let request =
        json!({"op":"fork","agent":"codex","id":ID,"to":"claude","operation_id":operation});
    let first = f.call(request.clone());
    let second = f.call(request);
    assert_eq!(first, second);
    assert_eq!(first["created"], true);
    assert_eq!(fs::read(&original).unwrap(), before);
    let target = first["session"]["path"].as_str().unwrap();
    assert!(Path::new(target).exists());
}

#[test]
fn continue_chooses_exact_parent_latest_session_instead_of_pinned_descendant() {
    let f = Fixture::new();
    let a = "00111111-2222-4333-8444-555555555555";
    let mut old = thread(a, "/work");
    old["updatedAt"] = json!(10);
    let mut recent = thread(ID, "/work");
    recent["updatedAt"] = json!(20);
    f.trae(vec![json!({"data":[old,recent,thread("00111111-2222-4333-8444-666666666666","/work/another")],"nextCursor":null})]);
    f.call(json!({"op":"list","refresh":true}));
    f.call(json!({"op":"mutate","agent":"traex","id":a,"action":"pin"}));
    let result = f.call(json!({"op":"continue","cwd":"/work/subdir"}));
    assert_eq!(result["session"]["id"], ID);
    assert_eq!(result["session"]["cwd"], "/work");
}
