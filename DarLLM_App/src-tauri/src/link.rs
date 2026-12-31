//! What the computer and the phone agree on, so that the phone can use the computer's model.
//!
//! The computer (lending.rs) listens in the home network, and only while the user has it on. The
//! phone (phone/computer.rs) reads a picture of a code from the computer's screen. In it is the
//! fingerprint of the computer's certificate, so the phone knows for sure whom it talks to, and a
//! secret that works once, so the computer knows that this phone stood before its screen.
//!
//! Over TLS each side writes lines of JSON. The phone starts with who it is and what it wants:
//!   {"v":1,"do":"name","code":…}                   ->  {"name":…}, for the question before pairing
//!   {"v":1,"do":"pair","code":…,"name":…,"was":…}  ->  {"key":…,"name":…,"model":…,"room":…}
//!   {"v":1,"do":"look","key":…}                    ->  {"model":…,"room":…}
//!   {"v":1,"do":"leave","key":…}                   ->  {"done":true}
//!   {"v":1,"do":"answer","key":…}, then {"messages":[…],"sampling":{…}}
//!       ->  {"model":…,"room":…}, then the lines that Core streams
//! Before any of these the computer may say {"wait":true}, which only means that it is still there.
//! A refusal is {"error":{"code":…}}. Hanging up stops the answer.
//!
//! After 1.0.1 is out, a computer must go on answering what version 1 asks, because phones and
//! computers are not updated on the same day. That includes the names in "sampling", which Core
//! checks (SAMPLING in DarLLM_Core/app/core/lending.py): add to them, and never take one away.

use std::net::{IpAddr, Ipv4Addr};
use std::sync::Arc;
use std::time::Duration;

use serde_json::Value;
use sha2::{Digest, Sha256};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio_rustls::rustls::crypto::{ring, CryptoProvider};

use crate::error::{ApiError, ApiResult};

pub const VERSION: u64 = 1;
/// How often the computer says that it is still there.
pub const BEAT: Duration = Duration::from_secs(5);
const START: &str = "DARLLM";
/// More would make the code hard to photograph. The first one is mostly the right one.
pub const MOST_ADDRESSES: usize = 4;

/// The one that the app has already. "Deprecated" because it has no keys against the quantum
/// computers of the future; the one that has them needs more tools to build on Windows and Android.
#[allow(deprecated)]
pub fn crypto() -> Arc<CryptoProvider> {
    Arc::new(ring::default_provider())
}

pub fn fingerprint(bytes: &[u8]) -> String {
    Sha256::digest(bytes).iter().map(|b| format!("{b:02x}")).collect()
}

/// The name that a device gives itself, without letters that cannot be seen or that turn the text around.
pub fn plain_name(said: &str, otherwise: &str) -> String {
    let hidden = |c: char| c.is_control() || matches!(c, '\u{061C}' | '\u{200B}'..='\u{200F}' | '\u{2028}'..='\u{202E}' | '\u{2060}'..='\u{2069}' | '\u{FEFF}');
    let name: String = said.chars().filter(|c| !hidden(*c)).take(60).collect();
    if name.trim().is_empty() { otherwise.into() } else { name.trim().to_owned() }
}

/// An address inside a home. Anything else is neither answered nor called.
pub fn at_home(address: IpAddr) -> bool {
    match address {
        IpAddr::V4(v4) => v4.is_private(),
        IpAddr::V6(v6) => v6.to_ipv4_mapped().is_some_and(|v4| at_home(v4.into())),
    }
}

/// The same, and in tests this machine too, which plays both sides.
#[cfg(any(mobile, test))]
pub fn may_call(address: IpAddr) -> bool {
    at_home(address) || (cfg!(test) && address.is_loopback())
}

/// What the code on the computer's screen says.
#[derive(Clone, Debug, PartialEq)]
pub struct Invite {
    pub addresses: Vec<Ipv4Addr>,
    pub port: u16,
    /// Of the computer's certificate.
    pub print: String,
    /// Works once, and for a few minutes.
    pub code: String,
}

impl Invite {
    /// Only capitals, digits and a few signs, which make a QR code with larger squares.
    pub fn text(&self) -> String {
        let addresses: Vec<String> = self.addresses.iter().map(ToString::to_string).collect();
        format!("{START}:{VERSION}:{}:{}:{}:{}", addresses.join("/"), self.port, self.print, self.code).to_uppercase()
    }

    #[cfg(any(mobile, test))] // Only a phone reads a code.
    pub fn read(text: &str) -> ApiResult<Self> {
        let wrong = || ApiError::new("computer_code", "This is not a code of DarLLM.");
        let parts: Vec<&str> = text.trim().split(':').collect();
        if parts[0] != START {
            return Err(wrong());
        }
        if parts.get(1).and_then(|version| version.parse().ok()) != Some(VERSION) {
            return Err(ApiError::new("computer_version", "The computer has another version of DarLLM."));
        }
        let [_, _, addresses, port, print, code] = parts[..] else { return Err(wrong()) };
        let hex = |text: &str, length: usize| text.len() == length && text.chars().all(|c| c.is_ascii_hexdigit());
        let addresses: Vec<Ipv4Addr> =
            addresses.split('/').filter_map(|one| one.parse().ok()).filter(|one: &Ipv4Addr| may_call((*one).into())).take(MOST_ADDRESSES).collect();
        let port = port.parse().map_err(|_| wrong())?;
        if addresses.is_empty() || port == 0 || !hex(print, 64) || !hex(code, 32) {
            return Err(wrong());
        }
        Ok(Self { addresses, port, print: print.to_lowercase(), code: code.to_lowercase() })
    }
}

/// Reads lines of JSON. Nothing longer than the limit is kept, whoever sends it.
pub struct Lines<R> {
    from: R,
    read: Vec<u8>,
    /// Up to here there is no end of a line.
    looked: usize,
}

impl<R: AsyncRead + Unpin> Lines<R> {
    pub fn new(from: R) -> Self {
        Self { from, read: Vec::new(), looked: 0 }
    }

    /// The next line, or None when the other side hung up. Can be dropped and called again.
    pub async fn next(&mut self, limit: usize) -> ApiResult<Option<Value>> {
        loop {
            if let Some(end) = self.read[self.looked..].iter().position(|b| *b == b'\n') {
                let line: Vec<u8> = self.read.drain(..=self.looked + end).collect();
                self.looked = 0;
                return Ok(Some(serde_json::from_slice(&line)?));
            }
            self.looked = self.read.len();
            if self.read.len() > limit {
                return Err(ApiError::new("invalid_request", "The line is too long."));
            }
            let mut part = [0u8; 8192];
            let count = self.from.read(&mut part).await?;
            if count == 0 {
                return Ok(None);
            }
            self.read.extend_from_slice(&part[..count]);
        }
    }
}

pub async fn write_line(to: &mut (impl AsyncWrite + Unpin), line: &Value) -> ApiResult<()> {
    let mut bytes = serde_json::to_vec(line)?;
    bytes.push(b'\n');
    to.write_all(&bytes).await?;
    to.flush().await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn invite() -> Invite {
        Invite { addresses: vec![Ipv4Addr::new(192, 168, 1, 7), Ipv4Addr::new(10, 0, 0, 2)], port: 47815, print: "ab".repeat(32), code: "12".repeat(16) }
    }

    #[test]
    fn the_code_says_all_that_the_phone_needs() {
        assert_eq!(Invite::read(&invite().text()).unwrap(), invite());
    }

    #[test]
    fn another_code_is_refused() {
        let text = invite().text();
        for (wrong, code) in [
            ("https://example.com".to_owned(), "computer_code"),
            (text.replace("192.168.1.7/10.0.0.2", "8.8.8.8"), "computer_code"),
            (text.replace("192.168.1.7/10.0.0.2", ""), "computer_code"),
            (text.replace("47815", "0"), "computer_code"),
            (text.replacen("ABAB", "AB", 1), "computer_code"),
            (text.replacen("1212", "ZZ12", 1), "computer_code"),
            (text.replace("DARLLM:1:", "DARLLM:2:"), "computer_version"),
        ] {
            assert_eq!(Invite::read(&wrong).unwrap_err().code, code, "{wrong}");
        }
        // An address outside the home is left out, and the others stay.
        assert_eq!(Invite::read(&text.replace("10.0.0.2", "1.1.1.1")).unwrap().addresses.len(), 1);
    }

    #[test]
    fn only_a_home_is_home() {
        for (address, home) in [("192.168.1.2", true), ("10.1.2.3", true), ("172.20.0.1", true), ("172.32.0.1", false),
            ("8.8.8.8", false), ("100.64.0.1", false), ("0.0.0.0", false), ("127.0.0.1", false), ("169.254.1.1", false), ("::ffff:192.168.1.2", true), ("::ffff:8.8.8.8", false), ("2001:db8::1", false)] {
            assert_eq!(at_home(address.parse().unwrap()), home, "{address}");
        }
    }

    #[tokio::test]
    async fn lines_have_a_limit() {
        let mut lines = Lines::new(&b"{\"a\":1}\n{\"b\":2}\nrest"[..]);
        assert_eq!(lines.next(10).await.unwrap(), Some(json!({ "a": 1 })));
        assert_eq!(lines.next(10).await.unwrap(), Some(json!({ "b": 2 })));
        assert_eq!(lines.next(10).await.unwrap(), None);
        let long = vec![b'x'; 100_000];
        assert_eq!(Lines::new(&long[..]).next(1000).await.unwrap_err().code, "invalid_request");
    }
}
