//! Lets the user's phone use this computer's model over the home network. See link.rs.
//!
//! Off until the user turns it on. A phone that was not paired before this screen gets nothing. One
//! that was can ask which model there is, and get answers from it: Core's lend_status and
//! lend_stream, and no other method. It cannot see conversations, files, memory or settings.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::future::Future;
use std::net::{IpAddr, Ipv4Addr, UdpSocket};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use futures_util::future::BoxFuture;
use futures_util::StreamExt;
use qrcode::{Color, EcLevel, QrCode};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::io::{split, AsyncRead, AsyncWrite, WriteHalf};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::{watch, OwnedSemaphorePermit, Semaphore};
use tokio::time::{sleep, timeout, timeout_at};
use tokio_rustls::rustls::pki_types::{CertificateDer, PrivatePkcs8KeyDer};
use tokio_rustls::rustls::{version::TLS13, ServerConfig};
use tokio_rustls::TlsAcceptor;

use crate::error::{ApiError, ApiResult};
use crate::link::{at_home, crypto, fingerprint, plain_name, write_line, Invite, Lines, BEAT, MOST_ADDRESSES, VERSION};
use crate::profile::random_hex;
use crate::take_lines;

/// Not used by a known program. The next ones are tried when it is taken.
const PORT: u16 = 47815;
const INVITE_LASTS: Duration = Duration::from_secs(300);
const MOST_PHONES: usize = 10;
/// Connections that have not said yet who they are: from everywhere, and from one address. Without
/// the second one, a single device in the home could keep every phone out.
const MOST_STRANGERS: usize = 32;
const MOST_FROM_ONE: usize = 4;
/// So long a stranger may take for all of it: the encryption, and to say who it is.
const HELLO: Duration = Duration::from_secs(5);
const PATIENCE: Duration = Duration::from_secs(10);
/// Who the phone is and what it wants.
const SMALL: usize = 2_000;
/// A conversation. Core takes 2 MB with what is around it.
const LARGE: usize = 1_900_000;

/// Asks Core, which must be `lend_status` or `lend_stream`.
pub type AskCore = Arc<dyn Fn(&'static str, Value) -> BoxFuture<'static, ApiResult<reqwest::Response>> + Send + Sync>;

#[derive(Clone, Serialize, Deserialize)]
struct Paired {
    id: String,
    name: String,
    /// Of its key, which only the phone has.
    print: String,
    /// Seconds since 1970.
    paired: u64,
    seen: u64,
}

/// In lending.json, in the user's data.
#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct Kept {
    on: bool,
    port: u16,
    certificate: String,
    /// Of the certificate. On Windows only this user can open it.
    key: String,
    phones: Vec<Paired>,
}

#[derive(Default)]
struct Now {
    kept: Kept,
    invite: Option<(String, Instant)>,
    /// Ends the listener when it is dropped.
    open: Option<watch::Sender<()>>,
    answering: HashSet<String>,
    /// How many connections of an address have not said yet who they are.
    strangers: HashMap<IpAddr, usize>,
}

/// Where this computer is reached at home.
#[derive(Clone, Default)]
struct Home {
    addresses: Vec<Ipv4Addr>,
    /// There is a network, but Windows marks it as public.
    public: bool,
}

/// What the page shows; see `PhonesStatus` in src/core/client.ts.
#[derive(Serialize)]
pub struct Status {
    on: bool,
    /// False when it should be on but could not listen.
    listening: bool,
    computer: String,
    /// Whether a code is waiting for a phone.
    inviting: bool,
    phones: Vec<Shown>,
}

#[derive(Serialize)]
struct Shown {
    id: String,
    name: String,
    paired: u64,
    seen: u64,
    answering: bool,
}

/// The code as a picture: one letter for each square, "1" for a dark one, line by line.
#[derive(Serialize)]
pub struct Picture {
    size: usize,
    squares: String,
    seconds: u64,
}

pub struct Lending {
    file: Option<PathBuf>,
    now: Mutex<Now>,
    /// Told whenever a phone may have lost its right.
    changed: watch::Sender<()>,
    /// Told when the user of this computer wants the model for themselves.
    stopped: watch::Sender<()>,
    ask: AskCore,
    home: fn() -> Home,
    /// Whether an address may ask at all. Tests let this machine play the phone.
    welcomes: fn(IpAddr) -> bool,
}

fn seconds() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs())
}

fn unhex(text: &str) -> Option<Vec<u8>> {
    (0..text.len()).step_by(2).map(|at| u8::from_str_radix(text.get(at..at + 2)?, 16).ok()).collect()
}

fn computer() -> String {
    ["COMPUTERNAME", "HOSTNAME"].iter().find_map(|name| std::env::var(name).ok()).filter(|name| !name.is_empty()).unwrap_or_else(|| "PC".into())
}

#[cfg(windows)]
fn sealed(data: &[u8], seal: bool) -> Option<Vec<u8>> {
    crate::windows_home::sealed(data, seal).ok()
}

/// DarLLM for the computer is for Windows. Elsewhere it is only developed.
#[cfg(not(windows))]
fn sealed(data: &[u8], _: bool) -> Option<Vec<u8>> {
    Some(data.to_vec())
}

#[cfg(windows)]
fn is_public(card: &if_addrs::Interface, public: &[String]) -> bool {
    public.iter().any(|name| name.eq_ignore_ascii_case(&card.adapter_name))
}

#[cfg(not(windows))]
fn is_public(_: &if_addrs::Interface, _: &[String]) -> bool {
    false
}

/// Where this computer is in the home, the address that reaches the internet first. A network that the
/// user marked as public, as in a café, is no home. Its addresses look the same, so Windows is asked.
fn home() -> Home {
    #[cfg(windows)]
    let public = crate::windows_home::public_cards().unwrap_or_default();
    #[cfg(not(windows))]
    let public = Vec::new();
    let cards = if_addrs::get_if_addrs().unwrap_or_default();
    let of_a_home = |card: &&if_addrs::Interface| matches!(card.ip(), IpAddr::V4(v4) if v4.is_private());
    let (strange, mine): (Vec<_>, Vec<_>) = cards.iter().filter(of_a_home).partition(|card| is_public(card, &public));
    let mut all: Vec<Ipv4Addr> = mine
        .into_iter()
        .filter_map(|card| match card.ip() {
            IpAddr::V4(v4) => Some(v4),
            IpAddr::V6(_) => None,
        })
        .collect();
    // Nothing is sent: it only asks which card would be used.
    let main = UdpSocket::bind("0.0.0.0:0").and_then(|s| s.connect("192.0.2.1:9").and_then(|()| s.local_addr()));
    all.sort_by_key(|one| main.as_ref().map_or(true, |main| main.ip() != *one));
    Home { addresses: all, public: !strange.is_empty() }
}

fn picture(text: &str) -> ApiResult<Picture> {
    let failed = |e: qrcode::types::QrError| ApiError::new("phones_failed", e.to_string());
    let picture = QrCode::with_error_correction_level(text, EcLevel::L).map_err(failed)?;
    let squares = picture.to_colors().iter().map(|one| if *one == Color::Dark { '1' } else { '0' }).collect();
    Ok(Picture { size: picture.width(), squares, seconds: INVITE_LASTS.as_secs() })
}

impl Lending {
    pub fn new(data: Option<PathBuf>, ask: AskCore) -> Arc<Self> {
        let file = data.map(|data| data.join("lending.json"));
        // A damaged file only means that the phones must be paired again.
        let kept = file.as_ref().and_then(|file| fs::read(file).ok()).and_then(|raw| serde_json::from_slice(&raw).ok()).unwrap_or_default();
        Arc::new(Self {
            file,
            now: Mutex::new(Now { kept, ..Now::default() }),
            changed: watch::channel(()).0,
            stopped: watch::channel(()).0,
            ask,
            home,
            welcomes: at_home,
        })
    }

    /// Changes what is kept, or nothing when it cannot be saved.
    fn keep(&self, now: &mut Now, change: impl FnOnce(&mut Kept)) -> ApiResult<()> {
        let file = self.file.as_ref().ok_or_else(|| ApiError::new("file_failed", "The data folder was not found."))?;
        let mut next = now.kept.clone();
        change(&mut next);
        let fresh = file.with_extension("tmp");
        fs::write(&fresh, serde_json::to_vec_pretty(&next)?)?;
        fs::rename(&fresh, file)?;
        now.kept = next;
        Ok(())
    }

    pub fn status(&self) -> Status {
        let now = self.now.lock().unwrap();
        Status {
            on: now.kept.on,
            listening: now.open.is_some(),
            computer: computer(),
            inviting: now.invite.as_ref().is_some_and(|(_, until)| *until > Instant::now()),
            phones: now.kept.phones.iter().map(|phone| Shown {
                id: phone.id.clone(),
                name: phone.name.clone(),
                paired: phone.paired,
                seen: phone.seen,
                answering: now.answering.contains(&phone.id),
            }).collect(),
        }
    }

    /// Listens again after a start of the app, if the user left it on.
    pub async fn resume(self: &Arc<Self>) -> ApiResult<()> {
        if self.now.lock().unwrap().kept.on { self.listen().await } else { Ok(()) }
    }

    pub async fn turn(self: &Arc<Self>, on: bool) -> ApiResult<()> {
        if on {
            self.listen().await?;
        }
        let mut now = self.now.lock().unwrap();
        let saved = self.keep(&mut now, |kept| kept.on = on);
        if !on || saved.is_err() {
            // Off is off, also when that could not be saved. The user is told that it was not.
            now.kept.on = false;
            now.open = None;
            now.invite = None;
            self.changed.send_replace(());
        }
        saved
    }

    async fn listen(self: &Arc<Self>) -> ApiResult<()> {
        let (known, free) = {
            let now = self.now.lock().unwrap();
            if now.open.is_some() {
                return Ok(());
            }
            // The phones know the port, so it moves only while there are none.
            (now.kept.port, now.kept.phones.is_empty())
        };
        let tls = self.identity()?;
        let mut ports = if known > 0 { vec![known] } else { Vec::new() };
        if known == 0 || free {
            ports.extend(PORT..PORT + 10);
        }
        let mut listener = Err(ApiError::new("phones_port", "No port was tried."));
        for port in ports {
            listener = TcpListener::bind((Ipv4Addr::UNSPECIFIED, port)).await.map_err(|e| ApiError::new("phones_port", e.to_string()));
            if listener.is_ok() {
                break;
            }
        }
        let listener = listener?;
        let port = listener.local_addr()?.port();
        let mut now = self.now.lock().unwrap();
        if now.open.is_some() {
            return Ok(());
        }
        self.keep(&mut now, |kept| kept.port = port)?;
        let (open, closed) = watch::channel(());
        now.open = Some(open);
        tokio::spawn(self.clone().welcome(listener, tls, closed));
        Ok(())
    }

    /// The certificate of this computer, made the first time.
    fn identity(&self) -> ApiResult<TlsAcceptor> {
        let failed = |e: String| ApiError::new("phones_failed", e);
        let mut now = self.now.lock().unwrap();
        if let Some(tls) = acceptor(&now.kept) {
            return Ok(tls);
        }
        let made = rcgen::generate_simple_self_signed(vec!["darllm.home".to_owned()]).map_err(|e| failed(e.to_string()))?;
        let hex = |bytes: &[u8]| bytes.iter().map(|b| format!("{b:02x}")).collect::<String>();
        let key = sealed(&made.signing_key.serialize_der(), true).ok_or_else(|| failed("The key could not be encrypted.".into()))?;
        let (certificate, key) = (hex(made.cert.der()), hex(&key));
        self.keep(&mut now, |kept| {
            (kept.certificate, kept.key) = (certificate, key);
            // They know this computer by the certificate that is gone or damaged, so they must be paired again.
            kept.phones.clear();
        })?;
        acceptor(&now.kept).ok_or_else(|| failed("The new certificate does not work.".into()))
    }

    /// A new code. The one before it stops working.
    pub fn invite(&self) -> ApiResult<Picture> {
        picture(&self.new_invite()?.text())
    }

    fn new_invite(&self) -> ApiResult<Invite> {
        let mut now = self.now.lock().unwrap();
        if now.open.is_none() {
            return Err(ApiError::new("phones_off", "It is off."));
        }
        if now.kept.phones.len() >= MOST_PHONES {
            return Err(ApiError::new("phones_many", "There are too many phones."));
        }
        let Home { mut addresses, public } = (self.home)();
        if addresses.is_empty() {
            let code = if public { "phones_public" } else { "phones_no_network" };
            return Err(ApiError::new(code, "This computer is in no home network."));
        }
        addresses.truncate(MOST_ADDRESSES);
        let print = fingerprint(&unhex(&now.kept.certificate).unwrap_or_default());
        let code = random_hex(16);
        now.invite = Some((code.clone(), Instant::now() + INVITE_LASTS));
        Ok(Invite { addresses, port: now.kept.port, print, code })
    }

    /// Ends the answers that phones get now, because the user of this computer needs the model.
    pub fn stop_answers(&self) {
        self.stopped.send_replace(());
    }

    /// Fails while a phone gets an answer, for what would end it without a word, such as an update.
    pub fn check_idle(&self) -> ApiResult<()> {
        if self.now.lock().unwrap().answering.is_empty() {
            return Ok(());
        }
        Err(ApiError::new("phones_answering", "A phone is getting an answer."))
    }

    pub fn cancel_invite(&self) {
        self.now.lock().unwrap().invite = None;
    }

    pub fn remove(&self, id: &str) -> ApiResult<()> {
        let mut now = self.now.lock().unwrap();
        self.keep(&mut now, |kept| kept.phones.retain(|phone| phone.id != id))?;
        self.changed.send_replace(());
        Ok(())
    }

    async fn welcome(self: Arc<Self>, listener: TcpListener, tls: TlsAcceptor, mut closed: watch::Receiver<()>) {
        let strangers = Arc::new(Semaphore::new(MOST_STRANGERS));
        loop {
            let came = tokio::select! {
                came = listener.accept() => came,
                _ = closed.changed() => return, // Only when `open` was dropped.
            };
            let Ok((stream, from)) = came else {
                sleep(Duration::from_millis(200)).await; // Out of handles, for example.
                continue;
            };
            if !(self.welcomes)(from.ip()) {
                continue;
            }
            let Ok(place) = strangers.clone().try_acquire_owned() else { continue };
            let Some(stranger) = Stranger::count(&self, from.ip(), place) else { continue };
            let (lending, tls) = (self.clone(), tls.clone());
            tokio::spawn(async move { lending.meet(stream, tls, stranger).await });
        }
    }

    async fn meet(&self, stream: TcpStream, tls: TlsAcceptor, stranger: Stranger) {
        let _ = stream.set_nodelay(true);
        let until = tokio::time::Instant::now() + HELLO;
        // It listens in every network of this computer, and answers only in those of the home.
        let Ok(here) = stream.local_addr() else { return };
        let home = self.home;
        let Ok(home) = tokio::task::spawn_blocking(home).await else { return };
        if !home.addresses.iter().any(|one| here.ip() == *one) {
            return;
        }
        let Ok(Ok(stream)) = timeout_at(until, tls.accept(stream)).await else { return };
        let (from, mut to) = split(stream);
        let mut lines = Lines::new(from);
        if let Err(error) = self.serve(&mut lines, &mut to, stranger, until).await {
            // Only the code: the words may name folders of this computer.
            let _ = timeout(PATIENCE, write_line(&mut to, &json!({ "error": { "code": error.code } }))).await;
        }
        let _ = timeout(PATIENCE, tokio::io::AsyncWriteExt::shutdown(&mut to)).await;
    }

    async fn serve<S: AsyncRead + AsyncWrite + Unpin>(&self, lines: &mut Lines<impl AsyncRead + Unpin>, to: &mut WriteHalf<S>, stranger: Stranger, until: tokio::time::Instant) -> ApiResult<()> {
        let slow = |_| ApiError::new("timeout", "The phone was too slow.");
        let Some(hello) = timeout_at(until, lines.next(SMALL)).await.map_err(slow)?? else { return Ok(()) };
        if hello["v"].as_u64() != Some(VERSION) {
            return Err(ApiError::new("computer_version", "The phone has another version."));
        }
        if hello["do"] == "name" {
            self.check_code(&self.now.lock().unwrap(), &hello)?;
            return write_line(to, &json!({ "name": computer() })).await;
        }
        if hello["do"] == "pair" {
            let mut reply = self.pair(&hello)?;
            drop(stranger);
            // A computer without a model can be paired too.
            let model = patiently(to, self.look()).await?.unwrap_or_default();
            (reply["model"], reply["room"]) = (model["model"].clone(), model["room"].clone());
            return write_line(to, &reply).await;
        }
        let phone = self.known(hello["key"].as_str().unwrap_or_default())?;
        drop(stranger);
        match hello["do"].as_str() {
            Some("look") => {
                let model = patiently(to, self.look()).await??;
                write_line(to, &model).await
            }
            Some("leave") => {
                self.remove(&phone)?;
                write_line(to, &json!({ "done": true })).await
            }
            Some("answer") => {
                let Some(asked) = timeout(PATIENCE, lines.next(LARGE)).await.map_err(slow)?? else { return Ok(()) };
                let _answering = Answering::start(self, &phone)?;
                let mut changed = self.changed.subscribe();
                let mut stopped = self.stopped.subscribe();
                let gone = async {
                    while self.may(&phone) {
                        let _ = changed.changed().await;
                    }
                };
                tokio::select! {
                    done = self.answer(asked, to) => done,
                    // The phone says nothing more, so whatever comes means that it left.
                    _ = lines.next(SMALL) => Ok(()),
                    () = gone => Ok(()),
                    // Said, so that the phone does not look for a fault in the network.
                    _ = stopped.changed() => Err(ApiError::new("model_busy", "The user of the computer needs the model.")),
                }
            }
            _ => Err(ApiError::new("invalid_request", "The phone asked for something unknown.")),
        }
    }

    fn check_code(&self, now: &Now, hello: &Value) -> ApiResult<()> {
        let said = fingerprint(hello["code"].as_str().unwrap_or_default().as_bytes());
        let right = now.invite.as_ref().is_some_and(|(code, until)| *until > Instant::now() && fingerprint(code.as_bytes()) == said);
        if right { Ok(()) } else { Err(ApiError::new("computer_code_old", "The code is over.")) }
    }

    fn pair(&self, hello: &Value) -> ApiResult<Value> {
        let mut now = self.now.lock().unwrap();
        self.check_code(&now, hello)?;
        let key = random_hex(32);
        let before = hello["was"].as_str().map(|key| fingerprint(key.as_bytes()));
        let phone = Paired {
            id: random_hex(8),
            name: plain_name(hello["name"].as_str().unwrap_or_default(), "Android"),
            print: fingerprint(key.as_bytes()),
            paired: seconds(),
            seen: seconds(),
        };
        self.keep(&mut now, |kept| {
            kept.phones.retain(|one| Some(&one.print) != before.as_ref());
            kept.phones.push(phone);
        })?;
        now.invite = None;
        self.changed.send_replace(());
        Ok(json!({ "key": key, "name": computer() }))
    }

    /// The phone that has this key. Hashes are compared, so the time it takes tells nothing about a key.
    fn known(&self, key: &str) -> ApiResult<String> {
        let print = fingerprint(key.as_bytes());
        let mut now = self.now.lock().unwrap();
        let on = now.kept.on;
        let phone = now.kept.phones.iter_mut().find(|phone| on && phone.print == print);
        let phone = phone.ok_or_else(|| ApiError::new("computer_refused", "This phone is not paired."))?;
        phone.seen = seconds(); // Saved with the next change. It is only shown.
        Ok(phone.id.clone())
    }

    fn may(&self, id: &str) -> bool {
        let now = self.now.lock().unwrap();
        now.kept.on && now.kept.phones.iter().any(|phone| phone.id == id)
    }

    async fn look(&self) -> ApiResult<Value> {
        let said: Value = (self.ask)("lend_status", json!({})).await?.json().await?;
        Ok(json!({ "model": said["model"], "room": said["room"] }))
    }

    async fn answer(&self, asked: Value, to: &mut (impl AsyncWrite + Unpin)) -> ApiResult<()> {
        let model = patiently(to, self.look()).await??;
        write_line(to, &model).await?;
        let params = json!({ "messages": asked["messages"], "sampling": asked["sampling"] });
        let mut body = patiently(to, (self.ask)("lend_stream", params)).await??.bytes_stream();
        let mut pending = Vec::new();
        loop {
            let Some(part) = patiently(to, body.next()).await? else { return Ok(()) };
            pending.extend_from_slice(&part?);
            for line in take_lines(&mut pending) {
                let line: Value = serde_json::from_str(&line)?;
                if let Some(code) = line["error"]["code"].as_str() {
                    return Err(ApiError::new(code, "Core stopped."));
                }
                write_line(to, &line).await?;
            }
        }
    }
}

/// Waits for something, and tells the phone all the while that the computer is still there.
async fn patiently<T>(to: &mut (impl AsyncWrite + Unpin), what: impl Future<Output = T>) -> ApiResult<T> {
    tokio::pin!(what);
    loop {
        match timeout(BEAT, &mut what).await {
            Ok(done) => return Ok(done),
            Err(_) => write_line(to, &json!({ "wait": true })).await?,
        }
    }
}

fn acceptor(kept: &Kept) -> Option<TlsAcceptor> {
    let certificate = CertificateDer::from(unhex(&kept.certificate).filter(|bytes| !bytes.is_empty())?);
    let key = PrivatePkcs8KeyDer::from(sealed(&unhex(&kept.key)?, false)?);
    let config = ServerConfig::builder_with_provider(crypto())
        .with_protocol_versions(&[&TLS13])
        .and_then(|made| made.with_no_client_auth().with_single_cert(vec![certificate], key.into()))
        .ok()?;
    Some(TlsAcceptor::from(Arc::new(config)))
}

/// A connection that has not said yet who it is. It is not counted any more when this is dropped.
struct Stranger {
    lending: Arc<Lending>,
    from: IpAddr,
    _place: OwnedSemaphorePermit,
}

impl Stranger {
    fn count(lending: &Arc<Lending>, from: IpAddr, place: OwnedSemaphorePermit) -> Option<Self> {
        let mut now = lending.now.lock().unwrap();
        let here = now.strangers.entry(from).or_default();
        if *here >= MOST_FROM_ONE {
            return None;
        }
        *here += 1;
        Some(Self { lending: lending.clone(), from, _place: place })
    }
}

impl Drop for Stranger {
    fn drop(&mut self) {
        let mut now = self.lending.now.lock().unwrap();
        if let Some(here) = now.strangers.get_mut(&self.from) {
            *here -= 1;
            if *here == 0 {
                now.strangers.remove(&self.from);
            }
        }
    }
}

/// A phone gets one answer at a time, so that none can fill the computer with work.
struct Answering<'a>(&'a Lending, String);

impl<'a> Answering<'a> {
    fn start(lending: &'a Lending, id: &str) -> ApiResult<Self> {
        if !lending.now.lock().unwrap().answering.insert(id.to_owned()) {
            return Err(ApiError::new("chat_busy", "This phone is getting an answer now."));
        }
        Ok(Self(lending, id.to_owned()))
    }
}

impl Drop for Answering<'_> {
    fn drop(&mut self) {
        self.0.now.lock().unwrap().answering.remove(&self.1);
    }
}

type Lent<'a> = tauri::State<'a, Arc<Lending>>;

#[tauri::command]
pub fn phones_status(lending: Lent<'_>) -> Status {
    lending.status()
}

#[tauri::command]
pub async fn phones_turn(lending: Lent<'_>, on: bool) -> ApiResult<Status> {
    lending.turn(on).await?;
    Ok(lending.status())
}

#[tauri::command]
pub fn phones_invite(lending: Lent<'_>) -> ApiResult<Picture> {
    lending.invite()
}

#[tauri::command]
pub fn phones_cancel(lending: Lent<'_>) {
    lending.cancel_invite();
}

#[tauri::command]
pub fn phones_stop(lending: Lent<'_>) {
    lending.stop_answers();
}

#[tauri::command]
pub fn phones_remove(lending: Lent<'_>, id: String) -> ApiResult<Status> {
    lending.remove(&id)?;
    Ok(lending.status())
}

#[cfg(test)]
pub mod tests;
