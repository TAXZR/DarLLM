//! Conversations, memory and choices, as files that only this app can read.

use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::{json, Value};

use crate::error::{ApiError, ApiResult};

const MAX_FIELD: usize = 200;
const MAX_NOTES: usize = 4000;
const NEW_CHAT: &str = "New Chat";

/// Replaces a file at once, so that a dead battery leaves the old one or the new one.
pub fn write_whole(path: &Path, content: &[u8]) -> std::io::Result<()> {
    let fresh = path.with_extension("tmp");
    let mut file = File::create(&fresh)?;
    file.write_all(content)?;
    file.sync_all()?;
    fs::rename(fresh, path)
}

/// Reads a file, or starts empty. A damaged one is put aside, never written over.
fn read_or_new<T: DeserializeOwned + Default>(path: &Path) -> ApiResult<T> {
    let raw = match fs::read(path) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(T::default()),
        Err(error) => return Err(error.into()),
    };
    serde_json::from_slice(&raw).or_else(|_| {
        fs::rename(path, path.with_extension(format!("damaged-{}.json", seconds())))?;
        Ok(T::default())
    })
}

fn seconds() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs())
}

/// The time as the screens read it: ISO 8601 in UTC.
fn now() -> String {
    iso(seconds())
}

/// The date where the user is, for the model, which cannot know it: 2026-12-26. The page says it,
/// because the time here is UTC. A date that cannot be today anywhere is not taken.
pub fn today(said: &str) -> String {
    let day = |seconds| iso(seconds)[..10].to_owned();
    let now = seconds();
    if [now.saturating_sub(86_400), now + 86_400].iter().any(|near| day(*near) == said) { said.to_owned() } else { day(now) }
}

fn iso(seconds: u64) -> String {
    let (days, rest) = (seconds / 86_400, seconds % 86_400);
    // Days to a date: http://howardhinnant.github.io/date_algorithms.html#civil_from_days
    let z = days + 719_468;
    let era = z / 146_097;
    let doe = z % 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + u64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z", rest / 3600, rest / 60 % 60, rest % 60)
}

fn new_id() -> ApiResult<String> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).map_err(|e| ApiError::new("core_error", e.to_string()))?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

// Settings

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Profile {
    pub name: String,
    pub university: String,
    pub major: String,
    pub language: String,
    pub notes: String,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Memory {
    pub enabled: bool,
    pub profile: Profile,
}

impl Default for Memory {
    fn default() -> Self {
        Self { enabled: true, profile: Profile::default() }
    }
}

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Choices {
    /// The answer to the question of versions before 0.4.1, which read only the memory and
    /// how strong the cores are.
    pub specs_allowed: Option<bool>,
    /// May DarLLM also read which chip the phone has, and measure it? See `Choices::allowed`.
    pub device_allowed: Option<bool>,
    /// Bytes that the strong cores read from the memory in a second: the best that was measured.
    pub read_rate: Option<u64>,
    /// The same, but as real answers needed it.
    pub answer_rate: Option<u64>,
    pub main_model: Option<String>,
    pub memory: Memory,
    /// May DarLLM search the web? No until the user says so.
    pub web_search: bool,
    /// The user's own key for it. Other apps cannot read this file.
    pub web_key: String,
}

impl Choices {
    /// May DarLLM read the specs of this phone? None until the user answers. Who only allowed
    /// the older, shorter question is asked again. A no stays a no.
    pub fn allowed(&self) -> Option<bool> {
        self.device_allowed.or(self.specs_allowed.filter(|yes| !yes))
    }

    /// Takes the answer, and forgets what was measured when it is no.
    pub fn allow(&mut self, allowed: Option<bool>) {
        self.device_allowed = allowed;
        self.specs_allowed = allowed;
        if allowed != Some(true) {
            (self.read_rate, self.answer_rate) = (None, None);
        }
    }
}

pub struct Settings {
    path: PathBuf,
    now: Mutex<Choices>,
}

impl Settings {
    pub fn open(data: &Path) -> ApiResult<Self> {
        let path = data.join("settings.json");
        Ok(Self { now: Mutex::new(read_or_new(&path)?), path })
    }

    pub fn get(&self) -> Choices {
        self.now.lock().unwrap().clone()
    }

    pub fn update(&self, change: impl FnOnce(&mut Choices)) -> ApiResult<()> {
        let mut now = self.now.lock().unwrap();
        let mut next = now.clone();
        change(&mut next);
        write_whole(&self.path, &serde_json::to_vec_pretty(&next)?)?;
        *now = next;
        Ok(())
    }

    /// Saves exactly what the user wrote, or refuses it. Nothing is cut silently.
    pub fn save_memory(&self, params: &Value) -> ApiResult<()> {
        let field = |name: &str, limit: usize| {
            let text = params[name].as_str().unwrap_or_default().trim();
            if text.chars().count() > limit {
                return Err(ApiError::new("memory_too_long", format!("{name} is longer than {limit} characters.")));
            }
            Ok(text.to_owned())
        };
        let memory = Memory {
            enabled: params["enabled"].as_bool().unwrap_or(true),
            profile: Profile {
                name: field("name", MAX_FIELD)?,
                university: field("university", MAX_FIELD)?,
                major: field("major", MAX_FIELD)?,
                language: field("language", MAX_FIELD)?,
                notes: field("notes", MAX_NOTES)?,
            },
        };
        self.update(|s| s.memory = memory)
    }

    pub fn size(&self) -> u64 {
        fs::metadata(&self.path).map_or(0, |m| m.len())
    }
}

// Conversations

#[derive(Clone, Serialize, Deserialize)]
struct Message {
    role: String,
    content: String,
    timestamp: String,
    /// It was stopped or reached its limit, so the question is still open.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    cut: bool,
    /// What was searched for on the web, and the pages that were read.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    web: Option<Value>,
}

/// One message of a conversation, for the model.
#[derive(Clone, Debug, PartialEq)]
pub struct Turn {
    pub role: String,
    pub content: String,
    pub cut: bool,
}

#[derive(Clone, Serialize, Deserialize)]
struct Conversation {
    id: String,
    title: String,
    created_at: String,
    updated_at: String,
    messages: Vec<Message>,
}

/// The same layout as Core's conversations.json, so that they can move one day.
#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(default)]
struct Book {
    current_id: Option<String>,
    conversations: Vec<Conversation>,
}

pub struct Conversations {
    path: PathBuf,
    book: Mutex<Book>,
}

fn gone() -> ApiError {
    ApiError::new("not_found", "This conversation does not exist.")
}

impl Conversations {
    pub fn open(data: &Path) -> ApiResult<Self> {
        let path = data.join("conversations.json");
        Ok(Self { book: Mutex::new(read_or_new(&path)?), path })
    }

    fn change<T>(&self, work: impl FnOnce(&mut Book) -> ApiResult<T>) -> ApiResult<T> {
        let mut book = self.book.lock().unwrap();
        let mut next = book.clone();
        let result = work(&mut next)?;
        write_whole(&self.path, &serde_json::to_vec(&next)?)?;
        *book = next;
        Ok(result)
    }

    pub fn create(&self) -> ApiResult<String> {
        let id = new_id()?;
        self.change(|book| {
            // Those that never got a message are not worth keeping.
            book.conversations.retain(|c| !c.messages.is_empty());
            book.current_id = Some(id.clone());
            book.conversations.push(Conversation {
                id: id.clone(),
                title: NEW_CHAT.into(),
                created_at: now(),
                updated_at: now(),
                messages: Vec::new(),
            });
            Ok(id.clone())
        })
    }

    pub fn list(&self) -> Vec<Value> {
        let book = self.book.lock().unwrap();
        book.conversations
            .iter()
            .map(|c| {
                // For the suggestions of the start screen, which only need the subject.
                let mut asked: Vec<String> =
                    c.messages.iter().rev().filter(|m| m.role == "user").take(5).map(|m| m.content.chars().take(200).collect()).collect();
                asked.reverse();
                json!({
                    "id": c.id, "title": c.title, "asked": asked, "updated_at": c.updated_at,
                    "message_count": c.messages.len(), "current": book.current_id.as_ref() == Some(&c.id),
                })
            })
            .collect()
    }

    pub fn get(&self, id: &str) -> ApiResult<Value> {
        let book = self.book.lock().unwrap();
        let found = book.conversations.iter().find(|c| c.id == id).ok_or_else(gone)?;
        Ok(serde_json::to_value(found)?)
    }

    pub fn delete(&self, id: &str) -> ApiResult<()> {
        self.change(|book| {
            let at = book.conversations.iter().position(|c| c.id == id).ok_or_else(gone)?;
            book.conversations.remove(at);
            book.current_id.take_if(|current| current == id);
            Ok(())
        })
    }

    pub fn turns(&self, id: &str) -> ApiResult<Vec<Turn>> {
        let book = self.book.lock().unwrap();
        let found = book.conversations.iter().find(|c| c.id == id).ok_or_else(gone)?;
        Ok(found.messages.iter().map(|m| Turn { role: m.role.clone(), content: m.content.clone(), cut: m.cut }).collect())
    }

    pub fn add(&self, id: &str, role: &str, content: &str, cut: bool) -> ApiResult<()> {
        self.add_with(id, role, content, cut, None)
    }

    pub fn add_with(&self, id: &str, role: &str, content: &str, cut: bool, web: Option<Value>) -> ApiResult<()> {
        self.change(|book| {
            let found = book.conversations.iter_mut().find(|c| c.id == id).ok_or_else(gone)?;
            if role == "user" && found.title == NEW_CHAT {
                found.title = title(content);
            }
            found.updated_at = now();
            found.messages.push(Message { role: role.into(), content: content.into(), timestamp: now(), cut, web });
            book.current_id = Some(id.into());
            Ok(())
        })
    }

    pub fn size(&self) -> u64 {
        fs::metadata(&self.path).map_or(0, |m| m.len())
    }
}

fn title(content: &str) -> String {
    let clean = content.split_whitespace().collect::<Vec<_>>().join(" ");
    if clean.is_empty() {
        return NEW_CHAT.into();
    }
    if clean.chars().count() <= 42 {
        return clean;
    }
    format!("{}...", clean.chars().take(42).collect::<String>().trim_end())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates() {
        assert_eq!(iso(0), "1970-01-01T00:00:00Z");
        assert_eq!(iso(951_782_400), "2000-02-29T00:00:00Z");
        assert_eq!(iso(1_798_110_935), "2026-12-24T11:15:35Z");
    }

    #[test]
    fn conversations_survive_a_restart() {
        let data = tempfile::tempdir().unwrap();
        let store = Conversations::open(data.path()).unwrap();
        let empty = store.create().unwrap();
        let id = store.create().unwrap();
        assert!(store.get(&empty).is_err());
        store.add(&id, "user", "  هلا\n والله ", false).unwrap();
        store.add(&id, "assistant", "أهلين", true).unwrap();
        let again = Conversations::open(data.path()).unwrap();
        assert_eq!(again.get(&id).unwrap()["title"], "هلا والله");
        assert_eq!(again.turns(&id).unwrap()[1], Turn { role: "assistant".into(), content: "أهلين".into(), cut: true });
        assert_eq!(again.list()[0]["message_count"], 2);
        assert_eq!(again.list()[0]["asked"], json!(["  هلا\n والله "]));
        for n in 0..6 {
            store.add(&id, "user", &format!("{n}{}", "س".repeat(300)), false).unwrap();
        }
        let asked = store.list()[0]["asked"].as_array().unwrap().clone();
        assert_eq!((asked.len(), asked[4].as_str().unwrap().chars().count()), (5, 200));
        assert!(asked[0].as_str().unwrap().starts_with('1'));
        assert_eq!(again.add("x", "user", "?", false).unwrap_err().code, "not_found");
        let other = again.create().unwrap();
        again.delete(&id).unwrap();
        assert_eq!(again.delete(&id).unwrap_err().code, "not_found");
        let last = Conversations::open(data.path()).unwrap();
        assert!(last.get(&id).is_err() && last.get(&other).is_ok());
        assert_eq!((last.list().len(), &last.list()[0]["current"]), (1, &json!(true)));
        last.delete(&other).unwrap();
        assert!(last.list().is_empty());
    }

    #[test]
    fn a_damaged_file_is_kept_aside() {
        let data = tempfile::tempdir().unwrap();
        fs::write(data.path().join("conversations.json"), "{\"conversations\": [").unwrap();
        assert!(Conversations::open(data.path()).unwrap().list().is_empty());
        let kept = fs::read_dir(data.path()).unwrap().flatten().any(|f| f.file_name().to_string_lossy().contains("damaged"));
        assert!(kept);
    }

    #[test]
    fn memory_is_saved_whole_or_refused() {
        let data = tempfile::tempdir().unwrap();
        let settings = Settings::open(data.path()).unwrap();
        assert!(settings.get().memory.enabled);
        settings.save_memory(&json!({ "notes": "أدرس علوم حاسب", "enabled": false })).unwrap();
        assert_eq!(settings.save_memory(&json!({ "notes": "ا".repeat(4001) })).unwrap_err().code, "memory_too_long");
        let again = Settings::open(data.path()).unwrap().get();
        assert_eq!(again.memory.profile.notes, "أدرس علوم حاسب");
        assert!(!again.memory.enabled);
        assert_eq!(again.specs_allowed, None);
    }
}
