//! Runs Core as a child process.

use std::fs;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex as Lock;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tokio::sync::Mutex;
use tokio::time::sleep;

use crate::error::{ApiError, ApiResult};
use crate::profile::{random_hex, Profile};

const START_TIMEOUT: Duration = Duration::from_secs(30);
const STOP_TIMEOUT: Duration = Duration::from_secs(5);

struct Running {
    child: Child,
    url: String,
    token: String,
    session_id: String,
}

impl Running {
    fn alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }
}

/// An answer may take any time. Looking for models and drawing a page of a large
/// PDF can honestly be slow, and a plugin waits for its service, so only quick requests get a short limit.
fn time_limit(method: &str) -> Option<Duration> {
    match method {
        "chat_stream" | "lend_stream" => None,
        "lend_status" | "refresh_models" | "search_models" | "engine_status" | "model_weight" | "attachment_preview" | "plugin_action" | "speak" => {
            Some(Duration::from_secs(120))
        }
        _ => Some(Duration::from_secs(20)),
    }
}

pub struct CoreProcess {
    /// Why it was not found is told to the page, which offers to look again.
    profile: Lock<ApiResult<Profile>>,
    running: Mutex<Option<Running>>,
    http: reqwest::Client,
    /// The app is closing, so Core does not start any more.
    over: AtomicBool,
}

impl CoreProcess {
    pub fn new(profile: ApiResult<Profile>) -> Self {
        // A system proxy must never see requests meant for this machine.
        let http = reqwest::Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(3))
            .build()
            .expect("the HTTP client has no optional parts that can fail");
        Self { profile: Lock::new(profile), running: Mutex::default(), http, over: AtomicBool::new(false) }
    }

    pub fn data_dir(&self) -> ApiResult<PathBuf> {
        Ok(self.profile()?.data_dir)
    }

    fn profile(&self) -> ApiResult<Profile> {
        self.profile.lock().unwrap().clone()
    }

    /// Looks for Core and Python again if they were not there, and returns what it found just now.
    pub fn look_again(&self, locate: impl FnOnce() -> ApiResult<Profile>) -> Option<Profile> {
        let mut profile = self.profile.lock().unwrap();
        if profile.is_ok() {
            return None;
        }
        *profile = locate();
        profile.clone().ok()
    }

    pub async fn ensure_running(&self) -> ApiResult<()> {
        let mut slot = self.running.lock().await;
        if self.over.load(Ordering::SeqCst) {
            return Err(ApiError::down("DarLLM is closing."));
        }
        if slot.as_mut().is_some_and(Running::alive) {
            return Ok(());
        }
        *slot = None;
        *slot = Some(self.launch().await?);
        Ok(())
    }

    async fn launch(&self) -> ApiResult<Running> {
        let profile = self.profile()?;
        let session_id = profile.session_id()?;
        let token = random_hex(32);
        let ready = std::env::temp_dir().join(format!("darllm-core-{}.json", random_hex(10)));
        let mut command = Command::new(&profile.python);
        command
            .args(["-m", "app.main", "--host", "127.0.0.1", "--port", "0", "--ready-file"])
            .arg(&ready)
            .arg("--data-dir")
            .arg(&profile.data_dir)
            .current_dir(&profile.core_root)
            .env("DARLLM_CORE_TOKEN", &token)
            .env("DARLLM_DATA_DIR", &profile.data_dir)
            // Core exits by itself when this pipe closes, even if we crash.
            .env("DARLLM_PARENT_PIPE", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        for (name, place) in profile.user_places() {
            command.env(name, place);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
            command.creation_flags(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP);
        }
        let failed = |reason: String| ApiError::new("core_start_failed", format!("{reason} {}", profile.log_file().display()));
        let mut child = command.spawn().map_err(|e| failed(format!("Core did not start: {e}.")))?;
        let started = Instant::now();
        let result = loop {
            if let Ok(Some(status)) = child.try_wait() {
                break Err(failed(format!("Core stopped while starting ({status}).")));
            }
            let port = fs::read_to_string(&ready)
                .ok()
                .and_then(|text| serde_json::from_str::<Value>(&text).ok())
                .and_then(|info| info["port"].as_u64());
            if let Some(port) = port {
                break Ok(format!("http://127.0.0.1:{port}/api"));
            }
            if started.elapsed() > START_TIMEOUT {
                break Err(failed("Core took too long to start.".into()));
            }
            sleep(Duration::from_millis(100)).await;
        };
        let _ = fs::remove_file(&ready);
        match result {
            Ok(url) => Ok(Running { child, url, token, session_id }),
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                Err(error)
            }
        }
    }

    /// Sends one request. An error reply from Core becomes an `ApiError`.
    pub async fn request(&self, method: &str, mut params: Value) -> ApiResult<reqwest::Response> {
        let (url, token) = {
            let mut slot = self.running.lock().await;
            let core = slot.as_mut().ok_or_else(|| ApiError::down("Core is not running."))?;
            if !core.alive() {
                return Err(ApiError::down("Core stopped."));
            }
            if !params.is_object() {
                params = json!({});
            }
            params["session_id"] = json!(core.session_id);
            (core.url.clone(), core.token.clone())
        };
        let mut request = self.http.post(url).bearer_auth(token).json(&json!({ "method": method, "params": params }));
        if let Some(limit) = time_limit(method) {
            request = request.timeout(limit);
        }
        let reply = request.send().await?;
        if reply.status().is_success() {
            return Ok(reply);
        }
        let status = reply.status();
        let body: Value = reply.json().await.unwrap_or_default();
        Err(ApiError::new(
            body["code"].as_str().unwrap_or("core_error"),
            body["error"].as_str().map_or_else(|| status.to_string(), str::to_string),
        ))
    }

    /// Asks Core to finish. Work still saving after the wait is left to complete.
    pub fn shutdown(&self) {
        // A question of the phone must not start it again.
        self.over.store(true, Ordering::SeqCst);
        let Some(mut core) = tauri::async_runtime::block_on(self.running.lock()).take() else {
            return;
        };
        drop(core.child.stdin.take());
        let started = Instant::now();
        while core.alive() && started.elapsed() < STOP_TIMEOUT {
            std::thread::sleep(Duration::from_millis(50));
        }
    }
}

#[cfg(test)]
mod tests {
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread::{self, JoinHandle};

    use super::*;

    #[test]
    fn an_answer_may_take_as_long_as_it_needs() {
        for method in ["chat_stream", "lend_stream"] {
            assert_eq!(time_limit(method), None);
        }
        for method in ["lend_status", "health"] {
            assert!(time_limit(method).is_some());
        }
    }

    #[test]
    fn what_was_missing_is_looked_for_again() {
        let core = CoreProcess::new(Err(ApiError::new("core_missing", "x")));
        assert!(core.look_again(|| Err(ApiError::new("python_missing", "x"))).is_none());
        assert_eq!(core.data_dir().unwrap_err().code, "python_missing");
        let folder = tempfile::tempdir().unwrap();
        let found = crate::profile::tests::any_profile(folder.path());
        assert!(core.look_again(|| Ok(found.clone())).is_some());
        assert_eq!(core.data_dir().unwrap(), found.data_dir);
        assert!(core.look_again(|| unreachable!("it is there")).is_none());
    }

    /// A program that stays open, in the place of Core.
    fn waiting_program() -> Child {
        let (program, args): (&str, &[&str]) =
            if cfg!(windows) { ("ping", &["-n", "30", "127.0.0.1"]) } else { ("sleep", &["30"]) };
        Command::new(program).args(args).stdout(Stdio::null()).spawn().unwrap()
    }

    /// Answers one request and returns what was asked.
    fn core_that_replies(status: &'static str, body: &'static str) -> (String, JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}/api", listener.local_addr().unwrap());
        let asked = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut seen = Vec::new();
            let mut part = [0; 4096];
            while !seen.ends_with(b"}}") {
                let count = stream.read(&mut part).unwrap();
                assert_ne!(count, 0, "the request ended early");
                seen.extend_from_slice(&part[..count]);
            }
            write!(stream, "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).unwrap();
            String::from_utf8(seen).unwrap()
        });
        (url, asked)
    }

    fn request(url: String, params: Value) -> ApiResult<Value> {
        let core = CoreProcess::new(Err(ApiError::down("not used")));
        tauri::async_runtime::block_on(async {
            *core.running.lock().await =
                Some(Running { child: waiting_program(), url, token: "secret".into(), session_id: "mine".into() });
            let reply = match core.request("models", params).await {
                Ok(reply) => Ok(reply.json().await.unwrap()),
                Err(error) => Err(error),
            };
            let mut running = core.running.lock().await.take().unwrap();
            running.child.kill().unwrap();
            running.child.wait().unwrap();
            reply
        })
    }

    #[test]
    fn requests_carry_the_token_and_always_our_own_session() {
        let (url, asked) = core_that_replies("200 OK", r#"{"models":[]}"#);
        let reply = request(url, json!({ "session_id": "someone else", "a": 1 })).unwrap();
        assert_eq!(reply, json!({ "models": [] }));
        let asked = asked.join().unwrap();
        assert!(asked.to_lowercase().contains("authorization: bearer secret"));
        let body: Value = serde_json::from_str(asked.split("\r\n\r\n").nth(1).unwrap()).unwrap();
        assert_eq!(body, json!({ "method": "models", "params": { "session_id": "mine", "a": 1 } }));
    }

    #[test]
    fn an_error_reply_keeps_its_code() {
        let (url, _) = core_that_replies("409 Conflict", r#"{"code":"no_model","error":"none"}"#);
        let error = request(url, json!({})).unwrap_err();
        assert_eq!((error.code.as_str(), error.message.as_str()), ("no_model", "none"));
        let (url, _) = core_that_replies("500 Oops", "not json");
        assert_eq!(request(url, json!({})).unwrap_err().code, "core_error");
    }

    #[test]
    fn a_closed_core_is_reported_as_down() {
        let free = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap();
        assert_eq!(request(format!("http://{free}/api"), json!({})).unwrap_err().code, "core_down");
    }

    #[test]
    fn a_slow_reply_is_a_timeout_not_a_lost_core() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}/", listener.local_addr().unwrap());
        let error: ApiError = tauri::async_runtime::block_on(async {
            let client = reqwest::Client::builder().no_proxy().build().unwrap();
            client.get(url).timeout(Duration::from_millis(50)).send().await.unwrap_err().into()
        });
        assert_eq!(error.code, "timeout");
    }
}
