//! Against a small page made here, signed with a key made here.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Cursor};
use std::net::TcpListener;
use std::sync::Arc;

use minisign::KeyPair;
use serde_json::{json, Value};

use super::*;

const SETUP: &[u8] = b"the new program, long enough to be cut in the middle";

fn keys() -> KeyPair {
    KeyPair::generate_unencrypted_keypair().unwrap()
}

fn sign(keys: &KeyPair, release: &Value) -> Vec<u8> {
    let release = release.to_string();
    let signature = minisign::sign(None, &keys.sk, Cursor::new(&release), None, None).unwrap();
    json!({ "release": release, "signature": signature.to_string() }).to_string().into_bytes()
}

fn release(version: &str, file: &[u8]) -> Value {
    let package = json!({ "size": file.len(), "sha256": hex(Sha256::digest(file)) });
    json!({ "version": version, "notes": "وش الجديد", "windows": package, "android": package })
}

/// What is published, and what was asked for. `cuts` answers break off in the middle.
#[derive(Default)]
struct Page {
    files: Mutex<HashMap<String, Vec<u8>>>,
    cuts: Mutex<usize>,
    asked: Mutex<Vec<String>>,
}

impl Page {
    fn open() -> (Arc<Self>, String) {
        let page = Arc::new(Self::default());
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = format!("http://{}/DarLLM", listener.local_addr().unwrap());
        let served = page.clone();
        std::thread::spawn(move || {
            for stream in listener.incoming().flatten() {
                served.answer(stream);
            }
        });
        (page, address)
    }

    fn publish(&self, name: &str, content: &[u8]) {
        self.files.lock().unwrap().insert(format!("/DarLLM/releases/{name}"), content.into());
    }

    fn answer(&self, mut stream: std::net::TcpStream) {
        let lines: Vec<String> = BufReader::new(&stream).lines().map_while(Result::ok).take_while(|line| !line.is_empty()).collect();
        let Some(path) = lines.first().and_then(|line| line.split(' ').nth(1)) else { return };
        let start: usize = lines
            .iter()
            .find_map(|line| line.to_lowercase().strip_prefix("range: bytes=")?.trim_end_matches('-').parse().ok())
            .unwrap_or(0);
        self.asked.lock().unwrap().push(format!("{path} {start}"));
        let Some(content) = self.files.lock().unwrap().get(path).cloned() else {
            let _ = write!(stream, "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        };
        let rest = &content[start.min(content.len())..];
        let status = if start > 0 { "206 Partial Content" } else { "200 OK" };
        let range = if start > 0 { format!("Content-Range: bytes {start}-{}/{}\r\n", content.len() - 1, content.len()) } else { String::new() };
        let _ = write!(stream, "HTTP/1.1 {status}\r\n{range}Content-Length: {}\r\nConnection: close\r\n\r\n", rest.len());
        let mut cuts = self.cuts.lock().unwrap();
        let cut = *cuts > 0 && path.contains("/download/v");
        if cut {
            *cuts -= 1;
        }
        let _ = stream.write_all(if cut { &rest[..rest.len() / 2] } else { rest });
    }
}

const LATEST: &str = "latest/download/update.json";
const FILE: &str = "download/v0.4.0/DarLLM-Setup-0.4.0.exe";

fn updates(folder: &Path, page: String, keys: &KeyPair) -> Updates {
    let source = Source { page, key: keys.pk.to_base64() };
    Updates::with(Some(folder.into()), "0.3.0", Device::Windows, source, &[0, 0, 0])
}

fn state(updates: &Updates) -> Value {
    serde_json::to_value(updates.status()).unwrap()["offer"].take()
}

#[test]
fn only_a_newer_version_with_our_signature_is_offered() {
    let (ours, other) = (keys(), keys());
    let key = ours.pk.to_base64();
    let read = |answer: &[u8], device| read(answer, &key, device, [0, 3, 0]);
    let offered = |release: &Value| read(&sign(&ours, release), Device::Windows).unwrap().map(|offer| text(offer.version));

    assert_eq!(offered(&release("0.4.0", SETUP)).as_deref(), Some("0.4.0"));
    assert_eq!(offered(&release("0.10.0", SETUP)).as_deref(), Some("0.10.0"));
    // The same one or an older one, although we did sign it once.
    for version in ["0.3.0", "0.2.10", "0.0.9"] {
        assert_eq!(offered(&release(version, SETUP)), None);
    }

    let code = |answer: &[u8]| read(answer, Device::Windows).err().unwrap().code;
    assert_eq!(code(&sign(&other, &release("0.4.0", SETUP))), "update_refused");
    // One letter of the signed text is different.
    let changed = String::from_utf8(sign(&ours, &release("0.4.0", SETUP))).unwrap().replace("0.4.0", "0.5.0");
    assert_eq!(code(changed.as_bytes()), "update_refused");
    let mut unsigned: Value = serde_json::from_slice(&sign(&ours, &release("0.4.0", SETUP))).unwrap();
    unsigned["signature"] = json!("");
    for answer in [unsigned.to_string().as_bytes(), b"{}", b"<html>", b""] {
        assert_eq!(code(answer), "update_refused");
    }
    // Signed, but it could lead to another file.
    for version in ["0.4", "0.4.0.1", "0.4.0/../x", "+0.4.0", "0.04.0", "0.4.0-beta", ""] {
        assert_eq!(code(&sign(&ours, &release(version, SETUP))), "update_refused", "{version}");
    }

    let mut only_android = release("0.4.0", SETUP);
    only_android["windows"].take();
    assert!(read(&sign(&ours, &only_android), Device::Windows).unwrap().is_none());
    assert!(read(&sign(&ours, &only_android), Device::Android).unwrap().is_some());
}

#[test]
fn the_built_in_source_can_be_used() {
    let source = Source::built_in();
    assert!(source.page.starts_with("https://github.com/") && !source.page.ends_with('/'));
    PublicKey::from_base64(&source.key).unwrap();
    assert_ne!(Device::Windows.file_name([1, 2, 3]), Device::Android.file_name([1, 2, 3]));
}

#[test]
fn only_github_is_followed() {
    let ok = |url: &str| is_github(&url.parse().unwrap());
    assert!(ok("https://github.com/a/b") && ok("https://release-assets.githubusercontent.com/x?y=z"));
    for other in [
        "http://github.com/a",
        "https://github.com.example.com/a",
        "https://mygithubusercontent.com/a",
        "https://github.com@example.com/a",
        "https://github.com:8443/a",
        "https://example.com/github.com",
    ] {
        assert!(!ok(other), "{other}");
    }
}

#[tokio::test]
async fn no_page_and_no_internet_are_quiet_or_explained() {
    let dir = tempfile::tempdir().unwrap();
    let keys = keys();
    let (_page, address) = Page::open();
    let nothing_published = updates(dir.path(), address, &keys);
    nothing_published.check().await.unwrap();
    assert!(state(&nothing_published).is_null());
    assert_eq!(nothing_published.download().await.unwrap_err().code, "not_found");

    let closed = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap();
    let no_internet = updates(dir.path(), format!("http://{closed}/DarLLM"), &keys);
    assert_eq!(no_internet.check().await.unwrap_err().code, "update_offline");
}

#[tokio::test]
async fn a_cut_download_goes_on_and_is_checked() {
    let dir = tempfile::tempdir().unwrap();
    let keys = keys();
    let (page, address) = Page::open();
    page.publish(LATEST, &sign(&keys, &release("0.4.0", SETUP)));
    page.publish(FILE, SETUP);
    *page.cuts.lock().unwrap() = 2;
    let updates = updates(dir.path(), address, &keys);
    updates.check().await.unwrap();
    let offer = state(&updates);
    assert_eq!((&offer["version"], &offer["notes"], &offer["state"]), (&json!("0.4.0"), &json!("وش الجديد"), &json!("waiting")));
    assert!(updates.ready().is_err());
    updates.download().await.unwrap();
    assert_eq!(state(&updates)["state"], "ready");
    let (mut file, path) = updates.ready().unwrap();
    let mut content = Vec::new();
    std::io::Seek::rewind(&mut file).unwrap();
    file.read_to_end(&mut content).unwrap();
    assert_eq!((content.as_slice(), path.file_name().unwrap().to_str()), (SETUP, Some("DarLLM-Setup-0.4.0.exe")));
    drop(file);
    // The second and third time only the rest was asked for.
    let asked = page.asked.lock().unwrap().clone();
    assert_eq!(asked[1..], [0, 26, 39].map(|from| format!("/DarLLM/releases/{FILE} {from}")));

    // Changed after it was checked: it is not installed, and it goes.
    fs::write(&path, [SETUP, b"!"].concat()).unwrap();
    assert_eq!(updates.ready().unwrap_err().code, "update_damaged");
    assert!(!path.exists());
    assert_eq!(state(&updates)["state"], "waiting");
}

#[tokio::test]
async fn another_file_in_the_place_of_the_signed_one_is_deleted() {
    let dir = tempfile::tempdir().unwrap();
    let keys = keys();
    let (page, address) = Page::open();
    page.publish(LATEST, &sign(&keys, &release("0.4.0", SETUP)));
    let updates = updates(dir.path(), address, &keys);
    updates.check().await.unwrap();
    assert_eq!(updates.download().await.unwrap_err().code, "update_gone");
    // As long as the real one, and longer: more than what was signed is never written.
    for size in [SETUP.len(), SETUP.len() * 3] {
        page.publish(FILE, &vec![b'x'; size]);
        assert_eq!(updates.download().await.unwrap_err().code, "update_damaged");
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
    }
    // Shorter: it never gets complete.
    page.publish(FILE, b"x");
    assert_eq!(updates.download().await.unwrap_err().code, "update_offline");
    assert_eq!(state(&updates)["state"], "waiting");
}

#[tokio::test]
async fn an_update_that_waits_survives_a_restart_and_an_old_one_is_deleted() {
    let dir = tempfile::tempdir().unwrap();
    let keys = keys();
    let (page, address) = Page::open();
    page.publish(LATEST, &sign(&keys, &release("0.4.0", SETUP)));
    fs::write(dir.path().join("DarLLM-Setup-0.4.0.exe"), SETUP).unwrap();
    for old in ["DarLLM-Setup-0.3.0.exe", "DarLLM-Setup-0.2.0.exe.part", "something.exe"] {
        fs::write(dir.path().join(old), "x").unwrap();
    }
    let updates = updates(dir.path(), address, &keys);
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 1);
    updates.check().await.unwrap();
    assert_eq!(state(&updates)["state"], "ready");
    updates.ready().unwrap();

    // A newer one takes its place.
    page.publish(LATEST, &sign(&keys, &release("0.5.0", SETUP)));
    updates.check().await.unwrap();
    assert_eq!(state(&updates)["state"], "waiting");
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
}

#[tokio::test]
async fn a_copy_without_a_setup_is_told_but_cannot_download() {
    let keys = keys();
    let (page, address) = Page::open();
    page.publish(LATEST, &sign(&keys, &release("0.4.0", SETUP)));
    let updates = Updates::with(None, "0.3.0", Device::Windows, Source { page: address, key: keys.pk.to_base64() }, &[]);
    updates.check().await.unwrap();
    assert!(!updates.status().installs);
    assert_eq!(state(&updates)["version"], "0.4.0");
    assert_eq!(updates.download().await.unwrap_err().code, "forbidden");
}

#[tokio::test]
async fn an_old_system_is_told_and_downloads_nothing() {
    let dir = tempfile::tempdir().unwrap();
    let keys = keys();
    let (page, address) = Page::open();
    let mut newer = release("0.4.0", SETUP);
    newer["windows"]["min_os"] = json!(22000);
    page.publish(LATEST, &sign(&keys, &newer));
    page.publish(FILE, SETUP);
    let mut updates = updates(dir.path(), address, &keys);
    updates.system = Some(19045);
    updates.check().await.unwrap();
    assert_eq!(state(&updates)["runs"], false);
    assert_eq!(updates.download().await.unwrap_err().code, "update_too_new");
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
    for system in [Some(22000), None] {
        updates.system = system;
        assert_eq!(state(&updates)["runs"], true);
    }
    updates.download().await.unwrap();
    updates.ready().unwrap();
}

/// Run by hand: `cargo test github_itself -- --ignored`. It shows that the TLS of this system and
/// the way that GitHub redirects fit the rules above.
#[tokio::test]
#[ignore = "needs the internet"]
async fn github_itself_can_be_reached() {
    let builder = reqwest::Client::builder().redirect(github_only());
    let web = crate::phone::trust_test_proxy(builder).https_only(true).build().unwrap();
    let file = "https://github.com/ggml-org/llama.cpp/releases/download/b13368/llama-b13368-bin-win-cpu-x64.zip";
    let reply = web.get(file).header("Range", "bytes=0-1").send().await.unwrap();
    assert_eq!(reply.status(), StatusCode::PARTIAL_CONTENT);
    assert!(reply.url().host_str().unwrap().ends_with(".githubusercontent.com"));
    assert_eq!(reply.bytes().await.unwrap().as_ref(), b"PK");
}

/// Run by hand before a release is published, with the folder that installer/release.py made:
/// `DARLLM_RELEASE=<folder> cargo test a_release_is_accepted -- --ignored`.
#[test]
#[ignore = "needs the files of a release"]
fn a_release_is_accepted_by_the_app() {
    let folder = PathBuf::from(std::env::var("DARLLM_RELEASE").unwrap());
    let answer = fs::read(folder.join("update.json")).unwrap();
    for device in [Device::Windows, Device::Android] {
        let offer = read(&answer, &Source::built_in().key, device, [0, 0, 0]).unwrap().unwrap();
        let mut file = File::open(folder.join(device.file_name(offer.version))).unwrap();
        assert!(is_signed_file(&mut file, &offer.package).unwrap());
        assert!(offer.version > parse("0.2.10").unwrap() && !offer.notes.is_empty());
    }
}
