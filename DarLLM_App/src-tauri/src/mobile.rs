//! The phone's shell: the same commands as on the computer, answered by `phone`.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};

use serde_json::{json, Value};
use tauri::ipc::Channel;
use tauri::plugin::{Builder, PluginHandle, TauriPlugin};
use tauri::{AppHandle, Manager, RunEvent, State, WebviewWindowBuilder, Wry};
use tokio::sync::oneshot;

use crate::error::{ApiError, ApiResult};
use crate::kept::{self, Kept};
use crate::phone::{Names, Phone, Question, Work};
use crate::reports::{self, Reports};
use crate::updates::{self, Updates};

/// The part that only Android can do: gen/android/app/src/main/java/io/github/taxzr/darllm/PhonePlugin.kt.
struct Android(PluginHandle<Wry>);

impl Android {
    fn run(&self, command: &str, payload: Value) -> ApiResult<Value> {
        self.0.run_mobile_plugin(command, payload).map_err(|e| ApiError::new("core_error", e.to_string()))
    }
}

struct Shell {
    app: AppHandle,
    phone: OnceLock<Phone>,
    opening: Mutex<()>,
    streams: Mutex<HashMap<u32, oneshot::Sender<()>>>,
}

impl Shell {
    /// Opens it the first time. If that fails the page can show why, and the next call tries again.
    fn phone(&self) -> ApiResult<&Phone> {
        let _one = self.opening.lock().unwrap_or_else(|broken| broken.into_inner());
        if self.phone.get().is_none() {
            let _ = self.phone.set(open(&self.app, &self.app.state::<Android>())?);
        }
        Ok(self.phone.get().expect("it was just opened"))
    }
}

#[tauri::command]
async fn core_start(shell: State<'_, Shell>) -> ApiResult<()> {
    shell.phone().map(|_| ())
}

#[tauri::command]
async fn core_call(shell: State<'_, Shell>, method: String, params: Value) -> ApiResult<Value> {
    shell.phone()?.call(&method, params).await
}

#[tauri::command]
async fn chat_stream(
    shell: State<'_, Shell>,
    id: u32,
    conversation_id: String,
    message: String,
    today: String,
    edit: Option<Question>,
    channel: Channel<String>,
) -> ApiResult<()> {
    let (stop, stopped) = oneshot::channel();
    shell.streams.lock().unwrap().insert(id, stop);
    let send = |line: Value| drop(channel.send(line.to_string()));
    let result = match shell.phone() {
        Ok(phone) => phone.answer(&conversation_id, &message, &today, edit, send, stopped).await,
        Err(error) => Err(error),
    };
    shell.streams.lock().unwrap().remove(&id);
    result
}

#[tauri::command]
fn chat_stop(shell: State<'_, Shell>, id: u32) {
    if let Some(stop) = shell.streams.lock().unwrap().remove(&id) {
        let _ = stop.send(());
    }
}

#[tauri::command]
async fn computer_status(shell: State<'_, Shell>, look: bool) -> ApiResult<Value> {
    shell.phone()?.computer_status(look).await
}

/// `code` is what the photo of the computer's screen said. Nothing is paired yet.
#[tauri::command]
async fn computer_name(shell: State<'_, Shell>, code: String) -> ApiResult<String> {
    shell.phone()?.computer_name(&code).await
}

#[tauri::command]
async fn computer_pair(app: AppHandle, shell: State<'_, Shell>, code: String) -> ApiResult<Value> {
    let name = app.state::<Android>().run("deviceName", json!({}))?;
    shell.phone()?.pair_computer(&code, name["name"].as_str().unwrap_or_default()).await
}

#[tauri::command]
async fn computer_forget(shell: State<'_, Shell>) -> ApiResult<Value> {
    shell.phone()?.forget_computer().await
}

/// Colours the bars of Android around the page like the page itself.
#[tauri::command]
async fn set_bars(app: AppHandle, dark: bool, sheet: String) -> ApiResult<()> {
    app.state::<Android>().run("bars", json!({ "dark": dark, "sheet": sheet })).map(|_| ())
}

/// The colour of the app's icon.
#[tauri::command]
async fn app_icon(app: AppHandle) -> ApiResult<Value> {
    app.state::<Android>().run("icon", json!({})).map(|mut answer| answer["colour"].take())
}

/// Android shows the new icon from the next start, so the app starts again.
#[tauri::command]
async fn restart_with_icon(app: AppHandle, shell: State<'_, Shell>, colour: String, kept: Kept) -> ApiResult<()> {
    kept::keep(&data_dir(&app)?, &kept)?;
    // The engine is a program of its own, and would be left behind.
    if let Some(phone) = shell.phone.get() {
        phone.close();
    }
    app.state::<Android>().run("restartWithIcon", json!({ "colour": colour })).map(|_| ())
}

/// Android asks the user itself, and accepts only an app with the same signing key. Then it closes this one.
#[tauri::command]
async fn update_install(app: AppHandle, updates: State<'_, Updates>) -> ApiResult<()> {
    let (_file, path) = updates.ready()?;
    app.state::<Android>().run("install", json!({ "path": path })).map(|_| ())
}

fn data_dir(app: &AppHandle) -> ApiResult<PathBuf> {
    app.path().app_data_dir().map_err(|e| ApiError::new("file_failed", e.to_string()))
}

fn open(app: &AppHandle, android: &Android) -> ApiResult<Phone> {
    let data = data_dir(app)?;
    let engine = android.run("engineFolder", json!({}))?;
    let shell = app.clone();
    let shell_app = app.clone();
    let ask_names = move || {
        // Without the names the list is the same: they are only shown.
        let said = shell.state::<Android>().run("chip", json!({})).unwrap_or_default();
        let text = |name: &str| said[name].as_str().unwrap_or_default().to_owned();
        Names::new(&text("maker"), &text("model"), &text("gpu"))
    };
    let app = app.clone();
    let on_work = move |work: Work, on: bool| {
        let kind = match work {
            Work::Download => "download",
            Work::Answer => "answer",
        };
        // Without it the work still goes on while the app is open, so this is not a failure.
        let _ = app.state::<Android>().run("work", json!({ "kind": kind, "on": on }));
    };
    let reached = shell_app;
    let may_reach = move || {
        let said = reached.state::<Android>().run("homeNetwork", json!({}));
        said.is_ok_and(|said| said["allowed"] == true)
    };
    Phone::new(data, engine["path"].as_str().unwrap_or_default().into(), Arc::new(on_work), Arc::new(ask_names), Arc::new(may_reach))
}

fn plugin() -> TauriPlugin<Wry> {
    Builder::new("phone")
        .setup(|app, api| {
            let android = Android(api.register_android_plugin("io.github.taxzr.darllm", "PhonePlugin")?);
            app.manage(android);
            app.manage(Shell {
                app: app.clone(),
                phone: OnceLock::new(),
                opening: Mutex::default(),
                streams: Mutex::default(),
            });
            Ok(())
        })
        .build()
}

#[tauri::mobile_entry_point]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(plugin())
        // tauri.conf.json leaves the window to the code, because the desktop makes its own.
        .setup(|app| {
            let folder = app.path().app_cache_dir().ok().map(|cache| cache.join("updates"));
            app.manage(Updates::new(folder, &app.package_info().version.to_string()));
            app.manage(Reports::new(&app.package_info().version.to_string()));
            let mut window = WebviewWindowBuilder::from_config(app, &app.config().app.windows[0])?;
            if let Some(script) = data_dir(app.handle()).ok().as_deref().and_then(kept::give_back) {
                window = window.initialization_script(script);
            }
            window.build()?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            core_start,
            core_call,
            chat_stream,
            chat_stop,
            computer_status,
            computer_name,
            computer_pair,
            computer_forget,
            set_bars,
            app_icon,
            restart_with_icon,
            updates::update_status,
            updates::update_check,
            updates::update_download,
            updates::update_stop,
            update_install,
            reports::report_status,
            reports::report_send
        ])
        .build(tauri::generate_context!())
        .expect("DarLLM could not start its window")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                if let Some(phone) = app.state::<Shell>().phone.get() {
                    phone.close();
                }
            }
        });
}
