//! Reads what the start of a GGUF file says about the model.
//!
//! Format: https://github.com/ggml-org/ggml/blob/master/docs/gguf.md

use std::collections::HashMap;

#[derive(Clone, Debug, PartialEq)]
pub enum Item {
    Number(f64),
    Text(String),
    Numbers(Vec<f64>),
}

pub type Header = HashMap<String, Item>;

const STRING: u32 = 8;
const ARRAY: u32 = 9;
/// Longer lists, such as the vocabulary, are left out.
const MAX_LIST: u64 = 1000;

struct Reader<'a>(&'a [u8]);

impl<'a> Reader<'a> {
    fn take(&mut self, count: u64) -> Option<&'a [u8]> {
        let (head, rest) = self.0.split_at_checked(usize::try_from(count).ok()?)?;
        self.0 = rest;
        Some(head)
    }

    fn array<const N: usize>(&mut self) -> Option<[u8; N]> {
        self.take(N as u64)?.try_into().ok()
    }

    fn u32(&mut self) -> Option<u32> {
        Some(u32::from_le_bytes(self.array()?))
    }

    fn u64(&mut self) -> Option<u64> {
        Some(u64::from_le_bytes(self.array()?))
    }

    fn string(&mut self) -> Option<String> {
        let length = self.u64()?;
        Some(String::from_utf8_lossy(self.take(length)?).into_owned())
    }

    fn number(&mut self, kind: u32) -> Option<f64> {
        Some(match kind {
            0 | 7 => self.array::<1>()?[0].into(),
            1 => i8::from_le_bytes(self.array()?).into(),
            2 => u16::from_le_bytes(self.array()?).into(),
            3 => i16::from_le_bytes(self.array()?).into(),
            4 => self.u32()?.into(),
            5 => i32::from_le_bytes(self.array()?).into(),
            6 => f32::from_le_bytes(self.array()?).into(),
            10 => self.u64()? as f64,
            11 => i64::from_le_bytes(self.array()?) as f64,
            12 => f64::from_le_bytes(self.array()?),
            _ => return None,
        })
    }

    fn item(&mut self, kind: u32) -> Option<Option<Item>> {
        if kind == STRING {
            return Some(Some(Item::Text(self.string()?)));
        }
        if kind != ARRAY {
            return Some(Some(Item::Number(self.number(kind)?)));
        }
        let (inner, count) = (self.u32()?, self.u64()?);
        if inner == STRING {
            for _ in 0..count {
                let length = self.u64()?;
                self.take(length)?;
            }
            return Some(None);
        }
        if count <= MAX_LIST {
            return Some(Some(Item::Numbers((0..count).map(|_| self.number(inner)).collect::<Option<_>>()?)));
        }
        for _ in 0..count {
            self.number(inner)?;
        }
        Some(None)
    }
}

/// Returns what is in `start`, which usually ends in the middle of something.
pub fn read(start: &[u8]) -> Option<Header> {
    let mut reader = Reader(start);
    if reader.take(4)? != b"GGUF" || !matches!(reader.u32()?, 2 | 3) {
        return None;
    }
    reader.u64()?; // How many tensors.
    let count = reader.u64()?;
    let mut found = Header::new();
    for _ in 0..count {
        let Some(key) = reader.string() else { break };
        let Some(kind) = reader.u32() else { break };
        match reader.item(kind) {
            Some(Some(item)) => drop(found.insert(key, item)),
            Some(None) => {}
            None => break,
        }
    }
    Some(found)
}

/// Counts the parameters of the model, when `start` holds the whole list of tensors.
pub fn parameters(start: &[u8]) -> Option<u64> {
    let mut reader = Reader(start);
    if reader.take(4)? != b"GGUF" || !matches!(reader.u32()?, 2 | 3) {
        return None;
    }
    let (tensors, count) = (reader.u64()?, reader.u64()?);
    for _ in 0..count {
        reader.string()?;
        let kind = reader.u32()?;
        reader.item(kind)?;
    }
    let mut total: u64 = 0;
    for _ in 0..tensors {
        reader.string()?;
        let mut size: u64 = 1;
        for _ in 0..reader.u32()? {
            size = size.checked_mul(reader.u64()?)?;
        }
        reader.take(4 + 8)?; // The type, and where the data is.
        total = total.checked_add(size)?;
    }
    (total > 0).then_some(total)
}

/// Works out the memory that a model takes with this context, and how much of its weights
/// one word needs, from its header.
///
/// The same estimate as `needs` in DarLLM_Core's model_search.py, which was within
/// 7% of what we measured. Both are tested with DarLLM_Core/tests/data/model_needs.json.
pub fn needs(header: &Header, size: u64, parameters: Option<u64>, context: u64) -> Option<(u64, u64)> {
    let Some(Item::Text(kind)) = header.get("general.architecture") else { return None };
    let get = |name: &str| header.get(&format!("{kind}.{name}"));
    let number = |name: &str| match get(name) {
        Some(Item::Number(n)) if *n >= 0.0 => *n as u64,
        _ => 0,
    };
    let layers = number("block_count");
    let width = number("embedding_length");
    let heads = match get("attention.head_count") {
        Some(Item::Numbers(all)) => all.iter().fold(0.0, |a: f64, b| a.max(*b)) as u64,
        _ => number("attention.head_count"),
    };
    if !(1..=1000).contains(&layers) || !(1..1_000_000).contains(&width) || !(1..1_000_000).contains(&heads) {
        return None;
    }
    // Some models give each layer its own number.
    let by_layer = |name: &str, layer: u64, default: u64| match get(name) {
        Some(Item::Numbers(all)) if all.len() as u64 == layers => all[layer as usize].max(0.0) as u64,
        Some(Item::Number(n)) => n.max(0.0) as u64,
        _ => default,
    };
    let or = |a: u64, b: u64| if a > 0 { a } else { b };
    let context = context.min(or(number("context_length"), context));
    let window = or(number("attention.sliding_window"), context);
    let every = or(number("full_attention_interval"), 1);
    let mut remembered: u64 = 0;
    for layer in 0..layers {
        if by_layer("attention.recurrent_layers", layer, 0) > 0 || (layer + 1) % every > 0 {
            continue;
        }
        let slides = by_layer("attention.sliding_window_pattern", layer, 0) > 0;
        let part = |part: &str| {
            let swa = if slides { number(&format!("attention.{part}_length_swa")) } else { 0 };
            or(swa, or(number(&format!("attention.{part}_length")), width / heads))
        };
        let length = if slides { context.min(window + 1024) } else { context };
        let own = by_layer("attention.head_count_kv", layer, heads);
        remembered = remembered.checked_add(2u64.checked_mul(own)?.checked_mul(part("key") + part("value"))?.checked_mul(length)?)?;
    }
    let memory = size.checked_add(remembered)?.checked_add(700_000_000)?;

    // In a mixture of experts, one word only goes through a few of them. And in big
    // lookup tables, one word only reads its own rows.
    let big = |name: &str| number(name) as f64;
    let (experts, used) = (big("expert_count"), big("expert_used_count"));
    let in_experts = if experts > 0.0 && used > 0.0 {
        let expert_layers = layers.saturating_sub(number("leading_dense_block_count"));
        3.0 * width as f64 * big("expert_feed_forward_length") * experts * expert_layers as f64
    } else {
        0.0
    };
    let tables: f64 = match get("ple.head_vocab_sizes") {
        Some(Item::Numbers(all)) => all.iter().sum(),
        _ => 0.0,
    };
    let in_tables = big("embedding_length_per_layer_input") * tables;
    let total = (parameters.unwrap_or(0) as f64).max(((in_experts + in_tables) * 1.03).floor()).max(1.0);
    let idle = in_tables + if in_experts > 0.0 { in_experts * (1.0 - (used / experts).min(1.0)) } else { 0.0 };
    let active = (size as f64 * (1.0 - idle / total)) as u64;
    Some((memory, active.max(1)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn text(value: &str) -> Vec<u8> {
        [&(value.len() as u64).to_le_bytes()[..], value.as_bytes()].concat()
    }

    fn file() -> Vec<u8> {
        let number = |key: &str, value: u32| [text(key), 4u32.to_le_bytes().to_vec(), value.to_le_bytes().to_vec()].concat();
        [
            b"GGUF".to_vec(),
            3u32.to_le_bytes().to_vec(),
            0u64.to_le_bytes().to_vec(),
            7u64.to_le_bytes().to_vec(),
            [text("general.architecture"), 8u32.to_le_bytes().to_vec(), text("llama")].concat(),
            number("llama.block_count", 10),
            number("llama.embedding_length", 1000),
            number("llama.attention.head_count", 10),
            number("llama.attention.head_count_kv", 5),
            [text("tokens"), 9u32.to_le_bytes().to_vec(), 8u32.to_le_bytes().to_vec(), 2u64.to_le_bytes().to_vec(), text("a"), text("ب")].concat(),
            number("llama.context_length", 4096),
        ]
        .concat()
    }

    #[test]
    fn reads_and_estimates() {
        let header = read(&file()).unwrap();
        assert_eq!(header["llama.context_length"], Item::Number(4096.0));
        assert!(!header.contains_key("tokens"));
        assert_eq!(needs(&header, 1000, None, 8192), Some((1000 + 2 * 10 * 5 * 200 * 4096 + 700_000_000, 1000)));
    }

    #[test]
    fn agrees_with_the_computer_on_what_a_model_needs() {
        use serde_json::Value;
        let cases: Vec<Value> =
            serde_json::from_str(include_str!("../../../../DarLLM_Core/tests/data/model_needs.json")).unwrap();
        assert!(!cases.is_empty());
        for case in &cases {
            let number = |value: &Value| value.as_f64().unwrap_or_else(|| f64::from(u8::from(value == &Value::Bool(true))));
            let header: Header = case["header"]
                .as_object()
                .unwrap()
                .iter()
                .map(|(key, value)| {
                    let item = match value {
                        Value::String(text) => Item::Text(text.clone()),
                        Value::Array(all) => Item::Numbers(all.iter().map(number).collect()),
                        one => Item::Number(number(one)),
                    };
                    (key.clone(), item)
                })
                .collect();
            let whole = |name: &str| case[name].as_u64().unwrap();
            assert_eq!(
                needs(&header, whole("size"), Some(whole("parameters")), whole("context")),
                Some((whole("memory"), whole("active"))),
                "{}", case["name"]
            );
        }
    }

    #[test]
    fn counts_the_parameters() {
        let tensor = |name: &str, sizes: &[u64]| {
            let sizes_bytes: Vec<u8> = sizes.iter().flat_map(|n| n.to_le_bytes()).collect();
            [text(name), (sizes.len() as u32).to_le_bytes().to_vec(), sizes_bytes, vec![0; 12]].concat()
        };
        let mut whole = file();
        assert_eq!(parameters(&whole), None);
        whole[8..16].copy_from_slice(&2u64.to_le_bytes());
        whole.extend(tensor("a", &[1000, 2000]));
        whole.extend(tensor("b", &[500]));
        assert_eq!(parameters(&whole), Some(2_000_500));
        assert_eq!(parameters(&whole[..whole.len() - 1]), None);
    }

    #[test]
    fn a_cut_or_strange_file_does_no_harm() {
        let whole = file();
        for end in 0..whole.len() {
            if let Some(header) = read(&whole[..end]) {
                let _ = needs(&header, 1, None, 8192);
            }
        }
        assert!(read(b"PK\x03\x04 something else entirely").is_none());
        let mut huge = whole.clone();
        huge[24..32].copy_from_slice(&u64::MAX.to_le_bytes()); // The length of the first name.
        assert!(read(&huge).unwrap().is_empty());
    }
}
