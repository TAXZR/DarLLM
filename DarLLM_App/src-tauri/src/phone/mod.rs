//! What Core does on the computer, for the phone: there is no Python there.
//!
//! It answers the same methods, with the same shapes, as DarLLM_Core does for the
//! screens (src/core/client.ts), so the screens do not know which one they talk to.
//! Only what a chat needs is here, and a web search: no files, plugins or Agent.

mod catalog;
mod chips;
mod computer;
mod device;
mod downloads;
mod engine;
mod gguf;
mod prompt;
mod repeats;
mod search;
mod store;
mod web;

use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};

use serde_json::{json, Value};
use tokio::sync::{oneshot, OnceCell};

use crate::error::{ApiError, ApiResult};
use catalog::{Model, Shelf};
use computer::Computer;
pub use device::Names;
use device::Power;
use downloads::Downloads;
use engine::Engine;
pub use store::Question;
use store::{Conversations, Settings, Turn};

/// Work that must go on while another app is on the screen.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Work {
    Download,
    Answer,
}

/// Tells Android that work started (true) or ended (false).
pub type OnWork = Arc<dyn Fn(Work, bool) + Send + Sync>;

/// Asks Android what the chip and the graphics are called. Called only after the user agreed.
pub type AskNames = Arc<dyn Fn() -> Names + Send + Sync>;

/// Asks Android whether DarLLM may reach the home network, and the user when it was not asked yet.
/// It answers only once they did.
pub type MayReach = Arc<dyn Fn() -> bool + Send + Sync>;

/// Who answers.
enum Mind {
    Phone { path: PathBuf, threads: usize },
    Computer(Computer),
}

/// Work that is reported as ended however it ends.
struct Working(OnWork, Work);

impl Working {
    fn start(report: &OnWork, work: Work) -> Self {
        report(work, true);
        Self(report.clone(), work)
    }
}

/// Holds a conversation while it gets an answer, however that ends.
struct Answering<'a>(&'a Mutex<Vec<String>>, String);

impl<'a> Answering<'a> {
    fn start(all: &'a Mutex<Vec<String>>, conversation: &str) -> Self {
        all.lock().unwrap().push(conversation.to_owned());
        Self(all, conversation.to_owned())
    }
}

impl Drop for Answering<'_> {
    fn drop(&mut self) {
        let mut all = self.0.lock().unwrap();
        if let Some(at) = all.iter().position(|id| *id == self.1) {
            all.swap_remove(at);
        }
    }
}

impl Drop for Working {
    fn drop(&mut self) {
        (self.0)(self.1, false);
    }
}

pub struct Phone {
    data: PathBuf,
    settings: Settings,
    conversations: Conversations,
    shelf: Shelf,
    downloads: Downloads,
    engine: Engine,
    /// The conversations that get an answer now.
    answering: Mutex<Vec<String>>,
    /// What the last searches brought, so that one of them can be downloaded.
    found: Mutex<Vec<Model>>,
    web: reqwest::Client,
    /// Only for the search service, and where that is.
    searcher: (reqwest::Client, String),
    on_work: OnWork,
    ask_names: AskNames,
    may_reach: MayReach,
    names: OnceLock<Names>,
    /// Set once the processor was measured since the app opened.
    measured: OnceCell<()>,
}

fn text(params: &Value, name: &str) -> String {
    params[name].as_str().unwrap_or_default().to_owned()
}

impl Phone {
    /// `data` belongs to the app alone. `engine` is the folder with the llama.cpp files.
    pub fn new(data: PathBuf, engine: PathBuf, on_work: OnWork, ask_names: AskNames, may_reach: MayReach) -> ApiResult<Self> {
        let web = web_client()?;
        let searcher = (web::client(client_builder())?, web::ADDRESS.to_owned());
        std::fs::create_dir_all(&data)?;
        let shelf = Shelf::new(data.join("models"));
        Ok(Self {
            settings: Settings::open(&data)?,
            conversations: Conversations::open(&data)?,
            downloads: Downloads::new(shelf.clone(), web.clone(), on_work.clone()),
            engine: Engine::new(engine),
            shelf,
            answering: Mutex::default(),
            found: Mutex::default(),
            web,
            searcher,
            on_work,
            ask_names,
            may_reach,
            names: OnceLock::new(),
            measured: OnceCell::new(),
            data,
        })
    }

    pub async fn call(&self, method: &str, params: Value) -> ApiResult<Value> {
        Ok(match method {
            "health" | "refresh_models" => json!({ "ok": true }),
            "engine_status" => {
                let model = self.computer().map(|c| c.shown_with_place()).or_else(|| self.main_model().map(|m| m.name));
                json!({ "state": if model.is_some() { "ready" } else { "no_model" }, "model": model })
            }
            "models" => {
                let computer = self.settings.get().computer;
                let here = self.shelf.installed();
                json!({ "models": computer.iter().map(lent).chain(here.iter().map(|m| self.info(m))).collect::<Vec<_>>() })
            }
            "main_model" => {
                json!({ "model": self.computer().as_ref().map(lent).or_else(|| self.main_model().map(|m| self.info(&m))) })
            }
            "set_main_model" => {
                let id = text(&params, "model_id");
                if id != computer::ID || self.settings.get().computer.is_none() {
                    self.installed(&id)?;
                }
                self.settings.update(|s| s.main_model = Some(id))?;
                json!({ "ok": true })
            }
            "model_list" => {
                self.measure().await?;
                self.model_list()?
            }
            "search_models" => self.search(text(&params, "text").trim()).await?,
            "model_job" => json!({ "job": self.downloads.job() }),
            "allow_device_specs" => {
                let allowed = params["allowed"].as_bool();
                self.settings.update(|s| s.allow(allowed))?;
                json!({ "ok": true })
            }
            "download_model" => {
                self.downloads.start(self.offered(&text(&params, "model_id"))?)?;
                json!({ "ok": true })
            }
            "pause_download" => {
                self.downloads.pause().await;
                json!({ "ok": true })
            }
            "discard_download" => {
                self.downloads.discard(&self.offered(&text(&params, "model_id"))?).await?;
                json!({ "ok": true })
            }
            "remove_model_file" => {
                let model = self.installed(&text(&params, "model_id"))?;
                self.engine.unload(&self.shelf.path(&model)).await?;
                self.shelf.remove(&model)?;
                json!({ "ok": true })
            }
            "memory" => json!({ "memory": self.settings.get().memory }),
            "save_memory" => {
                self.settings.save_memory(&params)?;
                json!({ "ok": true })
            }
            "web_search" => self.web_status(),
            "set_web_search" => {
                let key = params["key"].as_str().map(str::to_owned);
                let plain = |c: char| c.is_ascii_alphanumeric() || "._-".contains(c);
                if key.as_ref().is_some_and(|key| key.len() > 200 || !key.chars().all(plain)) {
                    return Err(ApiError::new("invalid_request", "The web search key is not valid."));
                }
                self.settings.update(|s| {
                    s.web_search = params["enabled"].as_bool().unwrap_or(s.web_search);
                    s.web_key = key.unwrap_or(std::mem::take(&mut s.web_key));
                })?;
                self.web_status()
            }
            "storage" => json!({ "storage": {
                "data_bytes": self.settings.size() + self.conversations.size(),
                "disk_free_bytes": device::disk_free(&self.data),
            }}),
            "new_chat" => json!({ "conversation_id": self.conversations.create()? }),
            "conversations" => json!({ "conversations": self.conversations.list() }),
            "current_chat" => json!({ "conversation": self.conversations.get(&text(&params, "conversation_id"))? }),
            "delete_chat" | "rename_chat" | "show_version" => {
                let id = text(&params, "conversation_id");
                // Held until it is done, so that no answer starts in between.
                let answering = self.answering.lock().unwrap();
                if answering.contains(&id) {
                    return Err(ApiError::new("chat_busy", "This conversation is getting an answer now."));
                }
                match method {
                    "delete_chat" => self.conversations.delete(&id)?,
                    "rename_chat" => self.conversations.rename(&id, &text(&params, "title"))?,
                    _ => {
                        let version = params["version"].as_u64().unwrap_or(u64::MAX) as usize;
                        self.conversations.show_version(&id, &serde_json::from_value(params)?, version)?;
                    }
                }
                json!({ "ok": true })
            }
            _ => return Err(ApiError::new("forbidden", format!("{method} is not available on the phone."))),
        })
    }

    /// Answers one message. `send` gets the same lines that Core streams. `today` is the date where the user is.
    /// With `replaces` the message is an edited one, and takes the place of an earlier question.
    pub async fn answer(
        &self,
        conversation: &str,
        message: &str,
        today: &str,
        replaces: Option<Question>,
        send: impl Fn(Value),
        stopped: oneshot::Receiver<()>,
    ) -> ApiResult<()> {
        let lender = self.computer();
        let remote = lender.is_some();
        let model = if remote { None } else { self.main_model() };
        if !remote && model.is_none() {
            return Err(ApiError::new("no_model", "There is no model on this phone."));
        }
        let _answering = Answering::start(&self.answering, conversation);
        let mut history = self.conversations.turns(conversation)?;
        if let Some(asked) = &replaces {
            history.truncate(self.conversations.before(conversation, asked)?);
        }
        let hint = repeats::hint(message, &history);
        let content = message.trim().to_owned() + &hint.note;
        history.push(Turn { role: "user".into(), content, cut: false });
        let memory = self.settings.get().memory;
        let mut system = match &model {
            Some(model) => prompt::system(&prompt::about(model, self.shelf.parameters(model)), &memory),
            None => prompt::on_the_computer(&memory),
        };
        let room = lender.as_ref().map_or(prompt::ROOM, Computer::room);
        if !["question", "still"].contains(&hint.kind) {
            system += prompt::own_name(message); // Otherwise it is above, and it would only be told again.
        }
        // The computer's model has room of its own, so it is not the phone's that is too small.
        let told = |error: ApiError| match error.code.as_str() {
            "prompt_too_long" if remote => ApiError::new("computer_too_long", error.message),
            _ => error,
        };
        // Refused before it is stored when it can never fit.
        let mut messages = prompt::fit(&system, &history, room).map_err(told)?;
        self.conversations.ask(conversation, message.trim(), replaces.as_ref())?;

        let _working = Working::start(&self.on_work, Work::Answer);
        let answer = Mutex::new(String::new());
        let web = Mutex::new(None);
        let threads = device::threads(self.settings.get().specs_allowed == Some(true));
        let work = async {
            let mind = match (&model, lender) {
                (Some(model), _) => Mind::Phone { path: self.shelf.path(model), threads },
                (None, lender) => Mind::Computer(lender.expect("one of them answers")),
            };
            match &mind {
                Mind::Phone { path, .. } if !self.engine.is_loaded(path).await => {
                    send(json!({ "progress": { "stage": "load", "done": 0, "total": 0 } }));
                }
                Mind::Computer(_) => self.reach().await?,
                Mind::Phone { .. } => {}
            }
            if let Some(found) = self.look(&mind, room, message, today, &system, &history, &send).await? {
                send(json!({ "progress": { "stage": "web_done", "done": 0, "total": 0, "web": found.record } }));
                history.last_mut().expect("the question is in it").content += &found.note;
                messages = prompt::fit(&system, &history, room)?;
                *web.lock().unwrap() = Some(found.record);
            }
            let on_text = |part: &str| {
                answer.lock().unwrap().push_str(part);
                send(json!({ "chunk": part }));
            };
            match self.think(&mind, messages, &hint.sampling, &send, on_text).await {
                // Our count of tokens is an estimate, and the engine has the last word.
                Err(error) if error.code == "prompt_too_long" => {
                    let shorter = prompt::fit(&system, &history, room / 2)?;
                    self.think(&mind, shorter, &hint.sampling, &send, on_text).await
                }
                other => other,
            }
        };
        // Dropping `work` closes the connection, and the engine stops with it.
        let result = tokio::select! {
            done = work => Some(done),
            _ = stopped => None,
        };
        let answer = answer.into_inner().unwrap();
        if !answer.trim().is_empty() {
            let whole = matches!(result, Some(Ok(false)));
            self.conversations.add_with(conversation, "assistant", &answer, !whole, web.into_inner().unwrap())?;
        }
        if let Some(model) = &model {
            self.learn_speed(model)?;
        }
        if let Some(result) = result {
            send(json!({ "done": true, "cut": result.map_err(told)? }));
        }
        Ok(())
    }

    /// Asks whoever answers. Returns whether the answer was cut at its length limit.
    async fn think(&self, mind: &Mind, messages: Vec<Value>, sampling: &Value, send: &impl Fn(Value), on_text: impl Fn(&str)) -> ApiResult<bool> {
        match mind {
            Mind::Phone { path, threads } => self.engine.answer(path, *threads, messages, sampling, on_text).await,
            Mind::Computer(computer) => {
                let mut now = computer.clone();
                let result = now.answer(&messages, sampling, send, on_text).await;
                self.remember(computer, now)?;
                result
            }
        }
    }

    /// Keeps where the computer was found and which model it has, unless it was paired again or forgotten meanwhile.
    fn remember(&self, before: &Computer, now: Computer) -> ApiResult<()> {
        if *before == now {
            return Ok(());
        }
        self.settings.update(|s| {
            if s.computer.as_ref().is_some_and(|kept| kept.same_pairing(&now)) {
                s.computer = Some(now);
            }
        })
    }

    async fn reach(&self) -> ApiResult<()> {
        let ask = self.may_reach.clone();
        if tokio::task::spawn_blocking(move || ask()).await.unwrap_or(false) {
            return Ok(());
        }
        Err(ApiError::new("computer_permission", "Android does not let DarLLM reach the home network."))
    }

    /// The paired computer, for the page. With `look` it is asked which model it has now.
    pub async fn computer_status(&self, look: bool) -> ApiResult<Value> {
        let mut problem = None;
        if let (true, Some(before)) = (look, self.settings.get().computer) {
            let mut now = before.clone();
            let result = match self.reach().await {
                Ok(()) => now.look().await,
                Err(error) => Err(error),
            };
            self.remember(&before, now)?;
            problem = result.err();
        }
        let computer = self.settings.get().computer;
        Ok(json!({
            "computer": computer.map(|c| json!({ "name": c.name, "model": c.model })),
            "problem": problem,
        }))
    }

    /// Whose code was photographed, so that the user can say whether it is theirs. A code can come from anyone,
    /// and the computer behind it would read what they write.
    pub async fn computer_name(&self, code: &str) -> ApiResult<String> {
        self.reach().await?;
        computer::name(code).await
    }

    /// Pairs with the computer whose code was photographed, and lets it answer from now on.
    pub async fn pair_computer(&self, code: &str, phone: &str) -> ApiResult<Value> {
        self.reach().await?;
        let computer = computer::pair(code, phone, self.settings.get().computer.as_ref()).await?;
        self.settings.update(|s| {
            s.computer = Some(computer);
            s.main_model = Some(computer::ID.into());
        })?;
        self.computer_status(false).await
    }

    /// Forgets it here first, so that it also works while the computer is off.
    pub async fn forget_computer(&self) -> ApiResult<Value> {
        let Some(mut computer) = self.settings.get().computer else { return self.computer_status(false).await };
        self.settings.update(|s| {
            s.computer = None;
            s.main_model.take_if(|id| id == computer::ID);
        })?;
        let _ = computer.leave().await;
        self.computer_status(false).await
    }

    fn web_status(&self) -> Value {
        let choices = self.settings.get();
        json!({ "web": { "enabled": choices.web_search, "has_key": !choices.web_key.is_empty() } })
    }

    /// Searches the web for the last message of `history`, when the user lets it and the message needs it.
    #[allow(clippy::too_many_arguments)]
    async fn look(
        &self,
        mind: &Mind,
        room: usize,
        message: &str,
        today: &str,
        system: &str,
        history: &[Turn],
        send: &impl Fn(Value),
    ) -> ApiResult<Option<web::Found>> {
        let choices = self.settings.get();
        let wish = web::wish(message);
        if !choices.web_search || wish == web::Wish::No || !prompt::own_name(message).is_empty() {
            return Ok(None);
        }
        let (question, before) = history.split_last().expect("the question is in it");
        // Beside a very long memory the pages would not fit, and the message itself matters more.
        if prompt::tokens(system) + prompt::tokens(&question.content) + web::NOTE_ROOM > room {
            return Ok(None);
        }
        send(json!({ "progress": { "stage": "web_plan", "done": 0, "total": 0 } }));
        let today = store::today(today);
        // An answer may repeat what the memory says, and that must not end up in a query.
        let private = !prompt::facts(&choices.memory).is_empty();
        let earlier: Vec<&str> =
            before.iter().filter(|turn| turn.role == "user" || !private).map(|turn| turn.content.as_str()).collect();
        let said = Mutex::new(String::new());
        let brief = json!({ "max_tokens": 80, "temperature": 0.1 });
        let asked = web::plan(message, &earlier, &today);
        self.think(mind, asked, &brief, send, |part| said.lock().unwrap().push_str(part)).await?;
        let queries = web::read_queries(&said.into_inner().unwrap());
        if queries.is_empty() && wish != web::Wish::Yes {
            return Ok(None);
        }
        let (client, address) = &self.searcher;
        Ok(Some(web::look(client, address, &choices.web_key, message, queries, &today, send).await))
    }

    /// Ends the engine. Without this it would stay in memory after the window.
    pub fn close(&self) {
        self.engine.close();
    }

    // Models

    fn installed(&self, id: &str) -> ApiResult<Model> {
        self.shelf
            .installed()
            .into_iter()
            .find(|m| m.model_id() == id)
            .ok_or_else(|| ApiError::new("not_found", "This model is not on the phone any more."))
    }

    /// The paired computer, when the user wants its model to answer.
    fn computer(&self) -> Option<Computer> {
        let choices = self.settings.get();
        choices.computer.filter(|_| choices.main_model.as_deref() == Some(computer::ID))
    }

    /// The one the user chose, or any that is here when that one is gone.
    fn main_model(&self) -> Option<Model> {
        let mut installed = self.shelf.installed();
        let chosen = self.settings.get().main_model;
        let index = installed.iter().position(|m| Some(m.model_id()) == chosen).unwrap_or(0);
        (index < installed.len()).then(|| installed.swap_remove(index))
    }

    fn info(&self, model: &Model) -> Value {
        json!({
            "id": model.model_id(),
            "name": model.name,
            "provider": "llama-cpp",
            "source": "models-folder",
            "capabilities": ["chat"],
            "metadata": { "installed_size_gb": model.size as f64 / 1e9 },
        })
    }

    fn offered(&self, id: &str) -> ApiResult<Model> {
        catalog::tested()
            .into_iter()
            .chain(self.shelf.known())
            .chain(self.found.lock().unwrap().iter().cloned())
            .find(|m| m.id == id)
            .ok_or_else(|| ApiError::new("not_found", "This model is not on the list."))
    }

    /// What the phone can do, once the user allowed reading it.
    fn power(&self) -> Option<Power> {
        let choices = self.settings.get();
        let ram = choices.allowed().filter(|yes| *yes).and_then(|_| device::ram())?;
        let rate = device::rate(choices.answer_rate, choices.read_rate, device::threads(true), device::multiplies_fast());
        Some(Power { ram, rate })
    }

    /// Measures the processor once after each start of the app, and keeps the best: a phone that
    /// is hot, busy or saving its battery looks slower than it is, and never faster.
    async fn measure(&self) -> ApiResult<()> {
        let choices = self.settings.get();
        let busy = !self.answering.lock().unwrap().is_empty();
        if choices.allowed() != Some(true) || choices.answer_rate.is_some() || busy {
            return Ok(());
        }
        let measure = || async {
            let found = tokio::task::spawn_blocking(|| device::read_rate(device::threads(true))).await.ok().flatten();
            self.settings.update(|s| {
                // The user may have taken the permission back meanwhile.
                if s.allowed() == Some(true) {
                    s.read_rate = s.read_rate.max(found);
                }
            })
        };
        self.measured.get_or_try_init(measure).await.map(|_| ())
    }

    /// A real answer says more than the measurement.
    fn learn_speed(&self, model: &Model) -> ApiResult<()> {
        let Some(words) = self.engine.take_speed() else { return Ok(()) };
        let rate = Some((words * model.active as f64) as u64);
        let choices = self.settings.get();
        // With a small model other work takes a good part of the time.
        if choices.allowed() == Some(true) && model.active >= device::TELLING && rate > choices.answer_rate {
            self.settings.update(|s| s.answer_rate = rate)?;
        }
        Ok(())
    }

    fn item(&self, model: &Model, phone: Option<Power>) -> Value {
        let done = self.shelf.downloaded(model);
        json!({
            "id": model.id, "name": model.name, "maker": model.maker, "about": model.about,
            "license": model.license, "license_url": model.license_url, "size": model.size,
            "vision": false, "best": false, "tested": false,
            "fast": phone.and_then(|phone| catalog::fit(model, phone)),
            "done": done,
            "model_id": self.shelf.is_installed(model).then(|| model.model_id()),
        })
    }

    fn model_list(&self) -> ApiResult<Value> {
        let phone = self.power();
        let tested = catalog::tested();
        let best = phone.and_then(|phone| catalog::best(&tested, phone));
        let begun = self.shelf.known().into_iter().filter(|m| !self.shelf.is_installed(m) && !tested.iter().any(|t| t.id == m.id));
        let all: Vec<(Model, bool)> =
            tested.iter().cloned().map(|m| (m, true)).chain(begun.map(|m| (m, false))).collect();
        let mut too_big = 0;
        let mut items = Vec::new();
        for (model, is_tested) in &all {
            // One that is here already stays on the list, whatever its size.
            if phone.is_some_and(|phone| catalog::fit(model, phone).is_none()) && self.shelf.downloaded(model) == 0 {
                too_big += 1;
                continue;
            }
            let mut item = self.item(model, phone);
            item["tested"] = json!(is_tested);
            item["best"] = json!(best.as_ref() == Some(&model.id));
            items.push(item);
        }
        items.sort_by_key(|item| item["best"] != json!(true));
        let choices = self.settings.get();
        Ok(json!({
            "allowed": choices.allowed(),
            "device": phone.map(|phone| {
                let names = self.names.get_or_init(|| (self.ask_names)());
                json!({
                    "ram": phone.ram, "chip": names.chip, "gpu": names.gpu, "gpu_memory": 0,
                    "measured": choices.answer_rate.or(choices.read_rate).is_some(),
                })
            }),
            "disk_free": device::disk_free(&self.data),
            "too_big": too_big,
            "models": items,
            "job": self.downloads.job(),
        }))
    }

    async fn search(&self, words: &str) -> ApiResult<Value> {
        let phone = self.power();
        let known = if words.is_empty() { catalog::tested() } else { Vec::new() };
        let models = search::find(&self.web, search::SITE, words, &known, phone, self.engine.library()).await?;
        let mut items: Vec<Value> = models.iter().map(|m| self.item(m, phone)).collect();
        if words.is_empty() {
            items.sort_by_key(|item| item["fast"] == json!(false));
        }
        let mut found = self.found.lock().unwrap();
        found.retain(|old| !models.iter().any(|new| new.id == old.id));
        found.extend(models);
        Ok(json!({ "models": items }))
    }
}

/// The computer's model as the list of models shows it.
fn lent(computer: &Computer) -> Value {
    json!({
        "id": computer::ID,
        "name": computer.shown(),
        "provider": "computer",
        "source": computer.name,
        "capabilities": ["chat"],
    })
}

fn web_client() -> ApiResult<reqwest::Client> {
    Ok(client_builder().build()?)
}

fn client_builder() -> reqwest::ClientBuilder {
    let builder = reqwest::Client::builder()
        .user_agent("DarLLM")
        .https_only(!cfg!(test)) // Also refuses a redirect to an address without https.
        .connect_timeout(std::time::Duration::from_secs(20))
        .read_timeout(std::time::Duration::from_secs(30));
    #[cfg(test)]
    let builder = tests::trust_test_proxy(builder);
    builder
}

#[cfg(test)]
mod tests;
#[cfg(test)]
pub use tests::trust_test_proxy;
