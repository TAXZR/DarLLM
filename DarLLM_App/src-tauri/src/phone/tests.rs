//! The phone's core as a whole, against a small site made here. The tests that need a
//! real engine and the internet are run by hand: see docs/DEVELOPMENT.md.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};

use sha2::{Digest, Sha256};

use super::*;

/// The machine that runs the tests may reach the internet through a proxy with its own certificate.
pub fn trust_test_proxy(builder: reqwest::ClientBuilder) -> reqwest::ClientBuilder {
    let Ok(pem) = std::env::var("SSL_CERT_FILE").map_err(|_| ()).and_then(|p| std::fs::read(p).map_err(|_| ())) else {
        return builder;
    };
    let all = reqwest::Certificate::from_pem_bundle(&pem).unwrap_or_default();
    all.into_iter().fold(builder, |b, one| b.add_root_certificate(one))
}

/// Serves one file. The first answers break off in the middle, `cuts` times.
fn site(content: Vec<u8>, cuts: usize, ranges: bool) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}/m.gguf", listener.local_addr().unwrap());
    let served = AtomicUsize::new(0);
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let mut start = 0;
            for line in BufReader::new(&stream).lines().map_while(Result::ok) {
                if let Some(range) = line.to_lowercase().strip_prefix("range: bytes=") {
                    start = range.trim_end_matches('-').parse().unwrap();
                }
                if line.is_empty() {
                    break;
                }
            }
            let start = if ranges { start } else { 0 };
            let rest = &content[start..];
            let status = if start > 0 { "206 Partial Content" } else { "200 OK" };
            let _ = write!(
                &stream,
                "HTTP/1.1 {status}\r\nContent-Length: {}\r\nContent-Range: bytes {start}-{}/{}\r\nConnection: close\r\n\r\n",
                rest.len(), content.len() - 1, content.len()
            );
            let cut = served.fetch_add(1, Ordering::SeqCst) < cuts;
            let _ = (&stream).write_all(if cut { &rest[..rest.len() / 2] } else { rest });
        }
    });
    address
}

fn model(url: String, content: &[u8]) -> Model {
    Model {
        id: "small".into(), name: "Small".into(), maker: "x".into(), about: "x".into(), license: "MIT".into(),
        license_url: "https://x".into(), memory: 1, active: 1, url, size: content.len() as u64,
        sha256: Sha256::digest(content).iter().map(|b| format!("{b:02x}")).collect(),
    }
}

fn names() -> Names {
    Names::new("QTI", "SM8550", "Adreno (TM) 740")
}

fn phone(data: &Path) -> Phone {
    let engine = std::env::var("DARLLM_TEST_ENGINE").unwrap_or_default();
    Phone::new(data.into(), engine.into(), Arc::new(|_, _| {}), Arc::new(names), Arc::new(|| true)).unwrap()
}

/// Tauri runs these on any thread. Only the build for Android would notice otherwise.
#[allow(dead_code)]
fn work_can_move_between_threads(phone: &'static Phone, stopped: oneshot::Receiver<()>) {
    fn check(_: impl Send) {}
    check(phone.call("", json!({})));
    check(phone.answer("", "", "", None, |_| {}, stopped));
}

async fn finished(phone: &Phone) -> Value {
    loop {
        let job = phone.call("model_job", json!({})).await.unwrap()["job"].clone();
        if job["state"] != "running" && job["state"] != "checking" {
            return job;
        }
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
    }
}

#[tokio::test]
async fn a_cut_download_goes_on_and_becomes_the_model_that_answers() {
    for ranges in [true, false] {
        let data = tempfile::tempdir().unwrap();
        let content: Vec<u8> = (0..300_000u32).map(|n| (n % 251) as u8).collect();
        let phone = phone(data.path());
        assert_eq!(phone.call("engine_status", json!({})).await.unwrap()["state"], "no_model");
        phone.found.lock().unwrap().push(model(site(content.clone(), 1, ranges), &content));
        phone.call("download_model", json!({ "model_id": "small" })).await.unwrap();
        assert_eq!(finished(&phone).await["state"], "done");
        assert_eq!(std::fs::read(data.path().join("models/small/Small.gguf")).unwrap(), content);
        let status = phone.call("engine_status", json!({})).await.unwrap();
        assert_eq!((&status["state"], &status["model"]), (&json!("ready"), &json!("Small")));
        phone.call("remove_model_file", json!({ "model_id": "gguf:small/Small" })).await.unwrap();
        assert!(!data.path().join("models/small").exists());
    }
}

#[tokio::test]
async fn a_download_that_began_before_a_restart_goes_on() {
    let data = tempfile::tempdir().unwrap();
    let content = vec![7u8; 200_000];
    let small = model(site(content.clone(), 0, true), &content);
    let shelf = Shelf::new(data.path().join("models"));
    shelf.begin(&small).unwrap();
    std::fs::write(shelf.part(&small), &content[..50_000]).unwrap();
    let phone = phone(data.path());
    let list = phone.call("model_list", json!({})).await.unwrap();
    let item = list["models"].as_array().unwrap().iter().find(|m| m["id"] == "small").unwrap();
    assert_eq!((&item["done"], &item["tested"]), (&json!(50_000), &json!(false)));
    phone.call("download_model", json!({ "model_id": "small" })).await.unwrap();
    assert_eq!(finished(&phone).await["state"], "done");
}

#[tokio::test]
async fn a_wrong_file_is_deleted() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    phone.found.lock().unwrap().push(model(site(vec![1u8; 5000], 0, true), &vec![2u8; 5000]));
    phone.call("download_model", json!({ "model_id": "small" })).await.unwrap();
    assert_eq!(finished(&phone).await["error"], "download_damaged");
    assert!(!data.path().join("models/small/Small.gguf.part").exists());
    phone.call("discard_download", json!({ "model_id": "small" })).await.unwrap();
    assert!(!data.path().join("models/small").exists());
}

#[tokio::test]
async fn specs_are_read_only_when_allowed() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let list = phone.call("model_list", json!({})).await.unwrap();
    assert_eq!((&list["allowed"], &list["device"]), (&Value::Null, &Value::Null));
    phone.call("allow_device_specs", json!({ "allowed": true })).await.unwrap();
    // Where the memory cannot be read, such as on Windows, there is no guess.
    let device = phone.call("model_list", json!({})).await.unwrap()["device"].clone();
    assert_eq!(device["ram"].as_u64().is_some_and(|ram| ram > 0), cfg!(any(target_os = "linux", target_os = "android")));
    if !device.is_null() {
        assert_eq!((&device["chip"], &device["gpu"]), (&json!("Snapdragon 8 Gen 2"), &json!("Adreno 740")));
        assert_eq!(device["measured"], true);
    }
    assert!(phone.settings.get().read_rate.is_some());
    phone.call("allow_device_specs", json!({ "allowed": false })).await.unwrap();
    assert_eq!(phone.call("model_list", json!({})).await.unwrap()["device"], Value::Null);
    assert_eq!(phone.settings.get().read_rate, None);
}

#[tokio::test]
async fn who_allowed_the_shorter_question_is_asked_again() {
    for (before, now) in [(json!(true), Value::Null), (json!(false), json!(false)), (Value::Null, Value::Null)] {
        let data = tempfile::tempdir().unwrap();
        std::fs::write(data.path().join("settings.json"), json!({ "specs_allowed": before }).to_string()).unwrap();
        let list = phone(data.path()).call("model_list", json!({})).await.unwrap();
        assert_eq!((&list["allowed"], &list["device"]), (&now, &Value::Null));
    }
}

#[cfg(unix)]
#[tokio::test]
async fn the_speed_of_real_answers_is_kept_when_that_is_allowed() {
    let end = |words: u64, speed: f64| {
        let last = json!({ "choices": [{ "delta": {}, "finish_reason": "stop" }], "timings": { "predicted_n": words, "predicted_per_second": speed } });
        Reply::whole(format!("{}data: {last}\n\ndata: [DONE]\n\n", chunk("هلا")))
    };
    let data = tempfile::tempdir().unwrap();
    let server = answers(vec![end(200, 9.0), end(5, 99.0), end(200, 10.0), end(200, 6.0)]);
    let phone = phone_with_engine(data.path(), &server);
    let mut big = model("https://x".into(), b"x");
    big.active = 2_000_000_000;
    phone.shelf.begin(&big).unwrap();
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
    let mut kept = Vec::new();
    for turn in 0..4 {
        if turn == 1 {
            phone.call("allow_device_specs", json!({ "allowed": true })).await.unwrap();
        }
        let (_stop, stopped) = oneshot::channel();
        phone.answer(&id, &format!("سؤال {turn}"), "", None, |_| {}, stopped).await.unwrap();
        kept.push(phone.settings.get().answer_rate);
    }
    assert_eq!(kept, [None, None, Some(20_000_000_000), Some(20_000_000_000)]);
}

/// How near the measurement is to a real engine on this computer.
#[cfg(unix)]
#[tokio::test]
#[ignore]
async fn the_measurement_is_near_a_real_answer() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let mut real = model("https://x".into(), b"x");
    real.active = std::env::var("DARLLM_TEST_ACTIVE").unwrap().parse().unwrap();
    phone.shelf.begin(&real).unwrap();
    std::os::unix::fs::symlink(std::env::var("DARLLM_TEST_MODEL").unwrap(), phone.shelf.path(&real)).unwrap();
    phone.call("allow_device_specs", json!({ "allowed": true })).await.unwrap();
    phone.call("model_list", json!({})).await.unwrap();
    let guess = phone.power().unwrap().rate as f64 / 1e9;
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
    let (_stop, stopped) = oneshot::channel();
    phone.answer(&id, "اكتب لي ست جمل عن البحر", "", None, |_| {}, stopped).await.unwrap();
    println!("== measured {guess:.1} GB/s, answered {:?}", phone.settings.get().answer_rate.map(|rate| rate as f64 / 1e9));
}

#[cfg(unix)]
#[tokio::test]
async fn an_edited_question_is_answered_without_what_came_after_it() {
    let end = |text: &str| {
        let last = json!({ "choices": [{ "delta": {}, "finish_reason": "stop" }] });
        Reply::whole(format!("{}data: {last}\n\ndata: [DONE]\n\n", chunk(text)))
    };
    let data = tempfile::tempdir().unwrap();
    let (server, asked) = recorded(vec![end("جواب1"), end("جواب2"), end("جواب3"), end("جواب4")]);
    let phone = phone_with_engine(data.path(), &server);
    phone.shelf.begin(&model("https://x".into(), b"x")).unwrap();
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
    let edit = |question: usize, text: &str| Some(serde_json::from_value(json!({ "question": question, "text": text })).unwrap());
    for (message, replaces) in [("سؤال1", None), ("سؤال2", None), ("سؤال3", None), ("معدل", edit(1, "سؤال2"))] {
        let (_stop, stopped) = oneshot::channel();
        phone.answer(&id, message, "", replaces, |_| {}, stopped).await.unwrap();
    }
    let last = asked.lock().unwrap().last().unwrap().clone();
    assert!(last.contains("جواب1") && last.contains("معدل") && !last.contains("سؤال2") && !last.contains("سؤال3"), "{last}");
    let said = |chat: Value| chat["conversation"]["messages"].as_array().unwrap().iter().map(|m| m["content"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
    let chat = || phone.call("current_chat", json!({ "conversation_id": id }));
    assert_eq!(said(chat().await.unwrap()), ["سؤال1", "جواب1", "معدل", "جواب4"]);
    let (_stop, stopped) = oneshot::channel();
    let wrong = phone.answer(&id, "س", "", edit(1, "سؤال2"), |_| {}, stopped).await.unwrap_err();
    assert_eq!(wrong.code, "chat_changed");
    phone.call("show_version", json!({ "conversation_id": id, "question": 1, "text": "معدل", "version": 0 })).await.unwrap();
    assert_eq!(said(chat().await.unwrap())[2..], ["سؤال2", "جواب2", "سؤال3", "جواب3"]);
    phone.call("rename_chat", json!({ "conversation_id": id, "title": "اسم" })).await.unwrap();
    assert_eq!(phone.call("conversations", json!({})).await.unwrap()["conversations"][0]["title"], "اسم");
}

#[tokio::test]
async fn without_a_model_nothing_is_stored() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
    let (_stop, stopped) = oneshot::channel();
    assert_eq!(phone.answer(&id, "هلا", "", None, |_| {}, stopped).await.unwrap_err().code, "no_model");
    assert_eq!(phone.call("conversations", json!({})).await.unwrap()["conversations"][0]["message_count"], 0);
    assert_eq!(phone.call("run_skill", json!({})).await.unwrap_err().code, "forbidden");
}

#[tokio::test]
async fn a_download_that_cannot_go_on_says_why() {
    let data = tempfile::tempdir().unwrap();
    let mut phone = phone(data.path());
    phone.downloads.waits = &[0, 0];
    let content = vec![3u8; 100_000];
    let refused = Reply { status: "404 Not Found", ..Reply::whole(String::new()) };
    let nobody = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap(); // Closed again at once.
    for (url, code) in [(answers(vec![refused]), "download_refused"), (format!("http://{nobody}/m"), "offline")] {
        *phone.found.lock().unwrap() = vec![model(url, &content)];
        phone.call("download_model", json!({ "model_id": "small" })).await.unwrap();
        let job = finished(&phone).await;
        assert_eq!((&job["state"], &job["error"]), (&json!("failed"), &json!(code)));
    }
    phone.found.lock().unwrap()[0].size = 1 << 60;
    phone.call("discard_download", json!({ "model_id": "small" })).await.unwrap();
    let full = phone.call("download_model", json!({ "model_id": "small" })).await.unwrap_err();
    assert_eq!(full.code, "disk_full");
    assert!(!data.path().join("models/small").exists());
}

#[tokio::test]
async fn a_download_can_wait_and_only_one_runs() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let content = vec![9u8; 100_000];
    // It sends nothing more after its first bytes, and does not hang up either.
    let slow = Reply { length: Some(content.len()), hold: true, ..Reply::whole("\t".repeat(1000)) };
    let mut other = model("http://127.0.0.1:9/x".into(), &content);
    other.id = "other".into();
    *phone.found.lock().unwrap() = vec![model(answers(vec![slow]), &content), other];
    phone.call("download_model", json!({ "model_id": "small" })).await.unwrap();
    while phone.call("model_job", json!({})).await.unwrap()["job"]["done"] != json!(1000) {
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
    }
    let busy = phone.call("download_model", json!({ "model_id": "other" })).await.unwrap_err();
    assert_eq!(busy.code, "model_busy");
    phone.call("pause_download", json!({})).await.unwrap();
    assert_eq!(finished(&phone).await["state"], "paused");
    assert_eq!(std::fs::metadata(data.path().join("models/small/Small.gguf.part")).unwrap().len(), 1000);
}

/// What the stand-in for a server sends back.
pub struct Reply {
    pub status: &'static str,
    pub body: String,
    /// The length that it promises. Without it the end of the connection is the end.
    pub length: Option<usize>,
    /// Stay connected, and send nothing more.
    pub hold: bool,
}

impl Reply {
    pub fn whole(body: String) -> Self {
        Self { status: "200 OK", body, length: None, hold: false }
    }
}

/// A server that gives each request the next of these replies.
pub fn answers(replies: Vec<Reply>) -> String {
    recorded(replies).0
}

/// The same, and what each request said.
pub fn recorded(replies: Vec<Reply>) -> (String, Arc<Mutex<Vec<String>>>) {
    let asked = Arc::new(Mutex::new(Vec::new()));
    let said = asked.clone();
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    std::thread::spawn(move || {
        let mut open = Vec::new();
        for reply in replies {
            let (stream, _) = listener.accept().unwrap();
            let mut length = 0;
            let mut request = BufReader::new(&stream);
            loop {
                let mut line = String::new();
                if request.read_line(&mut line).unwrap_or(0) == 0 || line.trim().is_empty() {
                    break;
                }
                if let Some(size) = line.to_lowercase().strip_prefix("content-length:") {
                    length = size.trim().parse().unwrap();
                }
            }
            let mut body = String::new();
            let _ = std::io::Read::take(&mut request, length).read_to_string(&mut body);
            said.lock().unwrap().push(body);
            let promised = reply.length.map(|n| format!("Content-Length: {n}\r\n")).unwrap_or_default();
            let _ = write!(&stream, "HTTP/1.1 {}\r\n{promised}Connection: close\r\n\r\n{}", reply.status, reply.body);
            if reply.hold {
                open.push(stream);
            }
        }
        if !open.is_empty() {
            std::thread::sleep(std::time::Duration::from_secs(20));
        }
    });
    (address, asked)
}

/// One piece of an answer, as llama-server sends it.
pub fn chunk(text: &str) -> String {
    format!("data: {}\n\n", json!({ "choices": [{ "delta": { "content": text } }] }))
}

/// A phone with a model, whose engine is a small script that says that `server` is ready.
#[cfg(unix)]
fn phone_with_engine(data: &Path, server: &str) -> Phone {
    use std::os::unix::fs::PermissionsExt;
    let program = data.join("libllama-server.so");
    std::fs::write(&program, format!("#!/bin/sh\necho 'main: server is listening on {server}' >&2\nexec sleep 30\n")).unwrap();
    std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
    let phone = Phone::new(data.into(), data.into(), Arc::new(|_, _| {}), Arc::new(names), Arc::new(|| true)).unwrap();
    let small = model("https://x".into(), b"x");
    phone.shelf.begin(&small).unwrap();
    std::fs::write(phone.shelf.path(&small), b"x").unwrap();
    phone
}

#[cfg(unix)]
#[tokio::test]
async fn a_conversation_is_answered_stopped_and_deleted() {
    let data = tempfile::tempdir().unwrap();
    let end = "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n\n";
    let server = answers(vec![Reply::whole(chunk("هلا") + end), Reply { hold: true, ..Reply::whole(chunk("نصف")) }]);
    let mut phone = phone_with_engine(data.path(), &server);
    phone.engine.idle = std::time::Duration::from_millis(300);
    let path = phone.shelf.path(&model("https://x".into(), b"x"));
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();

    let lines = Mutex::new(Vec::new());
    let (_stop, stopped) = oneshot::channel();
    phone.answer(&id, "أهلين", "", None, |line| lines.lock().unwrap().push(line), stopped).await.unwrap();
    assert_eq!(
        lines.into_inner().unwrap(),
        [json!({ "progress": { "stage": "load", "done": 0, "total": 0 } }), json!({ "chunk": "هلا" }), json!({ "done": true, "cut": false })]
    );
    assert!(phone.engine.is_loaded(&path).await);

    // Stopped in the middle: what was said stays, there is no last line, and it is busy until then.
    let (stop, stopped) = oneshot::channel();
    let lines = Mutex::new(Vec::new());
    let answer = phone.answer(&id, "كمل", "", None, |line| lines.lock().unwrap().push(line), stopped);
    let other = async {
        while lines.lock().unwrap().is_empty() {
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        let busy = phone.call("delete_chat", json!({ "conversation_id": id })).await.unwrap_err();
        assert_eq!(busy.code, "chat_busy");
        stop.send(()).unwrap();
    };
    tokio::join!(answer, other).0.unwrap();
    assert_eq!(lines.into_inner().unwrap(), [json!({ "chunk": "نصف" })]);
    let chat = phone.call("current_chat", json!({ "conversation_id": id })).await.unwrap();
    assert_eq!(chat["conversation"]["messages"][3]["content"], "نصف");
    assert_eq!(chat["conversation"]["messages"][3]["cut"], true);

    // The memory is free again a while after a stop too.
    assert!(phone.engine.is_loaded(&path).await);
    tokio::time::sleep(std::time::Duration::from_millis(900)).await;
    assert!(!phone.engine.is_loaded(&path).await);

    phone.call("delete_chat", json!({ "conversation_id": id })).await.unwrap();
    assert_eq!(phone.call("conversations", json!({})).await.unwrap()["conversations"], json!([]));
}

/// What the model and the search service were asked, by a phone whose engine says `said` in turn.
#[cfg(unix)]
struct Searching {
    phone: Phone,
    engine: Arc<Mutex<Vec<String>>>,
    service: Arc<Mutex<Vec<String>>>,
    _data: tempfile::TempDir,
}

#[cfg(unix)]
impl Searching {
    fn new(said: &[&str]) -> Self {
        let data = tempfile::tempdir().unwrap();
        let end = "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n\n";
        let (server, engine) = recorded(said.iter().map(|text| Reply::whole(chunk(text) + end)).collect());
        let page = json!({ "results": [{ "url": "https://ksu.edu.sa/p", "title": "KSU", "content": "1957", "score": 0.9 }] });
        let (address, service) = recorded((0..3).map(|_| Reply::whole(page.to_string())).collect());
        let mut phone = phone_with_engine(data.path(), &server);
        phone.searcher.1 = address;
        Self { phone, engine, service, _data: data }
    }

    async fn chat(&self) -> String {
        self.phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned()
    }

    async fn say(&self, id: &str, message: &str, today: &str) {
        let (_stop, stopped) = oneshot::channel();
        self.phone.answer(id, message, today, None, |_| {}, stopped).await.unwrap();
    }

    fn searches(&self) -> usize {
        self.service.lock().unwrap().len()
    }
}

#[cfg(unix)]
#[tokio::test]
async fn nothing_is_searched_until_the_user_allows_it() {
    let one = Searching::new(&["من عندي", "من عندي", "founding", "1957", "من عندي"]);
    let id = one.chat().await;
    one.say(&id, "متى تأسست الجامعة", "").await;
    one.phone.call("set_web_search", json!({ "key": "tvly-x" })).await.unwrap();
    one.say(&id, "متى تأسست جامعتي", "").await;
    assert_eq!(one.searches(), 0); // A key alone is no permission.
    one.phone.call("set_web_search", json!({ "enabled": true })).await.unwrap();
    one.say(&id, "متى تأسست الكلية", "").await;
    assert_eq!(one.searches(), 1);
    one.phone.call("set_web_search", json!({ "enabled": false })).await.unwrap();
    one.say(&id, "متى تأسس القسم", "").await;
    assert_eq!(one.searches(), 1);
}

#[cfg(unix)]
#[tokio::test]
async fn an_answer_that_may_repeat_the_memory_stays_out_of_the_query() {
    for (notes, told) in [("", true), ("راتبي 9000", false)] {
        let one = Searching::new(&["تسعة آلاف", "founding", "1957"]);
        one.phone.call("save_memory", json!({ "notes": notes, "enabled": true })).await.unwrap();
        let id = one.chat().await;
        one.say(&id, "كم راتبي", "").await;
        one.phone.call("set_web_search", json!({ "enabled": true })).await.unwrap();
        one.say(&id, "متى تأسست الجامعة", "").await;
        let plan = one.engine.lock().unwrap()[1].clone();
        assert!(plan.contains("كم راتبي") && !plan.contains("9000"));
        assert_eq!(plan.contains("تسعة آلاف"), told);
    }
}

#[cfg(unix)]
#[tokio::test]
async fn a_question_beside_a_long_memory_is_answered_without_the_web() {
    let one = Searching::new(&["من عندي"]);
    one.phone.call("save_memory", json!({ "notes": "9".repeat(3900), "enabled": true })).await.unwrap();
    one.phone.call("set_web_search", json!({ "enabled": true })).await.unwrap();
    let id = one.chat().await;
    one.say(&id, &format!("متى تأسست الجامعة {}", "😀".repeat(400)), "").await;
    assert_eq!(one.searches(), 0);
    let chat = one.phone.call("current_chat", json!({ "conversation_id": id })).await.unwrap();
    assert_eq!(chat["conversation"]["messages"][1]["content"], "من عندي");
}

#[cfg(unix)]
#[tokio::test]
async fn the_model_is_told_the_date_where_the_user_is() {
    let one = Searching::new(&["founding", "1957", "founding", "1957"]);
    one.phone.call("set_web_search", json!({ "enabled": true })).await.unwrap();
    let id = one.chat().await;
    let utc = store::today("");
    // One day around UTC is somewhere on earth. Anything else is not a date to pass on.
    let near = (1..=31).map(|day| format!("{}{day:02}", &utc[..8])).find(|day| *day != utc && store::today(day) == *day).unwrap();
    one.say(&id, "متى تأسست الجامعة", &near).await;
    one.say(&id, "متى تأسست الكلية", "1999-01-01").await;
    let asked = one.engine.lock().unwrap().clone();
    assert!(asked[0].contains(&near) && asked[1].contains(&near));
    assert!(asked[2].contains(&utc) && !asked[2].contains("1999-01-01"));
}

/// DARLLM_TEST_ENGINE is a folder with llama.cpp for this computer, where llama-server is
/// also there as libllama-server.so. DARLLM_TEST_MODEL is any small GGUF file.
#[cfg(unix)]
#[tokio::test]
#[ignore]
async fn a_real_engine_answers_remembers_and_stops() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let small = model("https://x".into(), b"x");
    phone.shelf.begin(&small).unwrap();
    std::os::unix::fs::symlink(std::env::var("DARLLM_TEST_MODEL").unwrap(), phone.shelf.path(&small)).unwrap();
    println!("== {} parameters", phone.shelf.parameters(&small).unwrap());
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
    for question in ["اسمي فهد. قل هلا.", "وش اسمي؟"] {
        let lines = Mutex::new(Vec::new());
        let (_stop, stopped) = oneshot::channel();
        phone.answer(&id, question, "", None, |line| lines.lock().unwrap().push(line), stopped).await.unwrap();
        let lines = lines.into_inner().unwrap();
        assert_eq!(lines.last().unwrap(), &json!({ "done": true, "cut": false }));
        println!("{question} -> {}", lines.iter().filter_map(|l| l["chunk"].as_str()).collect::<String>());
    }
    let chat = phone.call("current_chat", json!({ "conversation_id": id })).await.unwrap();
    assert!(chat["conversation"]["messages"][3]["content"].as_str().unwrap().contains("فهد"));

    // Android may end the engine at any time. The next question starts it again.
    let folder = std::env::var("DARLLM_TEST_ENGINE").unwrap();
    assert!(std::process::Command::new("pkill").args(["-9", "-f", &format!("{folder}/libllama")]).status().unwrap().success());

    let (stop, stopped) = oneshot::channel();
    let stop = Mutex::new(Some(stop));
    let on_line = |line: Value| {
        if line["chunk"].is_string() {
            let _ = stop.lock().unwrap().take().map(|s| s.send(()));
        }
    };
    phone.answer(&id, "عد من واحد إلى مئة", "", None, on_line, stopped).await.unwrap();
    let chat = phone.call("current_chat", json!({ "conversation_id": id })).await.unwrap();
    assert_eq!(chat["conversation"]["messages"].as_array().unwrap().len(), 6);
    phone.call("remove_model_file", json!({ "model_id": "gguf:small/Small" })).await.unwrap();
}

#[cfg(unix)]
#[tokio::test]
#[ignore]
async fn the_real_web_is_read_before_the_answer() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let small = model("https://x".into(), b"x");
    phone.shelf.begin(&small).unwrap();
    std::os::unix::fs::symlink(std::env::var("DARLLM_TEST_MODEL").unwrap(), phone.shelf.path(&small)).unwrap();
    phone.call("set_web_search", json!({ "enabled": true })).await.unwrap();
    for question in ["متى تأسست جامعة الملك سعود", "انا طفشان"] {
        let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
        let (_stop, stopped) = oneshot::channel();
        phone.answer(&id, question, "", None, |_| {}, stopped).await.unwrap();
        let chat = phone.call("current_chat", json!({ "conversation_id": id })).await.unwrap();
        let answer = &chat["conversation"]["messages"][1];
        println!("{question} -> {}\n{:#}", answer["content"], answer["web"]);
        assert_eq!(answer["web"]["state"] == "read", question.starts_with("متى"));
    }
}

#[tokio::test]
#[ignore]
async fn a_broken_model_says_so() {
    let data = tempfile::tempdir().unwrap();
    let phone = phone(data.path());
    let small = model("https://x".into(), b"x");
    phone.shelf.begin(&small).unwrap();
    std::fs::write(phone.shelf.path(&small), b"GGUF but not really").unwrap();
    let id = phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
    let (_stop, stopped) = oneshot::channel();
    let error = phone.answer(&id, "هلا", "", None, |_| {}, stopped).await.unwrap_err();
    assert_eq!(error.code, "model_failed", "{error:?}");
    println!("{}", error.message);
}

#[tokio::test]
#[ignore]
async fn the_real_site_has_models_for_a_phone() {
    let web = web_client().unwrap();
    let engine = std::env::var("DARLLM_TEST_LIBRARY").unwrap();
    for (words, ram) in [("", 8e9), ("", 4e9), ("qwen coder", 8e9)] {
        let found = search::find(&web, search::SITE, words, &catalog::tested(), Some(Power { ram: ram as u64, rate: device::USUAL_RATE }), engine.clone().into()).await.unwrap();
        println!("== {words:?} {ram}");
        for m in &found {
            println!("{} | {} | {:.2} GB, needs {:.2} | {}", m.about, m.license, m.size as f64 / 1e9, m.memory as f64 / 1e9, m.url);
        }
        assert!(!found.is_empty());
    }
}
