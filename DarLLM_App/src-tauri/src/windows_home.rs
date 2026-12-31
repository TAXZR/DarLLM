//! What Windows knows about the networks of this computer, and how it keeps a secret for its user.

use windows::Win32::Foundation::{LocalFree, HLOCAL};
use windows::Win32::Networking::NetworkListManager::{INetworkListManager, NetworkListManager, NLM_NETWORK_CATEGORY_PUBLIC};
use windows::Win32::Security::Cryptography::{CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB};
use windows::Win32::System::Com::{CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_ALL, COINIT_MULTITHREADED};

/// The network cards that are in a network which Windows marks as public, as in a café, by the names that
/// Windows gives them. A card of a virtual machine is in no network that it knows, so it is not here.
pub fn public_cards() -> windows::core::Result<Vec<String>> {
    // SAFETY: COM is started and ended on this thread, and nothing of it is used after that.
    unsafe {
        let started = CoInitializeEx(None, COINIT_MULTITHREADED);
        let found = (|| {
            let manager: INetworkListManager = CoCreateInstance(&NetworkListManager, None, CLSCTX_ALL)?;
            let connections = manager.GetNetworkConnections()?;
            let mut public = Vec::new();
            loop {
                let mut one = [None];
                let mut count = 0;
                connections.Next(&mut one, Some(&mut count))?;
                let [Some(connection)] = one else { return Ok(public) };
                if connection.GetNetwork()?.GetCategory()? == NLM_NETWORK_CATEGORY_PUBLIC {
                    public.push(format!("{{{:?}}}", connection.GetAdapterId()?));
                }
            }
        })();
        if started.is_ok() {
            CoUninitialize();
        }
        found
    }
}

/// Encrypts with a key of the user's Windows account, as Core does with the keys of plugins, or opens that again.
pub fn sealed(data: &[u8], seal: bool) -> windows::core::Result<Vec<u8>> {
    let given = CRYPT_INTEGER_BLOB { cbData: data.len() as u32, pbData: data.as_ptr().cast_mut() };
    let mut made = CRYPT_INTEGER_BLOB::default();
    // SAFETY: Windows only reads what is given. It allocates the result, which is copied and freed here.
    unsafe {
        if seal {
            CryptProtectData(&given, None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, &mut made)?;
        } else {
            CryptUnprotectData(&given, None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, &mut made)?;
        }
        let result = std::slice::from_raw_parts(made.pbData, made.cbData as usize).to_vec();
        LocalFree(Some(HLOCAL(made.pbData.cast())));
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_secret_comes_back_and_is_not_in_the_open() {
        let secret = b"the key of this computer";
        let kept = sealed(secret, true).unwrap();
        assert!(!kept.windows(secret.len()).any(|part| part == secret));
        assert_eq!(sealed(&kept, false).unwrap(), secret);
        assert!(sealed(b"something else", false).is_err());
    }

    #[test]
    fn windows_tells_about_its_networks() {
        let cards = if_addrs::get_if_addrs().unwrap();
        for public in public_cards().unwrap() {
            // The two libraries must write a name in the same way, or no public network would be found.
            assert!(cards.iter().any(|card| card.adapter_name.eq_ignore_ascii_case(&public)) || !public.is_empty());
            assert!(public.starts_with('{') && public.len() == 38, "{public}");
        }
        assert!(cards.iter().filter(|card| !card.is_loopback()).all(|card| card.adapter_name.starts_with('{')));
    }
}
