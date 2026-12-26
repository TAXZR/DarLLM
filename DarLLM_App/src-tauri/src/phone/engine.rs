//! Runs llama.cpp's server as a child process, with one model at a time.
//!
//! It is a program of its own, not a library inside the app, for the same reason as on
//! the computer: a model that breaks it, or takes too much memory, does not take the
//! window and the conversation down with it.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex as Lock};
use std::time::Duration;

use futures_util::StreamExt;
use serde_json::{json, Value};
use tokio::sync::{watch, Mutex};

use super::prompt;
use crate::error::{ApiError, ApiResult};

/// Android only lets an app run programs that came in its package, and unpacks only
/// files with such names. This is llama-server.
const SERVER: &str = "libllama-server.so";
const LIBRARY: &str = "libllama.so";
const START: Duration = Duration::from_secs(180);
/// Then the memory is free for other apps again.
const IDLE: Duration = Duration::from_secs(300);
/// The longest silence, which is while it reads a long conversation.
const SILENCE: Duration = Duration::from_secs(300);
/// A shorter answer says little about how fast the phone is.
const ENOUGH_WORDS: u64 = 48;

#[derive(Clone, Default)]
enum Stage {
    #[default]
    Loading,
    Ready(String),
    Ended(String),
}

struct Server {
    model: PathBuf,
    child: Child,
    key: String,
    stage: watch::Receiver<Stage>,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Server {
    fn start(folder: &Path, model: &Path, threads: usize, careful: bool) -> ApiResult<Self> {
        let mut secret = [0u8; 24];
        getrandom::fill(&mut secret).map_err(|e| ApiError::new("core_error", e.to_string()))?;
        let key: String = secret.iter().map(|b| format!("{b:02x}")).collect();
        let threads = threads.to_string();
        let mut child = Command::new(folder.join(SERVER))
            .args(careful.then_some("--no-repack"))
            .arg("--model")
            .arg(model)
            .args(["--host", "127.0.0.1", "--port", "0", "--parallel", "1"])
            .args(["--ctx-size", &prompt::CONTEXT.to_string(), "--threads", &threads, "--threads-batch", &threads])
            // The computer keeps old conversations ready in memory. A phone has none to spare.
            .args(["--cache-ram", "0", "--ctx-checkpoints", "4", "--batch-size", "512"])
            .args(["--reasoning", "off", "--no-ui", "--offline", "--log-verbosity", "3", "--log-colors", "off"])
            .env("LD_LIBRARY_PATH", folder)
            .env("LLAMA_API_KEY", &key) // Not an argument: other programs can read those.
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| ApiError::new("model_failed", format!("The engine did not start: {e}")))?;
        let log = child.stderr.take().expect("the log was asked for");
        let (send, stage) = watch::channel(Stage::Loading);
        std::thread::spawn(move || follow(BufReader::new(log), &send));
        Ok(Self { model: model.to_owned(), child, key, stage })
    }
}

/// Reads the log to its end: a full pipe would freeze the engine.
fn follow(log: impl BufRead, stage: &watch::Sender<Stage>) {
    let mut last = VecDeque::new();
    for line in log.split(b'\n').map_while(Result::ok) {
        let line = String::from_utf8_lossy(&line).trim().to_owned();
        if let Some(address) = line.split("listening on ").nth(1).filter(|a| a.starts_with("http://127.0.0.1:")) {
            stage.send_replace(Stage::Ready(address.split_whitespace().next().unwrap_or(address).to_owned()));
        }
        if line.contains("error") || line.contains("failed") || line.contains("CANNOT LINK") {
            last.push_back(line);
            if last.len() > 4 {
                last.pop_front();
            }
        }
    }
    let reason: Vec<String> = last.into();
    stage.send_replace(Stage::Ended(reason.join("\n")));
}

pub struct Engine {
    folder: PathBuf,
    server: Arc<Mutex<Option<Server>>>,
    /// The process, for a close that cannot wait for an answer to end.
    child: Lock<Option<u32>>,
    uses: Arc<AtomicU64>,
    /// Set once the engine died. It is faster with its own copy of the weights, but that
    /// copy must stay in memory, and Android ends programs that hold too much. Without the
    /// copy the weights stay in the file, and Android can drop and read them as it likes.
    careful: AtomicBool,
    /// Words a second of the last answer that was long enough to tell.
    speed: Lock<Option<f64>>,
    /// How long an engine that nobody asks stays in the memory.
    pub idle: Duration,
    web: reqwest::Client,
}

/// Lets the engine rest once the answer ends, also when it ends because the user stopped it:
/// then the work on it is dropped in the middle, and nothing after it runs.
struct Used<'a>(&'a Engine);

impl Drop for Used<'_> {
    fn drop(&mut self) {
        self.0.rest();
    }
}

fn broke() -> ApiError {
    ApiError::new("engine_stopped", "The engine stopped while it answered.")
}

impl Engine {
    pub fn new(folder: PathBuf) -> Self {
        let web = reqwest::Client::builder().no_proxy().read_timeout(SILENCE).build().expect("a plain client");
        Self { folder, server: Arc::default(), child: Lock::default(), uses: Arc::default(), careful: AtomicBool::new(false), speed: Lock::default(), idle: IDLE, web }
    }

    /// The library, which holds the name of every kind of model it knows.
    pub fn library(&self) -> PathBuf {
        self.folder.join(LIBRARY)
    }

    pub async fn is_loaded(&self, model: &Path) -> bool {
        let server = self.server.lock().await;
        server.as_ref().is_some_and(|s| s.model == model && matches!(*s.stage.borrow(), Stage::Ready(_)))
    }

    /// Lets go of a model, so that its file can be deleted.
    pub async fn unload(&self, model: &Path) -> ApiResult<()> {
        let mut server = self.server.try_lock().map_err(|_| ApiError::new("model_busy", "The model is answering now."))?;
        if server.as_ref().is_some_and(|s| s.model == model) {
            *server = None;
        }
        Ok(())
    }

    /// How many words a second the last answer had. Each answer is told once.
    pub fn take_speed(&self) -> Option<f64> {
        self.speed.lock().unwrap().take()
    }

    pub fn close(&self) {
        if let Ok(mut server) = self.server.try_lock() {
            *server = None;
        } else if let Some(id) = self.child.lock().unwrap().take() {
            let _ = Command::new("kill").arg(id.to_string()).status();
        }
    }

    /// Streams an answer. Returns whether it was cut at its length limit.
    pub async fn answer(&self, model: &Path, threads: usize, messages: Vec<Value>, sampling: &Value, on_text: impl Fn(&str)) -> ApiResult<bool> {
        let said = AtomicBool::new(false);
        let on_text = |text: &str| {
            said.store(true, Ordering::Relaxed);
            on_text(text);
        };
        let first = self.try_answer(model, threads, messages.clone(), sampling, &on_text).await;
        let died = first.as_ref().is_err_and(|e| e.code == "engine_stopped" || e.code == "model_failed");
        if !died || self.careful.swap(true, Ordering::SeqCst) || said.load(Ordering::Relaxed) {
            return first;
        }
        self.try_answer(model, threads, messages, sampling, &on_text).await
    }

    async fn try_answer(&self, model: &Path, threads: usize, messages: Vec<Value>, sampling: &Value, on_text: impl Fn(&str)) -> ApiResult<bool> {
        let _used = Used(self);
        let mut server = self.server.lock().await;
        let ended = |s: &Server| matches!(*s.stage.borrow(), Stage::Ended(_));
        if !server.as_ref().is_some_and(|s| s.model == model && !ended(s)) {
            *server = None; // The old model leaves the memory before the new one comes.
            let fresh = Server::start(&self.folder, model, threads, self.careful.load(Ordering::SeqCst))?;
            *self.child.lock().unwrap() = Some(fresh.child.id());
            *server = Some(fresh);
        }
        let using = server.as_mut().expect("it was just started");
        let url = match tokio::time::timeout(START, ready(&mut using.stage)).await {
            Ok(Ok(url)) => url,
            Ok(Err(error)) => {
                *server = None;
                return Err(error);
            }
            Err(_) => {
                *server = None;
                return Err(ApiError::new("model_failed", "The model took too long to load."));
            }
        };
        let result = self.ask(&url, &using.key, messages, sampling, on_text).await;
        if result.as_ref().is_err_and(|e| e.code == "engine_stopped") {
            *server = None;
        }
        result
    }

    /// Ends the engine later, unless there is another question before that.
    fn rest(&self) {
        let use_number = self.uses.fetch_add(1, Ordering::SeqCst) + 1;
        let (uses, server, idle) = (self.uses.clone(), self.server.clone(), self.idle);
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(idle).await;
            if uses.load(Ordering::SeqCst) == use_number {
                if let Ok(mut server) = server.try_lock() {
                    *server = None;
                }
            }
        });
    }

    async fn ask(&self, url: &str, key: &str, messages: Vec<Value>, sampling: &Value, on_text: impl Fn(&str)) -> ApiResult<bool> {
        let mut request = json!({
            "messages": messages, "stream": true, "temperature": 0.3, "top_p": 0.85, "max_tokens": prompt::MAX_ANSWER,
        });
        for (name, value) in sampling.as_object().into_iter().flatten() {
            request[name] = value.clone();
        }
        let send = self.web.post(format!("{url}/v1/chat/completions")).bearer_auth(key).json(&request).send();
        let reply = send.await.map_err(|_| broke())?;
        if !reply.status().is_success() {
            let body: Value = reply.json().await.unwrap_or_default();
            return Err(refusal(&body["error"]));
        }
        let mut body = reply.bytes_stream();
        let mut pending = Vec::new();
        let mut cut = false;
        while let Some(part) = body.next().await {
            pending.extend_from_slice(&part.map_err(|_| broke())?);
            for line in crate::take_lines(&mut pending) {
                let Some((name, value)) = line.split_once(':') else { continue };
                if value.trim() == "[DONE]" {
                    return Ok(cut);
                }
                if name != "data" && name != "error" {
                    continue; // A sign that the engine is still busy.
                }
                let event: Value = serde_json::from_str(value)?;
                if name == "error" || !event["error"].is_null() {
                    return Err(refusal(if event["error"].is_null() { &event } else { &event["error"] }));
                }
                let timings = &event["timings"];
                if timings["predicted_n"].as_u64().is_some_and(|words| words >= ENOUGH_WORDS) {
                    *self.speed.lock().unwrap() = timings["predicted_per_second"].as_f64();
                }
                let choice = &event["choices"][0];
                if let Some(text) = choice["delta"]["content"].as_str().filter(|t| !t.is_empty()) {
                    on_text(text);
                }
                if let Some(reason) = choice["finish_reason"].as_str() {
                    cut = reason == "length";
                }
            }
        }
        Err(broke())
    }
}

async fn ready(stage: &mut watch::Receiver<Stage>) -> ApiResult<String> {
    let failed = |reason: &str| ApiError::new("model_failed", format!("The model did not load. {reason}"));
    let now = stage.wait_for(|s| !matches!(s, Stage::Loading)).await.map_err(|_| failed(""))?;
    match &*now {
        Stage::Ready(url) => Ok(url.clone()),
        Stage::Ended(reason) => Err(failed(reason)),
        Stage::Loading => unreachable!("waited for something else"),
    }
}

fn refusal(error: &Value) -> ApiError {
    let message = error["message"].as_str().unwrap_or("no reason given");
    let long = error["type"] == "exceed_context_size_error";
    ApiError::new(if long { "prompt_too_long" } else { "core_error" }, message)
}

#[cfg(test)]
mod tests {
    use super::super::tests::{answers, chunk, Reply};
    use super::*;

    /// A log that goes on: it ends only a while after its last line.
    struct Slow(Vec<&'static str>, watch::Receiver<Stage>);

    impl std::io::Read for Slow {
        fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
            if self.0.is_empty() {
                std::thread::sleep(Duration::from_millis(500));
                return Ok(0);
            }
            let line = self.0.remove(0).as_bytes();
            buffer[..line.len()].copy_from_slice(line);
            Ok(line.len())
        }
    }

    async fn ask(reply: Reply) -> (ApiResult<bool>, String) {
        let engine = Engine::new(PathBuf::new());
        let said = Lock::new(String::new());
        let url = answers(vec![reply]);
        let result = engine.ask(&url, "key", vec![], &Value::Null, |text| said.lock().unwrap().push_str(text)).await;
        (result, said.into_inner().unwrap())
    }

    #[tokio::test]
    async fn an_answer_arrives_whole_or_says_why_not() {
        let end = |reason: &str| format!("data: {{\"choices\":[{{\"delta\":{{}},\"finish_reason\":\"{reason}\"}}]}}\n\ndata: [DONE]\n\n");
        let (done, said) = ask(Reply::whole(format!("{}: busy\n\n{}{}", chunk("أه"), chunk("لا"), end("stop")))).await;
        assert_eq!((done.unwrap(), said.as_str()), (false, "أهلا"));
        let (done, _) = ask(Reply::whole(chunk("a") + &end("length"))).await;
        assert!(done.unwrap());

        let (lost, said) = ask(Reply::whole(chunk("half"))).await;
        assert_eq!((lost.unwrap_err().code.as_str(), said.as_str()), ("engine_stopped", "half"));
        let refused = r#"{"error":{"type":"exceed_context_size_error","message":"too long"}}"#;
        let (long, _) = ask(Reply { status: "400 Bad Request", ..Reply::whole(refused.into()) }).await;
        assert_eq!(long.unwrap_err().code, "prompt_too_long");
        let (late, _) = ask(Reply::whole(chunk("a") + &format!("data: {refused}\n\n"))).await;
        assert_eq!(late.unwrap_err().code, "prompt_too_long");
        let (other, _) = ask(Reply { status: "500 Oops", ..Reply::whole("not json".into()) }).await;
        assert_eq!(other.unwrap_err().code, "core_error");
    }

    #[test]
    fn the_log_tells_when_it_is_ready_and_why_it_ended() {
        let (send, mut stage) = watch::channel(Stage::Loading);
        let told = send.clone();
        let log = Slow(vec!["loading\n", "main: server is listening on http://127.0.0.1:4321\n"], stage.clone());
        std::thread::spawn(move || follow(BufReader::new(log), &told));
        assert_eq!(tauri::async_runtime::block_on(ready(&mut stage)).unwrap(), "http://127.0.0.1:4321");
        follow("loading\nmain: server is listening on http://127.0.0.1:4321\n".as_bytes(), &send);
        // The log ended, so in the end the process did too.
        assert!(matches!(&*stage.borrow(), Stage::Ended(reason) if reason.is_empty()));
        follow("a\nerror loading model: bad file\n".as_bytes(), &send);
        assert!(matches!(&*stage.borrow(), Stage::Ended(reason) if reason.contains("bad file")));
    }
}
