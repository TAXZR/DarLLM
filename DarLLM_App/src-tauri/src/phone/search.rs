//! Looks on Hugging Face for models that the engine can run and the phone can hold.
//!
//! The same rules as DarLLM_Core's model_search.py. No account is needed, and the site
//! only gets the words of the search: what suits the phone is worked out here.

use std::collections::HashSet;
use std::path::PathBuf;

use futures_util::{future::join_all, StreamExt};
use serde_json::Value;
use sha2::{Digest, Sha256};

use super::catalog::{self, Model};
use super::device::Power;
use super::{gguf, prompt};
use crate::error::{ApiError, ApiResult};

pub const SITE: &str = "https://huggingface.co";
const HEADER: u64 = 512 * 1024; // The start of a file: what it is, before its vocabulary.
const MAX_REPLY: usize = 30_000_000;
const SHOWN: usize = 12;
const LOOK_AT: usize = 24; // Each one costs two small requests.
const AT_ONCE: usize = 6;
/// From the best balance of size and quality to the ones that will do.
const QUANTS: [&str; 10] =
    ["q4_k_m", "q4_k_xl", "q4_k_l", "q4_k_s", "q4_0", "iq4_xs", "q5_k_m", "q5_k_s", "q6_k", "q8_0"];
const HELPERS: [&str; 11] =
    ["mmproj", "mtp", "dflash", "eagle", "draft", "imatrix", "lora", "embed", "vocab", "ngram", "controlvector"];
/// Copies whose limits were taken out. They are found by name, but not suggested.
const UNLOCKED: [&str; 8] =
    ["uncensored", "abliterat", "heretic", "obliterat", "unbound", "unfiltered", "refusal", "nsfw"];

fn offline(error: impl ToString) -> ApiError {
    ApiError::new("no_connection", error.to_string())
}

/// Finds models, best known first. `phone` is None when the user did not allow reading it.
pub async fn find(
    web: &reqwest::Client,
    site: &str,
    words: &str,
    known: &[Model],
    phone: Option<Power>,
    library: PathBuf,
) -> ApiResult<Vec<Model>> {
    let orders: &[&str] = if words.is_empty() { &["trendingScore", "downloads"] } else { &["downloads"] };
    let lists = join_all(orders.iter().map(|order| repos(web, site, words, order))).await;
    let lists = lists.into_iter().collect::<ApiResult<Vec<_>>>()?;
    let longest = lists.iter().map(Vec::len).max().unwrap_or(0);
    let mixed = (0..longest).flat_map(|n| lists.iter().filter_map(move |list| list.get(n)));
    let library = std::fs::read(library).unwrap_or_default();
    let known = known.iter().map(|m| short(&m.name)).collect();
    let chosen = worth_a_look(mixed, !words.is_empty(), known, phone, &library);
    // In order, and a few at a time.
    let looks: Vec<_> = chosen.into_iter().map(|repo| describe(web, site, repo)).collect();
    let found: Vec<ApiResult<Option<Model>>> = futures_util::stream::iter(looks).buffered(AT_ONCE).collect().await;
    if !found.is_empty() && found.iter().all(Result::is_err) {
        return Err(offline("The site did not say anything about its models."));
    }
    let suits = |m: &Model| phone.is_none_or(|phone| catalog::fit(m, phone).is_some());
    Ok(found.into_iter().flatten().flatten().filter(suits).take(SHOWN).collect())
}

async fn repos(web: &reqwest::Client, site: &str, words: &str, order: &str) -> ApiResult<Vec<Value>> {
    let mut query = vec![("filter", "gguf"), ("sort", order), ("limit", "100")];
    query.extend(["gguf", "siblings", "cardData", "gated", "pipeline_tag", "downloads"].map(|name| ("expand[]", name)));
    if !words.is_empty() {
        query.push(("search", words));
    }
    let url = reqwest::Url::parse_with_params(&format!("{site}/api/models"), &query).map_err(offline)?;
    let body = get(web, url, None).await?;
    let reply: Vec<Value> = serde_json::from_slice(&body).map_err(offline)?;
    Ok(reply.into_iter().filter(|repo| repo["id"].is_string()).collect())
}

/// Reads an answer, or only its first `limit` bytes.
async fn get(web: &reqwest::Client, url: reqwest::Url, limit: Option<u64>) -> ApiResult<Vec<u8>> {
    let mut request = web.get(url);
    if let Some(limit) = limit {
        request = request.header("Range", format!("bytes=0-{}", limit - 1));
    }
    let most = limit.map_or(MAX_REPLY, |n| n as usize);
    let mut body = request.send().await.and_then(|r| r.error_for_status()).map_err(offline)?.bytes_stream();
    let mut all = Vec::new();
    while all.len() < most {
        let Some(part) = body.next().await else { break };
        all.extend_from_slice(&part.map_err(offline)?);
    }
    all.truncate(most);
    Ok(all)
}

/// A name that is the same for every copy of a model.
fn short(name: &str) -> String {
    let mut name = name.rsplit('/').next().unwrap_or(name).to_lowercase();
    loop {
        let before = name.len();
        for end in ["gguf", "it", "instruct"] {
            if let Some(rest) = name.strip_suffix(end).filter(|rest| rest.ends_with(['-', '_', '.'])) {
                name = rest.trim_end_matches(['-', '_', '.']).to_owned();
            }
        }
        for mark in ["-qat", "_qat", "-q4", "-q5", "-q6", "-q8", "_q4", "_q8"] {
            if let Some(at) = name.rfind(mark) {
                name.truncate(at);
            }
        }
        if name.len() == before {
            break;
        }
    }
    name.chars().filter(char::is_ascii_alphanumeric).collect()
}

/// Which of our wanted versions a file is, from its name.
fn quant(name: &str) -> Option<usize> {
    let name = name.to_lowercase();
    let mark = |c: Option<char>| c.is_none_or(|c| "-_.".contains(c));
    QUANTS.iter().position(|q| {
        name.match_indices(q).any(|(at, _)| {
            mark(name[..at].chars().next_back()) && mark(name[at + q.len()..].chars().next())
        })
    })
}

/// Picks the file of one good version. Models in several files are for bigger devices.
fn choose_file<'a>(names: impl Iterator<Item = &'a str>) -> Option<&'a str> {
    names
        .filter(|name| {
            let low = name.to_lowercase();
            low.ends_with(".gguf") && !low.contains("-of-0") && !HELPERS.iter().any(|h| low.contains(h))
        })
        .filter_map(|name| Some((quant(name.rsplit('/').next()?.trim_end_matches(".gguf"))?, name.len(), name)))
        .min()
        .map(|(_, _, name)| name)
}

fn file_names(repo: &Value) -> impl Iterator<Item = &str> {
    repo["siblings"].as_array().into_iter().flatten().filter_map(|f| f["rfilename"].as_str())
}

/// Drops what the engine cannot run, and more copies of the same model, before asking for more.
fn worth_a_look<'a>(
    repos: impl Iterator<Item = &'a Value>,
    by_name: bool,
    mut seen: HashSet<String>,
    phone: Option<Power>,
    library: &[u8],
) -> Vec<&'a Value> {
    let mut ids = HashSet::new();
    let mut kinds = HashSet::new();
    let mut can_run = |kind: &str| {
        // The library is searched once for each kind, because it is large.
        if library.is_empty() || kinds.contains(kind) {
            return !kind.is_empty();
        }
        let name = [kind.as_bytes(), b"\0"].concat();
        let known = !kind.is_empty() && library.windows(name.len()).any(|part| part == name);
        if known {
            kinds.insert(kind.to_owned());
        }
        known
    };
    let mut chosen = Vec::new();
    for repo in repos {
        let id = repo["id"].as_str().unwrap_or_default();
        let gated = !matches!(repo["gated"], Value::Null | Value::Bool(false));
        let for_chat =
            matches!(repo["pipeline_tag"].as_str(), None | Some("text-generation" | "image-text-to-text" | "any-to-any"));
        // The smallest version we take keeps more than half a byte for each number of the model.
        let hopeless = phone.is_some_and(|phone| repo["gguf"]["total"].as_u64().unwrap_or(0) / 2 > catalog::room(phone.ram));
        if chosen.len() == LOOK_AT {
            break;
        }
        if gated || !for_chat || hopeless || ids.contains(id) || choose_file(file_names(repo)).is_none() {
            continue;
        }
        if !repo["gguf"]["chat_template"].as_str().is_some_and(|t| !t.is_empty()) {
            continue;
        }
        if !by_name {
            let base = &repo["cardData"]["base_model"];
            let bases = base.as_array().map(Vec::as_slice).unwrap_or(std::slice::from_ref(base));
            let same: Vec<String> = bases.iter().filter_map(Value::as_str).chain([id]).map(short).collect();
            let low = id.to_lowercase();
            if same.iter().any(|name| seen.contains(name)) || UNLOCKED.iter().any(|word| low.contains(word)) {
                continue;
            }
            if !can_run(repo["gguf"]["architecture"].as_str().unwrap_or_default()) {
                continue;
            }
            seen.extend(same);
        } else if !can_run(repo["gguf"]["architecture"].as_str().unwrap_or_default()) {
            continue;
        }
        ids.insert(id);
        chosen.push(repo);
    }
    chosen
}

/// Returns the model, None when it cannot be offered, or an error when the site did not answer.
async fn describe(web: &reqwest::Client, site: &str, repo: &Value) -> ApiResult<Option<Model>> {
    let id = repo["id"].as_str().unwrap_or_default();
    let address = |rest: &str| reqwest::Url::parse(&format!("{site}/{rest}")).map_err(offline);
    let detail: Value =
        serde_json::from_slice(&get(web, address(&format!("api/models/{id}?blobs=true"))?, None).await?).map_err(offline)?;
    let Some(name) = choose_file(file_names(&detail)) else { return Ok(None) };
    let file = detail["siblings"].as_array().into_iter().flatten().find(|f| f["rfilename"] == name);
    let hash = |value: &Value, length: usize| {
        value.as_str().filter(|t| t.len() == length && t.bytes().all(|b| b.is_ascii_hexdigit())).map(str::to_owned)
    };
    let (Some(commit), Some(sha256), Some(size)) = (
        hash(&detail["sha"], 40),
        file.and_then(|f| hash(&f["lfs"]["sha256"], 64)),
        file.and_then(|f| f["size"].as_u64()).filter(|size| *size > 0),
    ) else {
        return Ok(None);
    };
    let url = address(&format!("{id}/resolve/{commit}/{name}"))?;
    let start = get(web, url.clone(), Some(HEADER)).await?;
    // The start seldom reaches the end of the list of tensors, but the site has read the whole file.
    let parameters = repo["gguf"]["total"].as_u64().or_else(|| gguf::parameters(&start));
    let needs = gguf::read(&start).and_then(|h| gguf::needs(&h, size, parameters, prompt::CONTEXT as u64));
    let Some((memory, active)) = needs else {
        return Ok(None);
    };
    let (owner, short_name) = id.split_once('/').unwrap_or((id, id));
    let license = repo["cardData"]["license"].as_str().unwrap_or_default();
    Ok(Some(Model {
        id: folder_name(id),
        name: plain_name(short_name),
        maker: owner.chars().take(100).collect(),
        about: id.chars().take(500).collect(),
        license: match license {
            "" => "غير مذكورة".into(),
            "apache-2.0" => "Apache 2.0".into(),
            "mit" => "MIT".into(),
            "other" => "خاصة".into(),
            other => other.chars().take(100).collect(),
        },
        license_url: address(id)?.into(),
        memory,
        active,
        url: url.into(),
        size,
        sha256: sha256.to_lowercase(),
    }))
}

/// A name that is safe for a file.
fn plain_name(name: &str) -> String {
    let low = name.to_lowercase();
    let end = ["-gguf", "_gguf", ".gguf"].iter().find(|end| low.ends_with(**end)).map_or(0, |end| end.len());
    let safe: String = name
        .chars()
        .take(name.chars().count() - end)
        .take(64)
        .map(|c| if c.is_ascii_alphanumeric() || " ._-".contains(c) { c } else { '-' })
        .collect();
    let safe = safe.trim_matches([' ', '.', '-', '_']);
    if safe.is_empty() { "model".into() } else { safe.into() }
}

/// A folder that belongs to this one repository.
fn folder_name(repo: &str) -> String {
    let mut plain = String::new();
    for c in repo.to_lowercase().chars().take(50) {
        if c.is_ascii_alphanumeric() {
            plain.push(c);
        } else if !plain.ends_with('-') {
            plain.push('-');
        }
    }
    let hash: String = Sha256::digest(repo).iter().take(4).map(|b| format!("{b:02x}")).collect();
    format!("{}-{hash}", plain.trim_matches('-'))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn picks_one_good_file() {
        let pick = |names: &[&'static str]| choose_file(names.iter().copied());
        assert_eq!(pick(&["a-Q8_0.gguf", "a-Q4_K_M.gguf", "mmproj-F16.gguf"]), Some("a-Q4_K_M.gguf"));
        assert_eq!(pick(&["a-UD-Q4_K_XL.gguf", "a-IQ4_XS.gguf"]), Some("a-UD-Q4_K_XL.gguf"));
        assert_eq!(pick(&["x-Q4_K_M-00001-of-00002.gguf", "x-F16.gguf", "mtp-Q4_0.gguf", "README.md"]), None);
        assert_eq!(pick(&["a_q4_0-it.gguf"]), Some("a_q4_0-it.gguf"));
    }

    #[test]
    fn names() {
        assert_eq!(short("google/gemma-4-E2B-it-qat-q4_0-gguf"), "gemma4e2b");
        assert_eq!(short("unsloth/Qwen3.5-2B-GGUF"), short("Qwen3.5 2B"));
        assert_eq!(plain_name("../../x y:GGUF-gguf"), "x y-GGUF");
        assert_eq!(folder_name("unsloth/Qwen3.5-0.8B-GGUF"), "unsloth-qwen3-5-0-8b-gguf-29e69150");
    }

    #[test]
    fn leaves_out_what_cannot_run_and_copies() {
        let repo = |id: &str, kind: &str, more: Value| {
            let mut repo = json!({
                "id": id, "gated": false, "pipeline_tag": "text-generation", "siblings": [{ "rfilename": "m-Q4_K_M.gguf" }],
                "gguf": { "architecture": kind, "chat_template": "x", "total": 1_000_000_000u64 }, "cardData": {},
            });
            repo.as_object_mut().unwrap().extend(more.as_object().unwrap().clone());
            repo
        };
        let all = [
            repo("a/One-GGUF", "llama", json!({})),
            repo("b/One-it-GGUF", "llama", json!({})),
            repo("a/Two", "brandnew", json!({})),
            repo("a/Three", "llama", json!({ "gated": "manual" })),
            repo("a/Four-uncensored", "llama", json!({})),
            repo("a/Five", "llama", json!({ "gguf": { "architecture": "llama", "chat_template": "x", "total": 90_000_000_000u64 } })),
            repo("a/Six", "llama", json!({ "cardData": { "base_model": ["q/Known"] } })),
        ];
        let ids = |by_name| {
            worth_a_look(all.iter(), by_name, HashSet::from(["known".to_string()]), Some(Power { ram: 8_000_000_000, rate: 1 }), b"\0llama\0qwen\0")
                .iter().map(|r| r["id"].as_str().unwrap().to_owned()).collect::<Vec<_>>()
        };
        assert_eq!(ids(false), ["a/One-GGUF"]);
        assert_eq!(ids(true), ["a/One-GGUF", "b/One-it-GGUF", "a/Four-uncensored", "a/Six"]);
    }
}
