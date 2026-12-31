//! The computer and the phone together, over real TLS on this machine. Core is a small stand-in.

use std::sync::atomic::{AtomicUsize, Ordering};

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::oneshot;

use super::*;
use crate::phone::{Names, Phone};

#[derive(Default)]
struct Core {
    asked: Mutex<Vec<(String, Value)>>,
    /// What lend_stream answers: the status, and then parts of the body.
    status: Mutex<Option<(&'static str, String)>>,
    parts: Mutex<Vec<String>>,
    /// Stays open after the parts, as a model that still thinks.
    hangs: bool,
    /// Answers whose reader went away.
    left: AtomicUsize,
}

fn chunk(text: &str) -> String {
    format!("{}\n", json!({ "chunk": text }))
}

/// Core over HTTP, since that is what `reqwest::Response` comes from.
async fn start_core(core: Arc<Core>) -> AskCore {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}/api", listener.local_addr().unwrap());
    let seen = core.clone();
    tokio::spawn(async move {
        loop {
            let (mut stream, _) = listener.accept().await.unwrap();
            let core = seen.clone();
            tokio::spawn(async move {
                let mut raw = Vec::new();
                let asked: Value = loop {
                    let mut part = [0; 4096];
                    let count = stream.read(&mut part).await.unwrap();
                    raw.extend_from_slice(&part[..count]);
                    let text = String::from_utf8_lossy(&raw);
                    if let Some(whole) = text.split_once("\r\n\r\n").and_then(|(_, body)| serde_json::from_str(body).ok()) {
                        break whole;
                    }
                };
                let method = asked["method"].as_str().unwrap().to_owned();
                core.asked.lock().unwrap().push((method.clone(), asked["params"].clone()));
                if method == "lend_status" {
                    let body = json!({ "model": "Qwen", "room": 5000, "secret": "x" }).to_string();
                    let _ = stream.write_all(format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len()).as_bytes()).await;
                    return;
                }
                stream.write_all(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n").await.unwrap();
                let parts = core.parts.lock().unwrap().clone();
                for part in parts {
                    stream.write_all(part.as_bytes()).await.unwrap();
                }
                if core.hangs {
                    let _ = stream.read(&mut [0; 1]).await;
                    core.left.fetch_add(1, Ordering::SeqCst);
                }
            });
        }
    });
    Arc::new(move |method, params| {
        let (core, url) = (core.clone(), url.clone());
        Box::pin(async move {
            if let Some((only, code)) = &*core.status.lock().unwrap() {
                if *only == method {
                    return Err(ApiError::new(code, "C:\\Users\\someone\\secret"));
                }
            }
            let web = reqwest::Client::builder().no_proxy().build().unwrap();
            Ok(web.post(url).json(&json!({ "method": method, "params": params })).send().await?)
        })
    })
}

struct Rig {
    core: Arc<Core>,
    lending: Arc<Lending>,
    phone: Arc<Phone>,
    _dirs: (tempfile::TempDir, tempfile::TempDir),
}

fn new_phone(dir: &tempfile::TempDir) -> Phone {
    Phone::new(dir.path().into(), "".into(), Arc::new(|_, _| {}), Arc::new(|| Names::new("", "", "")), Arc::new(|| true)).unwrap()
}

/// Both sides are here, which the app itself refuses.
fn at_this_machine(lending: &mut Arc<Lending>) {
    let lending = Arc::get_mut(lending).unwrap();
    lending.home = || Home { addresses: vec![Ipv4Addr::LOCALHOST], public: false };
    lending.welcomes = crate::link::may_call;
}

async fn computer(dir: &tempfile::TempDir, core: Arc<Core>) -> Arc<Lending> {
    let mut lending = Lending::new(Some(dir.path().into()), start_core(core).await);
    at_this_machine(&mut lending);
    lending
}

/// A computer that is on. No phone is paired yet.
async fn rig(core: Core) -> Rig {
    let dirs = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    let core = Arc::new(core);
    // Tests run side by side, and each needs a port of its own.
    let free = std::net::TcpListener::bind("0.0.0.0:0").unwrap().local_addr().unwrap().port();
    fs::write(dirs.0.path().join("lending.json"), json!({ "port": free }).to_string()).unwrap();
    let lending = computer(&dirs.0, core.clone()).await;
    lending.turn(true).await.unwrap();
    Rig { core, lending, phone: Arc::new(new_phone(&dirs.1)), _dirs: dirs }
}

impl Rig {
    async fn pair(&self) -> ApiResult<Value> {
        self.phone.pair_computer(&self.lending.new_invite().unwrap().text(), "جوال طلال").await
    }

    async fn ask(&self, stopped: oneshot::Receiver<()>) -> (ApiResult<()>, Vec<Value>, String) {
        let chat = self.phone.call("new_chat", json!({})).await.unwrap()["conversation_id"].as_str().unwrap().to_owned();
        let lines = Mutex::new(Vec::new());
        let result = self.phone.answer(&chat, "وش أخبارك؟", "", None, |line| lines.lock().unwrap().push(line), stopped).await;
        (result, lines.into_inner().unwrap(), chat)
    }

    async fn answer(&self) -> ApiResult<Vec<Value>> {
        let (_stop, stopped) = oneshot::channel();
        let (result, lines, _) = self.ask(stopped).await;
        result.map(|()| lines)
    }

    fn asked(&self, method: &str) -> Vec<Value> {
        self.core.asked.lock().unwrap().iter().filter(|(name, _)| name == method).map(|(_, params)| params.clone()).collect()
    }
}

fn says(parts: &[String]) -> Core {
    Core { parts: Mutex::new(parts.to_vec()), ..Core::default() }
}

async fn until(what: impl Fn() -> bool) {
    timeout(Duration::from_secs(10), async {
        while !what() {
            sleep(Duration::from_millis(10)).await;
        }
    }).await.expect("it did not happen");
}

#[tokio::test]
async fn it_is_off_until_the_user_turns_it_on() {
    let dir = tempfile::tempdir().unwrap();
    let lending = computer(&dir, Arc::default()).await;
    lending.resume().await.unwrap();
    assert!(!lending.status().on && !lending.status().listening);
    assert_eq!(lending.invite().err().unwrap().code, "phones_off");
    assert!(!dir.path().join("lending.json").exists());
}

#[tokio::test]
async fn a_paired_phone_gets_answers_from_the_computers_model() {
    let rig = rig(says(&[json!({ "progress": { "stage": "load", "done": 0, "total": 0 } }).to_string() + "\n", chunk("أبشر، "), chunk("بخير")[..9].into(), chunk("بخير")[9..].into(), "{\"done\":true,\"cut\":true}\n".into()])).await;
    let told = rig.pair().await.unwrap();
    assert_eq!(told["computer"], json!({ "name": super::computer(), "model": "Qwen" }));
    let status = rig.phone.call("engine_status", json!({})).await.unwrap();
    assert_eq!((&status["state"], &status["model"]), (&json!("ready"), &json!(format!("Qwen · {}", super::computer()))));
    let models = rig.phone.call("models", json!({})).await.unwrap();
    assert_eq!((&models["models"][0]["id"], &models["models"][0]["provider"]), (&json!("computer"), &json!("computer")));

    let (_stop, stopped) = oneshot::channel();
    let (result, lines, chat) = rig.ask(stopped).await;
    result.unwrap();
    assert_eq!(lines, [
        json!({ "progress": { "stage": "load", "done": 0, "total": 0 } }),
        json!({ "chunk": "أبشر، " }), json!({ "chunk": "بخير" }), json!({ "done": true, "cut": true }),
    ]);
    // The conversation is on the phone.
    let kept = rig.phone.call("current_chat", json!({ "conversation_id": chat })).await.unwrap();
    assert_eq!(kept["conversation"]["messages"][1]["content"], "أبشر، بخير");
    // Core heard only the two methods that lend a model, and only what the model must read.
    let sent = &rig.asked("lend_stream")[0];
    assert_eq!(sent["messages"].as_array().unwrap().len(), 2);
    assert_eq!(sent["messages"][1], json!({ "role": "user", "content": "وش أخبارك؟" }));
    assert!(sent["messages"][0]["content"].as_str().unwrap().contains("own computer"));
    assert!(rig.core.asked.lock().unwrap().iter().all(|(method, _)| method == "lend_status" || method == "lend_stream"));
    // Neither side keeps the other's secret in the open.
    let file = fs::read_to_string(rig._dirs.0.path().join("lending.json")).unwrap();
    let phone: Value = serde_json::from_slice(&fs::read(rig._dirs.1.path().join("settings.json")).unwrap()).unwrap();
    assert!(!file.contains(phone["computer"]["key"].as_str().unwrap()));
    assert_eq!(rig.lending.status().phones[0].name, "جوال طلال");
}

#[tokio::test]
async fn a_code_works_once_and_not_for_ever() {
    let rig = rig(Core::default()).await;
    let code = rig.lending.new_invite().unwrap().text();
    rig.phone.pair_computer(&code, "a").await.unwrap();
    assert!(!rig.lending.status().inviting);
    let other = tempfile::tempdir().unwrap();
    let other = new_phone(&other);
    assert_eq!(other.pair_computer(&code, "b").await.unwrap_err().code, "computer_code_old");
    // A newer code ends the one before it, and so does closing the window.
    let first = rig.lending.new_invite().unwrap().text();
    let second = rig.lending.new_invite().unwrap().text();
    assert_eq!(other.pair_computer(&first, "b").await.unwrap_err().code, "computer_code_old");
    rig.lending.cancel_invite();
    assert_eq!(other.pair_computer(&second, "b").await.unwrap_err().code, "computer_code_old");
    let late = rig.lending.new_invite().unwrap().text();
    rig.lending.now.lock().unwrap().invite.as_mut().unwrap().1 = Instant::now();
    assert_eq!(other.pair_computer(&late, "b").await.unwrap_err().code, "computer_code_old");
    assert_eq!(rig.lending.status().phones.len(), 1);
}

#[tokio::test]
async fn pairing_again_replaces_the_old_pairing() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    rig.pair().await.unwrap();
    assert_eq!(rig.lending.status().phones.len(), 1);
}

#[tokio::test]
async fn the_phone_talks_only_to_the_computer_of_the_code() {
    let (rig, other) = (rig(Core::default()).await, self::rig(Core::default()).await);
    let (mut fake, real) = (rig.lending.new_invite().unwrap(), other.lending.new_invite().unwrap());
    // Another computer at the address: it has a certificate too, but not that one.
    fake.port = real.port;
    assert_eq!(rig.phone.pair_computer(&fake.text(), "a").await.unwrap_err().code, "computer_other");
    assert_eq!(rig.phone.computer_name(&fake.text()).await.unwrap_err().code, "computer_other");
    assert_eq!((rig.lending.status().phones.len(), other.lending.status().phones.len()), (0, 0));
}

#[tokio::test]
async fn a_removed_phone_is_cut_off_at_once() {
    let rig = rig(Core { hangs: true, ..says(&[chunk("هلا")]) }).await;
    rig.pair().await.unwrap();
    let phones = rig.lending.status().phones;
    let remove = async {
        until(|| rig.lending.status().phones[0].answering).await;
        until(|| !rig.asked("lend_stream").is_empty()).await;
        rig.lending.remove(&phones[0].id).unwrap();
    };
    let (result, ()) = tokio::join!(rig.answer(), remove);
    assert_eq!(result.unwrap_err().code, "computer_lost");
    until(|| rig.core.left.load(Ordering::SeqCst) == 1).await;
    assert_eq!(rig.answer().await.unwrap_err().code, "computer_refused");
}

#[tokio::test]
async fn turning_it_off_ends_everything_and_on_again_brings_the_phones_back() {
    let rig = rig(Core { hangs: true, ..says(&[chunk("هلا")]) }).await;
    rig.pair().await.unwrap();
    let off = async {
        until(|| !rig.asked("lend_stream").is_empty()).await;
        rig.lending.turn(false).await.unwrap();
    };
    let (result, ()) = tokio::join!(rig.answer(), off);
    assert_eq!(result.unwrap_err().code, "computer_lost");
    until(|| rig.core.left.load(Ordering::SeqCst) == 1).await;
    assert_eq!(rig.phone.computer_status(true).await.unwrap()["problem"]["code"], "computer_away");
    // As after a new start of the app: the same port, certificate and phones.
    rig.lending.turn(true).await.unwrap();
    assert_eq!(rig.phone.computer_status(true).await.unwrap()["problem"], Value::Null);
}

#[tokio::test]
async fn after_a_restart_of_the_app_the_phone_still_knows_the_computer() {
    let rig = rig(says(&[chunk("هلا"), "{\"done\":true}\n".into()])).await;
    rig.pair().await.unwrap();
    rig.lending.now.lock().unwrap().open = None; // The app closed. The choice stays on.
    sleep(Duration::from_millis(50)).await;
    let again = computer(&rig._dirs.0, rig.core.clone()).await;
    again.resume().await.unwrap();
    assert!(again.status().listening);
    let phone = new_phone(&rig._dirs.1);
    assert_eq!(phone.computer_status(true).await.unwrap()["problem"], Value::Null);
}

#[tokio::test]
async fn a_stop_on_the_phone_stops_the_computer() {
    let rig = rig(Core { hangs: true, ..says(&[chunk("نص الرد")]) }).await;
    rig.pair().await.unwrap();
    let (stop, stopped) = oneshot::channel();
    let press = async {
        until(|| !rig.asked("lend_stream").is_empty()).await;
        sleep(Duration::from_millis(200)).await;
        stop.send(()).unwrap();
    };
    let ((result, _, chat), ()) = tokio::join!(rig.ask(stopped), press);
    result.unwrap();
    until(|| rig.core.left.load(Ordering::SeqCst) == 1).await;
    until(|| !rig.lending.status().phones[0].answering).await;
    let kept = rig.phone.call("current_chat", json!({ "conversation_id": chat })).await.unwrap();
    assert_eq!(kept["conversation"]["messages"][1]["content"], "نص الرد");
}

#[tokio::test]
async fn forgetting_the_computer_tells_it_and_works_without_it() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    assert_eq!(rig.phone.forget_computer().await.unwrap()["computer"], Value::Null);
    assert!(rig.lending.status().phones.is_empty());
    assert_eq!(rig.phone.call("engine_status", json!({})).await.unwrap()["state"], "no_model");
    rig.pair().await.unwrap();
    rig.lending.turn(false).await.unwrap();
    assert_eq!(rig.phone.forget_computer().await.unwrap()["computer"], Value::Null);
}

#[tokio::test]
async fn the_reasons_of_the_computer_reach_the_phone_without_its_words() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    for (method, code, told) in [
        ("lend_status", "no_model", "computer_no_model"),
        ("lend_status", "cloud_model", "computer_cloud"),
        ("lend_stream", "model_failed", "computer_failed"),
        ("lend_stream", "core_down", "computer_failed"),
        ("lend_stream", "prompt_too_long", "computer_too_long"),
        ("lend_stream", "model_busy", "computer_busy"),
    ] {
        *rig.core.status.lock().unwrap() = Some((method, code.into()));
        let error = rig.answer().await.unwrap_err();
        assert_eq!(error.code, told);
        assert!(!error.message.contains("secret"));
    }
    *rig.core.status.lock().unwrap() = None;
    *rig.core.parts.lock().unwrap() = vec![chunk("هل"), "{\"error\":{\"code\":\"engine_stopped\",\"error\":\"C:\\\\secret\"}}\n".into()];
    assert_eq!(rig.answer().await.unwrap_err().code, "computer_failed");
}

/// Talks to the computer as a stranger could, past the phone's own code.
async fn stranger(rig: &Rig, lines: &str) -> String {
    use tokio_rustls::rustls::{ClientConfig, RootCertStore};
    let mut roots = RootCertStore::empty();
    let certificate = unhex(&rig.lending.now.lock().unwrap().kept.certificate).unwrap();
    roots.add(CertificateDer::from(certificate)).unwrap();
    let config = ClientConfig::builder_with_provider(crypto()).with_protocol_versions(&[&TLS13]).unwrap().with_root_certificates(roots).with_no_client_auth();
    let port = rig.lending.now.lock().unwrap().kept.port;
    let stream = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
    let mut stream = tokio_rustls::TlsConnector::from(Arc::new(config)).connect("darllm.home".try_into().unwrap(), stream).await.unwrap();
    let _ = stream.write_all(lines.as_bytes()).await;
    let mut said = Vec::new();
    let _ = timeout(Duration::from_secs(5), stream.read_to_end(&mut said)).await.expect("it did not hang up");
    String::from_utf8(said).unwrap()
}

#[tokio::test]
async fn a_stranger_gets_nothing() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    rig.core.asked.lock().unwrap().clear();
    let refused = |code: &str| json!({ "error": { "code": code } }).to_string() + "\n";
    for wish in ["look", "answer", "leave", "conversations"] {
        for key in [json!(null), json!(""), json!("0".repeat(64)), json!(["x"])] {
            assert_eq!(stranger(&rig, &format!("{}\n", json!({ "v": 1, "do": wish, "key": key }))).await, refused("computer_refused"));
        }
    }
    assert_eq!(stranger(&rig, "{\"v\":1,\"do\":\"pair\"}\n").await, refused("computer_code_old"));
    assert_eq!(stranger(&rig, "{\"v\":2,\"do\":\"look\"}\n").await, refused("computer_version"));
    assert_eq!(stranger(&rig, "GET / HTTP/1.1\r\n\r\n").await, refused("core_error"));
    assert_eq!(stranger(&rig, &"x".repeat(50_000)).await, refused("invalid_request"));
    assert!(rig.core.asked.lock().unwrap().is_empty());
    assert_eq!(rig.lending.status().phones.len(), 1);
}

#[tokio::test]
async fn a_paired_phone_cannot_ask_for_more() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    let phone: Value = serde_json::from_slice(&fs::read(rig._dirs.1.path().join("settings.json")).unwrap()).unwrap();
    let key = &phone["computer"]["key"];
    rig.core.asked.lock().unwrap().clear();
    let said = stranger(&rig, &format!("{}\n", json!({ "v": 1, "do": "conversations", "key": key }))).await;
    assert!(said.contains("invalid_request"));
    // What it adds to a question does not reach Core.
    let two = format!("{}\n{}\n", json!({ "v": 1, "do": "answer", "key": key }), json!({ "messages": [], "method": "conversations", "session_id": "x" }));
    stranger(&rig, &two).await;
    assert!(rig.asked("conversations").is_empty());
    assert_eq!(rig.asked("lend_stream"), [json!({ "messages": [], "sampling": null })]);
}

#[test]
fn a_name_cannot_turn_the_list_around() {
    assert_eq!(plain_name("  جوال\u{202E}\u{0007} طلال ", "Android"), "جوال طلال");
    assert_eq!(plain_name("\u{200B}", "Android"), "Android");
    assert_eq!(plain_name(&"س".repeat(500), "Android").chars().count(), 60);
}

/// tests/phones.test.tsx reads the same picture as the camera of a phone does, and must find the same text.
#[test]
fn the_picture_is_the_one_that_the_page_can_read() {
    let kept = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/pairing_code.json");
    let invite = Invite { addresses: vec![Ipv4Addr::new(192, 168, 100, 117), Ipv4Addr::new(10, 211, 155, 102)], port: 47815, print: "a1".repeat(32), code: "5e".repeat(16) };
    let made = json!({ "text": invite.text(), "picture": picture(&invite.text()).unwrap() });
    if std::env::var_os("DARLLM_WRITE_PICTURE").is_some() {
        fs::write(&kept, format!("{made}\n")).unwrap();
    }
    assert_eq!(serde_json::from_slice::<Value>(&fs::read(kept).unwrap()).unwrap(), made);
    assert_eq!(Invite::read(&invite.text()).unwrap(), invite);
}

#[tokio::test]
async fn there_is_no_code_without_a_network_or_with_too_many_phones() {
    let mut rig = rig(Core::default()).await;
    let code = |rig: &Rig| rig.lending.invite().map(|_| ()).map_err(|e| e.code);
    assert_eq!(code(&rig), Ok(()));
    let phones: Vec<Value> = (0..MOST_PHONES).map(|n| json!({ "id": format!("p{n}"), "name": "x", "print": "", "paired": 0, "seen": 0 })).collect();
    rig.lending.now.lock().unwrap().kept.phones = serde_json::from_value(json!(phones)).unwrap();
    assert_eq!(code(&rig), Err("phones_many".into()));
    rig.lending.remove("p0").unwrap();
    assert_eq!(code(&rig), Ok(()));
    for (home, reason) in [
        ((|| Home { addresses: vec![], public: false }) as fn() -> Home, "phones_no_network"),
        (|| Home { addresses: vec![], public: true }, "phones_public"),
    ] {
        let mut other = computer(&rig._dirs.0, rig.core.clone()).await;
        Arc::get_mut(&mut other).unwrap().home = home;
        rig.lending.turn(false).await.unwrap();
        sleep(Duration::from_millis(50)).await;
        other.turn(true).await.unwrap();
        rig.lending = other;
        assert_eq!(code(&rig), Err(reason.into()));
    }
}

#[tokio::test]
async fn the_picture_holds_the_code() {
    let mut rig = rig(Core::default()).await;
    // One more than the code has room for.
    let five = || Home {
        addresses: [(192, 168, 100, 117), (172, 28, 240, 101), (192, 168, 156, 101), (10, 211, 155, 102), (10, 211, 155, 103)].map(|(a, b, c, d)| Ipv4Addr::new(a, b, c, d)).to_vec(),
        public: true,
    };
    rig.lending = {
        let mut other = computer(&rig._dirs.0, rig.core.clone()).await;
        Arc::get_mut(&mut other).unwrap().home = five;
        rig.lending.turn(false).await.unwrap();
        sleep(Duration::from_millis(50)).await;
        other.turn(true).await.unwrap();
        other
    };
    let picture = rig.lending.invite().unwrap();
    assert_eq!(picture.squares.len(), picture.size * picture.size);
    assert!(picture.size <= 45, "{} is hard to photograph", picture.size);
}

#[tokio::test]
async fn the_name_is_asked_before_pairing_and_the_code_stays_good() {
    let rig = rig(Core::default()).await;
    let code = rig.lending.new_invite().unwrap().text();
    assert_eq!(rig.phone.computer_name(&code).await.unwrap(), super::computer());
    assert!(rig.lending.status().phones.is_empty() && rig.lending.status().inviting);
    assert_eq!(rig.phone.computer_status(false).await.unwrap()["computer"], Value::Null);
    rig.phone.pair_computer(&code, "a").await.unwrap();
    assert_eq!(rig.phone.computer_name(&code).await.unwrap_err().code, "computer_code_old");
}

#[tokio::test]
async fn the_user_of_the_computer_can_take_the_model_back() {
    let rig = rig(Core { hangs: true, ..says(&[chunk("هلا")]) }).await;
    rig.pair().await.unwrap();
    rig.lending.check_idle().unwrap();
    let stop = async {
        until(|| !rig.asked("lend_stream").is_empty()).await;
        assert_eq!(rig.lending.check_idle().unwrap_err().code, "phones_answering");
        sleep(Duration::from_millis(100)).await;
        rig.lending.stop_answers();
    };
    let (result, ()) = tokio::join!(rig.answer(), stop);
    assert_eq!(result.unwrap_err().code, "computer_busy");
    until(|| rig.core.left.load(Ordering::SeqCst) == 1).await;
    rig.lending.check_idle().unwrap();
    assert_eq!(rig.lending.status().phones.len(), 1); // It is still paired.
}

async fn port_of(rig: &Rig) -> u16 {
    rig.lending.now.lock().unwrap().kept.port
}

#[tokio::test]
async fn one_silent_device_does_not_keep_the_others_out() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    let port = port_of(&rig).await;
    let from = |last: u8| {
        let socket = tokio::net::TcpSocket::new_v4().unwrap();
        socket.bind((Ipv4Addr::new(127, 0, 0, last), 0).into()).unwrap();
        socket.connect((Ipv4Addr::LOCALHOST, port).into())
    };
    let mut silent = Vec::new();
    for _ in 0..50 {
        silent.push(from(9).await.unwrap());
    }
    until(|| rig.lending.now.lock().unwrap().strangers.get(&IpAddr::from([127, 0, 0, 9])) == Some(&MOST_FROM_ONE)).await;
    assert_eq!(rig.phone.computer_status(true).await.unwrap()["problem"], Value::Null);
    // They are hung up on, and then not counted any more.
    timeout(HELLO + Duration::from_secs(3), async {
        while !rig.lending.now.lock().unwrap().strangers.is_empty() {
            sleep(Duration::from_millis(50)).await;
        }
    }).await.unwrap();
}

#[tokio::test]
async fn it_answers_only_at_home() {
    // As the app itself is, which does not know this machine as a home.
    let rig = rig(Core::default()).await;
    let port = port_of(&rig).await;
    rig.lending.turn(false).await.unwrap();
    sleep(Duration::from_millis(50)).await;
    let silent = |port| async move {
        let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).await.unwrap();
        let _ = stream.write_all(b"\x16\x03\x01\x00\x05hello").await;
        let mut said = Vec::new();
        let _ = timeout(Duration::from_secs(2), stream.read_to_end(&mut said)).await.expect("it did not hang up");
        said
    };
    let mut lending = Lending::new(Some(rig._dirs.0.path().into()), start_core(rig.core.clone()).await);
    lending.turn(true).await.unwrap();
    assert!(silent(port).await.is_empty(), "an address outside the home was answered");
    lending.turn(false).await.unwrap();
    sleep(Duration::from_millis(50)).await;
    // The phone's address is fine here, but it comes through a network that is no home, as in a café.
    lending = Lending::new(Some(rig._dirs.0.path().into()), start_core(rig.core.clone()).await);
    let changed = Arc::get_mut(&mut lending).unwrap();
    changed.welcomes = crate::link::may_call;
    changed.home = || Home { addresses: Vec::new(), public: true };
    lending.turn(true).await.unwrap();
    assert!(silent(port).await.is_empty(), "a public network was answered");
    assert_eq!(lending.new_invite().unwrap_err().code, "phones_public");
}

#[tokio::test]
async fn a_damaged_certificate_is_made_anew_and_the_phone_is_told() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    rig.lending.turn(false).await.unwrap();
    sleep(Duration::from_millis(50)).await;
    let file = rig._dirs.0.path().join("lending.json");
    let whole: Value = serde_json::from_slice(&fs::read(&file).unwrap()).unwrap();
    for (name, broken) in [("certificate", json!("zz")), ("key", json!("00ff"))] {
        let mut damaged = whole.clone();
        damaged[name] = broken;
        damaged["on"] = json!(true);
        fs::write(&file, damaged.to_string()).unwrap();
        let again = computer(&rig._dirs.0, rig.core.clone()).await;
        again.resume().await.unwrap();
        assert!(again.status().listening && again.status().phones.is_empty());
        assert_eq!(rig.phone.computer_status(true).await.unwrap()["problem"]["code"], "computer_other");
        again.turn(false).await.unwrap();
        sleep(Duration::from_millis(50)).await;
    }
}

#[tokio::test]
async fn a_phone_can_be_removed_while_it_is_off() {
    let rig = rig(Core::default()).await;
    rig.pair().await.unwrap();
    rig.lending.turn(false).await.unwrap();
    let id = rig.lending.status().phones[0].id.clone();
    rig.lending.remove(&id).unwrap();
    assert!(rig.lending.status().phones.is_empty());
}

#[tokio::test]
async fn off_is_off_also_when_it_cannot_be_saved() {
    let rig = rig(Core::default()).await;
    fs::create_dir(rig._dirs.0.path().join("lending.tmp")).unwrap();
    assert!(rig.lending.turn(false).await.is_err());
    assert!(!rig.lending.status().on && !rig.lending.status().listening);
}

#[tokio::test(start_paused = true)]
async fn the_phone_hears_from_a_computer_that_works_for_long() {
    let mut said = Vec::new();
    assert_eq!(patiently(&mut said, async { sleep(BEAT * 3 + Duration::from_secs(1)).await; 7 }).await.unwrap(), 7);
    assert_eq!(String::from_utf8(said).unwrap(), "{\"wait\":true}\n".repeat(3));
}

/// With the real Core, engine and model. By hand: set DARLLM_CORE_ROOT, DARLLM_PYTHON, DARLLM_DATA_DIR
/// (an empty folder), DARLLM_ENGINES_DIR and DARLLM_MODELS_DIR, then
/// `cargo test --lib lending -- --ignored --nocapture`.
#[tokio::test(flavor = "multi_thread")]
#[ignore = "needs Core and a model"]
async fn the_real_core_answers_the_phone() {
    let core = Arc::new(crate::core_process::CoreProcess::new(crate::profile::Profile::locate()));
    core.ensure_running().await.unwrap();
    let asked = core.clone();
    let ask: AskCore = Arc::new(move |method, params| {
        let core = asked.clone();
        Box::pin(async move { core.request(method, params).await })
    });
    let dirs = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    let mut lending = Lending::new(Some(dirs.0.path().into()), ask);
    at_this_machine(&mut lending);
    lending.turn(true).await.unwrap();
    let rig = Rig { core: Arc::default(), lending, phone: Arc::new(new_phone(&dirs.1)), _dirs: dirs };
    println!("{}", rig.pair().await.unwrap());
    let started = Instant::now();
    let (_stop, stopped) = oneshot::channel();
    let (result, lines, _) = rig.ask(stopped).await;
    result.unwrap();
    println!("{:?}: {}", started.elapsed(), lines.iter().filter_map(|line| line["chunk"].as_str()).collect::<String>());
    assert_eq!(lines[0]["progress"]["stage"], "load");
    assert!(lines.len() > 3 && lines.last().unwrap()["done"] == true);
    // Nothing of it is in the conversations of the computer.
    let kept: Value = core.request("conversations", json!({})).await.unwrap().json().await.unwrap();
    assert!(kept["conversations"].as_array().unwrap().iter().all(|one| one["message_count"] == 0), "{kept}");
    // A stop reaches the engine, so the next question does not wait for the answer before it.
    let (stop, stopped) = oneshot::channel();
    let press = async {
        sleep(Duration::from_secs(1)).await;
        stop.send(()).unwrap();
    };
    let ((result, ..), ()) = tokio::join!(rig.ask(stopped), press);
    result.unwrap();
    until(|| !rig.lending.status().phones[0].answering).await;
    let started = Instant::now();
    rig.phone.computer_status(true).await.unwrap();
    println!("a look takes {:?}", started.elapsed());
    tokio::task::spawn_blocking(move || core.shutdown()).await.unwrap();
}
