//! Uses the model of the user's computer over the home network. See link.rs.
//!
//! The conversation stays on the phone. The computer gets what its model must read for one answer.

use std::net::{IpAddr, Ipv4Addr, SocketAddr, UdpSocket};
use std::sync::Arc;
use std::time::Duration;

use futures_util::stream::{FuturesUnordered, StreamExt};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::io::{split, ReadHalf, WriteHalf};
use tokio::net::TcpStream;
use tokio::time::timeout;
use tokio_rustls::client::TlsStream;
use tokio_rustls::rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use tokio_rustls::rustls::crypto::{verify_tls13_signature, CryptoProvider};
use tokio_rustls::rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use tokio_rustls::rustls::{self, version::TLS13, CertificateError, ClientConfig, DigitallySignedStruct, SignatureScheme};
use tokio_rustls::TlsConnector;

use crate::error::{ApiError, ApiResult};
use crate::link::{crypto, fingerprint, may_call, plain_name, write_line, Invite, Lines, BEAT, VERSION};

/// The id of the computer's model among the models of the phone.
pub const ID: &str = "computer";
const REACH: Duration = Duration::from_secs(4);
/// A neighbour that is not the computer mostly does not answer at all.
const KNOCK: Duration = Duration::from_millis(1500);
/// The computer says something every BEAT, so after this it is gone.
const SILENCE: Duration = Duration::from_secs(BEAT.as_secs() * 5);
const LONGEST_LINE: usize = 1_000_000;

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Computer {
    pub name: String,
    addresses: Vec<Ipv4Addr>,
    port: u16,
    /// Of its certificate.
    print: String,
    /// What the computer knows this phone by. Other apps cannot read this file.
    key: String,
    /// The model that answered last.
    pub model: Option<String>,
    /// How many tokens it takes.
    room: Option<usize>,
}

impl Computer {
    /// Not less than on the phone, and not so much that a strange number fills its memory.
    pub fn room(&self) -> usize {
        self.room.unwrap_or(super::prompt::ROOM).clamp(1_000, 100_000)
    }

    /// Its model, or its own name while it has none.
    pub fn shown(&self) -> String {
        self.model.clone().unwrap_or_else(|| self.name.clone())
    }

    /// The same, and where that is.
    pub fn shown_with_place(&self) -> String {
        self.model.as_ref().map_or_else(|| self.name.clone(), |model| format!("{model} · {}", self.name))
    }

    pub fn same_pairing(&self, other: &Self) -> bool {
        self.key == other.key
    }

    fn learn(&mut self, said: &Value) {
        let short = |text: &str| text.chars().take(100).collect::<String>();
        self.model = said["model"].as_str().map(short);
        self.room = said["room"].as_u64().map(|room| room as usize);
    }
}

/// Trusts one certificate: the one whose fingerprint was in the code on the computer's screen.
#[derive(Debug)]
struct OnlyThis {
    print: String,
    crypto: Arc<CryptoProvider>,
}

impl ServerCertVerifier for OnlyThis {
    fn verify_server_cert(&self, certificate: &CertificateDer<'_>, _: &[CertificateDer<'_>], _: &ServerName<'_>, _: &[u8], _: UnixTime) -> Result<ServerCertVerified, rustls::Error> {
        if fingerprint(certificate) == self.print {
            return Ok(ServerCertVerified::assertion());
        }
        Err(not_this())
    }

    fn verify_tls12_signature(&self, _: &[u8], _: &CertificateDer<'_>, _: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, rustls::Error> {
        Err(rustls::Error::General("Only TLS 1.3 is used.".into()))
    }

    /// Without this anyone could show the certificate, which is no secret.
    fn verify_tls13_signature(&self, message: &[u8], certificate: &CertificateDer<'_>, signed: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(message, certificate, signed, &self.crypto.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.crypto.signature_verification_algorithms.supported_schemes()
    }
}

type Stream = TlsStream<TcpStream>;

/// Who is at an address.
enum Found {
    Computer(Ipv4Addr, Box<Stream>),
    /// It speaks as DarLLM does, but shows another certificate.
    Another,
    Nobody,
}

async fn call(address: Ipv4Addr, port: u16, tls: &TlsConnector, limit: Duration) -> Found {
    let Ok(Ok(reached)) = timeout(limit, TcpStream::connect(SocketAddr::new(address.into(), port))).await else { return Found::Nobody };
    let _ = reached.set_nodelay(true);
    let name = ServerName::try_from("darllm.home").expect("it is a name");
    match timeout(REACH, tls.connect(name, reached)).await {
        Ok(Ok(stream)) => Found::Computer(address, Box::new(stream)),
        Ok(Err(error)) if error.get_ref().and_then(|inner| inner.downcast_ref()) == Some(&not_this()) => Found::Another,
        _ => Found::Nobody,
    }
}

/// The first of them that is the computer.
async fn first(addresses: &[Ipv4Addr], port: u16, tls: &TlsConnector, limit: Duration) -> Found {
    let mut calls: FuturesUnordered<_> = addresses.iter().filter(|one| may_call((**one).into())).map(|one| call(*one, port, tls, limit)).collect();
    let mut best = Found::Nobody;
    while let Some(found) = calls.next().await {
        match found {
            Found::Computer(..) => return found,
            Found::Another => best = found,
            Found::Nobody => {}
        }
    }
    best
}

fn not_this() -> rustls::Error {
    CertificateError::ApplicationVerificationFailure.into()
}

/// The other places in the network of the computer, if the phone is in it now. The router gives a
/// computer another address now and then. In another network nobody is asked.
fn neighbours(known: &[Ipv4Addr], mine: Option<Ipv4Addr>) -> Vec<Ipv4Addr> {
    let Some([a, b, c, me]) = mine.map(|one| one.octets()) else { return Vec::new() };
    if !known.iter().any(|one| one.octets()[..3] == [a, b, c]) {
        return Vec::new();
    }
    (1..255).filter(|last| *last != me).map(|last| Ipv4Addr::new(a, b, c, last)).filter(|one| !known.contains(one)).collect()
}

/// Where the phone is itself. Nothing is sent: it only asks which way would be used.
fn mine(towards: Ipv4Addr) -> Option<Ipv4Addr> {
    let socket = UdpSocket::bind("0.0.0.0:0").ok()?;
    socket.connect((towards, 9)).ok()?;
    match socket.local_addr().ok()?.ip() {
        IpAddr::V4(v4) if v4.is_private() => Some(v4),
        _ => None,
    }
}

struct Talk {
    lines: Lines<ReadHalf<Stream>>,
    to: WriteHalf<Stream>,
}

impl Talk {
    async fn open(addresses: &mut Vec<Ipv4Addr>, port: u16, print: &str) -> ApiResult<Self> {
        let crypto = crypto();
        let config = ClientConfig::builder_with_provider(crypto.clone())
            .with_protocol_versions(&[&TLS13])
            .map_err(|e| ApiError::new("computer_failed", e.to_string()))?
            .dangerous() // It is stricter than the usual check: see OnlyThis.
            .with_custom_certificate_verifier(Arc::new(OnlyThis { print: print.to_owned(), crypto }))
            .with_no_client_auth();
        let tls = TlsConnector::from(Arc::new(config));
        let mut found = first(addresses, port, &tls, REACH).await;
        // At a neighbour's address another DarLLM is no surprise. Where the computer was, it says that it changed.
        let changed = matches!(found, Found::Another);
        if !matches!(found, Found::Computer(..)) {
            let near = neighbours(addresses, addresses.first().copied().and_then(mine));
            found = first(&near, port, &tls, KNOCK).await;
        }
        let Found::Computer(at, stream) = found else {
            let code = if changed { "computer_other" } else { "computer_away" };
            return Err(ApiError::new(code, "The computer does not answer."));
        };
        // It is asked first the next time.
        addresses.retain(|one| *one != at);
        addresses.insert(0, at);
        addresses.truncate(8);
        let (from, to) = split(*stream);
        Ok(Self { lines: Lines::new(from), to })
    }

    async fn say(&mut self, line: Value) -> ApiResult<()> {
        timeout(SILENCE, write_line(&mut self.to, &line)).await.map_err(|_| lost())?.map_err(|_| lost())
    }

    async fn hear(&mut self) -> ApiResult<Value> {
        loop {
            let line = timeout(SILENCE, self.lines.next(LONGEST_LINE)).await.map_err(|_| lost())?.map_err(|_| lost())?.ok_or_else(lost)?;
            if line["wait"] == true {
                continue; // It is still there.
            }
            return match line["error"]["code"].as_str() {
                Some(code) => Err(refusal(code)),
                None => Ok(line),
            };
        }
    }
}

fn lost() -> ApiError {
    ApiError::new("computer_lost", "The connection to the computer broke.")
}

/// The computer's reasons as the phone tells them. Its own texts speak of the phone's engine.
fn refusal(code: &str) -> ApiError {
    let code = match code {
        "prompt_too_long" | "computer_code_old" | "computer_refused" | "computer_version" => code,
        "no_model" => "computer_no_model",
        "cloud_model" => "computer_cloud",
        "chat_busy" | "model_busy" => "computer_busy",
        _ => "computer_failed",
    };
    ApiError::new(code, "The computer refused.")
}

/// What the computer of a code is called. The code stays good.
pub async fn name(code: &str) -> ApiResult<String> {
    let Invite { mut addresses, port, print, code } = Invite::read(code)?;
    let mut talk = Talk::open(&mut addresses, port, &print).await?;
    talk.say(json!({ "v": VERSION, "do": "name", "code": code })).await?;
    let said = talk.hear().await?;
    // Shown in a question, so without letters that cannot be seen or that turn the text around.
    said["name"].as_str().map(|name| plain_name(name, "PC")).ok_or_else(|| ApiError::new("computer_failed", "The computer has no name."))
}

pub async fn pair(code: &str, name: &str, before: Option<&Computer>) -> ApiResult<Computer> {
    let Invite { mut addresses, port, print, code } = Invite::read(code)?;
    let mut talk = Talk::open(&mut addresses, port, &print).await?;
    // The same computer forgets the older pairing. Another one must not see its key.
    let was = before.filter(|one| one.print == print).map(|one| one.key.clone());
    talk.say(json!({ "v": VERSION, "do": "pair", "code": code, "name": name, "was": was })).await?;
    let said = talk.hear().await?;
    let text = |name: &str| said[name].as_str().filter(|text| !text.is_empty()).map(|text| text.chars().take(100).collect::<String>());
    let (Some(key), Some(name)) = (text("key"), text("name").map(|name| plain_name(&name, "PC"))) else {
        return Err(ApiError::new("computer_failed", "The computer's answer is not known."));
    };
    let mut computer = Computer { name, addresses, port, print, key, model: None, room: None };
    computer.learn(&said);
    Ok(computer)
}

impl Computer {
    async fn open(&mut self, wish: &str) -> ApiResult<Talk> {
        let mut talk = Talk::open(&mut self.addresses, self.port, &self.print).await?;
        talk.say(json!({ "v": VERSION, "do": wish, "key": self.key })).await?;
        Ok(talk)
    }

    /// Asks which model it has now.
    pub async fn look(&mut self) -> ApiResult<()> {
        let said = self.open("look").await?.hear().await?;
        self.learn(&said);
        Ok(())
    }

    /// Tells it to forget this phone.
    pub async fn leave(&mut self) -> ApiResult<()> {
        self.open("leave").await?.hear().await.map(|_| ())
    }

    /// Streams an answer, as Engine::answer does. Dropping it hangs up, and the computer stops.
    pub async fn answer(&mut self, messages: &[Value], sampling: &Value, send: impl Fn(Value), on_text: impl Fn(&str)) -> ApiResult<bool> {
        let mut talk = self.open("answer").await?;
        // Nothing to steer with is null, not an empty text or list.
        talk.say(json!({ "messages": messages, "sampling": sampling.as_object() })).await?;
        let said = talk.hear().await?;
        self.learn(&said);
        loop {
            let line = talk.hear().await?;
            if let Some(text) = line["chunk"].as_str() {
                on_text(text);
            } else if line["progress"]["stage"].is_string() {
                send(json!({ "progress": line["progress"] }));
            } else if line["done"] == true {
                return Ok(line["cut"] == true);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_computers_own_network_is_searched() {
        let ip = |last| Ipv4Addr::new(192, 168, 1, last);
        let known = [ip(7), Ipv4Addr::new(172, 20, 0, 1)];
        let near = neighbours(&known, Some(ip(20)));
        assert_eq!(near.len(), 252);
        assert!(!near.contains(&ip(7)) && !near.contains(&ip(20)));
        assert!(neighbours(&known, Some(Ipv4Addr::new(10, 0, 0, 5))).is_empty());
        assert!(neighbours(&known, None).is_empty());
    }
}
