//! The desktop shell: starts Core, keeps its address and token out of the page,
//! and forwards the few requests the screens are allowed to make.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use futures_util::StreamExt;
use serde_json::{json, Value};
use tauri::ipc::Channel;
use tauri::{Emitter, Manager, RunEvent, State, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_dialog::DialogExt;
use tokio::sync::oneshot;

use crate::attachments::{Attachment, Staging};
use crate::core_process::CoreProcess;
use crate::error::{ApiError, ApiResult};
use crate::kept::{self, Kept};
use crate::lending::{self, Lending};
#[cfg(windows)]
use crate::window_place::WindowPlace;
use crate::reports::{self, Reports};
use crate::updates::{self, Updates};
use crate::{app_icon, profile, take_lines};

/// Core offers more than this; the page gets only what its screens use.
const ALLOWED_METHODS: [&str; 41] = [
    "health",
    "engine_status",
    "engine_placement",
    "model_weight",
    "retry_card",
    "main_model",
    "refresh_models",
    "models",
    "set_main_model",
    "model_list",
    "search_models",
    "model_job",
    "allow_device_specs",
    "download_model",
    "pause_download",
    "discard_download",
    "remove_model_file",
    "media_status",
    "media_list",
    "download_media",
    "pause_media",
    "discard_media",
    "remove_media",
    "choose_media",
    "speak",
    "keep_picture",
    "plugins",
    "plugin_action",
    "memory",
    "save_memory",
    "web_search",
    "set_web_search",
    "reload_base_prompt",
    "storage",
    "attachment_preview",
    "new_chat",
    "conversations",
    "current_chat",
    "delete_chat",
    "rename_chat",
    "show_version",
];

fn allowed(method: &str) -> ApiResult<()> {
    if ALLOWED_METHODS.contains(&method) {
        return Ok(());
    }
    Err(ApiError::new("forbidden", format!("{method} is not available to this window.")))
}

struct Shell {
    core: CoreProcess,
    staging: Staging,
    streams: Mutex<HashMap<u32, oneshot::Sender<()>>>,
}

#[tauri::command]
async fn core_start(shell: State<'_, Shell>) -> ApiResult<()> {
    // The user may have put back what was missing.
    if let Some(profile) = shell.core.look_again(profile::Profile::locate) {
        shell.staging.place(profile.attachments_dir());
    }
    shell.core.ensure_running().await
}

#[tauri::command]
async fn core_call(shell: State<'_, Shell>, method: String, params: Value) -> ApiResult<Value> {
    allowed(&method)?;
    let reply = shell.core.request(&method, params).await?;
    Ok(reply.json().await?)
}

/// What Core's `chat_stream` reads. Each part must arrive: Core has a default for what is missing.
fn chat_request(conversation: &str, message: &str, attachments: &[String], confirmed: &[String], mode: &str, steps: Option<Value>, edit: Option<Value>) -> Value {
    json!({
        "conversation_id": conversation,
        "message": message,
        "attachments": attachments,
        "confirmation_ids": confirmed,
        "mode": mode,
        "steps": steps,
        "edit": edit,
    })
}

#[tauri::command]
#[allow(clippy::too_many_arguments)] // The page names each of them.
async fn chat_stream(
    shell: State<'_, Shell>,
    id: u32,
    conversation_id: String,
    message: String,
    attachments: Vec<String>,
    confirmed: Vec<String>,
    mode: String,
    steps: Option<Value>,
    edit: Option<Value>,
    channel: Channel<String>,
) -> ApiResult<()> {
    let (stop, mut stopped) = oneshot::channel();
    shell.streams.lock().unwrap().insert(id, stop);
    let files: Vec<PathBuf> = attachments.iter().map(PathBuf::from).collect();
    shell.staging.sending(&files, true);
    let work = async {
        let params = chat_request(&conversation_id, &message, &attachments, &confirmed, &mode, steps, edit);
        let mut body = shell.core.request("chat_stream", params).await?.bytes_stream();
        let mut pending = Vec::new();
        while let Some(part) = body.next().await {
            pending.extend_from_slice(&part?);
            for line in take_lines(&mut pending) {
                let _ = channel.send(line);
            }
        }
        Ok(())
    };
    // Dropping `work` closes the connection, which is how Core learns to stop.
    let result = tokio::select! {
        done = work => done,
        _ = &mut stopped => Ok(()),
    };
    shell.streams.lock().unwrap().remove(&id);
    shell.staging.sending(&files, false);
    result
}

#[tauri::command]
fn chat_stop(shell: State<'_, Shell>, id: u32) {
    if let Some(stop) = shell.streams.lock().unwrap().remove(&id) {
        let _ = stop.send(());
    }
}

async fn pick_files(app: &tauri::AppHandle, only: Option<(&str, &[&str])>) -> Vec<PathBuf> {
    let (send, receive) = oneshot::channel();
    let mut dialog = app.dialog().file();
    if let Some((name, extensions)) = only {
        dialog = dialog.add_filter(name, extensions);
    }
    if let Some(window) = app.get_webview_window("main") {
        dialog = dialog.set_parent(&window);
    }
    dialog.pick_files(move |files| {
        let _ = send.send(files);
    });
    let files = receive.await.ok().flatten().unwrap_or_default();
    files.into_iter().filter_map(|f| f.into_path().ok()).collect()
}

/// The page never names a file: the user picks it in a system dialog.
#[tauri::command]
async fn pick_attachments(app: tauri::AppHandle) -> ApiResult<Vec<Attachment>> {
    let files = pick_files(&app, None).await;
    add_files(app, files).await
}

/// A video takes seconds to copy, and the window must not wait for it.
async fn add_files(app: tauri::AppHandle, files: Vec<PathBuf>) -> ApiResult<Vec<Attachment>> {
    tauri::async_runtime::spawn_blocking(move || app.state::<Shell>().staging.add(&files))
        .await
        .map_err(|e| ApiError::new("file_failed", e.to_string()))?
}

/// Puts a copy where the user says, in a system dialog. The page only names a file that the chat brought.
#[tauri::command]
async fn save_attachment(app: tauri::AppHandle, shell: State<'_, Shell>, path: PathBuf) -> ApiResult<bool> {
    let path = shell.staging.openable(&path)?;
    let (send, receive) = oneshot::channel();
    let mut dialog = app.dialog().file().set_file_name(path.file_name().unwrap_or_default().to_string_lossy());
    if let Some(kind) = path.extension().and_then(|kind| kind.to_str()) {
        dialog = dialog.add_filter(kind.to_uppercase(), &[kind]);
    }
    if let Some(window) = app.get_webview_window("main") {
        dialog = dialog.set_parent(&window);
    }
    dialog.save_file(move |target| {
        let _ = send.send(target);
    });
    let Some(target) = receive.await.ok().flatten().and_then(|target| target.into_path().ok()) else {
        return Ok(false);
    };
    tauri::async_runtime::spawn_blocking(move || crate::attachments::copy_to(&path, &target))
        .await
        .map_err(|e| ApiError::new("file_failed", e.to_string()))??;
    Ok(true)
}

#[tauri::command]
fn discard_attachments(shell: State<'_, Shell>, paths: Vec<PathBuf>) {
    shell.staging.discard(&paths);
}

#[tauri::command]
fn keep_attachments(shell: State<'_, Shell>, paths: Vec<PathBuf>) {
    shell.staging.keep(&paths);
}

#[tauri::command]
fn open_attachment(shell: State<'_, Shell>, path: PathBuf) -> ApiResult<()> {
    let path = shell.staging.openable(&path)?;
    tauri_plugin_opener::open_path(path, None::<&str>).map_err(|e| ApiError::new("open_failed", e.to_string()))
}

/// The page never names the file here either. Answers whether the user chose anything.
#[tauri::command]
async fn add_model_files(app: tauri::AppHandle, shell: State<'_, Shell>) -> ApiResult<bool> {
    let paths = pick_files(&app, Some(("GGUF", &["gguf"]))).await;
    if paths.is_empty() {
        return Ok(false);
    }
    shell.core.request("add_model_files", json!({ "paths": paths })).await?;
    Ok(true)
}

/// The page asks for a place by name, so it cannot open any other path.
#[tauri::command]
async fn open_place(shell: State<'_, Shell>, place: String) -> ApiResult<()> {
    let failed = |e: tauri_plugin_opener::Error| ApiError::new("open_failed", e.to_string());
    match place.as_str() {
        "prompt" => {
            let reply: Value = shell.core.request("prompt_path", json!({})).await?.json().await?;
            let path = reply["path"].as_str().unwrap_or_default();
            // Windows has no default program for .md files.
            let program = cfg!(windows).then_some("notepad.exe");
            tauri_plugin_opener::open_path(path, program).map_err(failed)
        }
        "models" => {
            let reply: Value = shell.core.request("models_path", json!({})).await?.json().await?;
            tauri_plugin_opener::open_path(reply["path"].as_str().unwrap_or_default(), None::<&str>).map_err(failed)
        }
        "data" => tauri_plugin_opener::open_path(shell.core.data_dir()?, None::<&str>).map_err(failed),
        _ => Err(ApiError::new("forbidden", format!("{place} is not a known place."))),
    }
}

/// The colour of the app's icon. Nothing where it cannot change.
#[tauri::command]
fn app_icon(shell: State<'_, Shell>) -> ApiResult<Option<&'static str>> {
    if !cfg!(windows) {
        return Ok(None);
    }
    Ok(Some(app_icon::current(&shell.core.data_dir()?)))
}

/// The new icon shows from the next start, so the app starts again.
#[tauri::command]
fn restart_with_icon(app: tauri::AppHandle, shell: State<'_, Shell>, lending: State<'_, Arc<Lending>>, colour: String, kept: Kept) -> ApiResult<()> {
    lending.check_idle()?;
    let data = shell.core.data_dir()?;
    app_icon::choose(&data, &colour)?;
    kept::keep(&data, &kept)?;
    save_place(&app)?;
    app.request_restart();
    Ok(())
}

/// Ending the app from here does not close the window first.
fn save_place(_app: &tauri::AppHandle) -> ApiResult<()> {
    #[cfg(windows)]
    if let Some(window) = _app.get_webview_window("main") {
        _app.state::<WindowPlace>().save(window.hwnd().map_err(|e| ApiError::new("window_failed", e.to_string()))?);
    }
    Ok(())
}

/// What the setup is started with. NSIS reads the folder to the end of the line, and without quotes.
fn setup_arguments(folder: &Path) -> String {
    format!("/UPDATE /D={}", folder.display())
}

/// Hands over to the setup of the new version. It waits until this program is closed, replaces its
/// files where they are, and opens it again (installer/DarLLM.nsi, /UPDATE).
#[tauri::command]
async fn update_install(app: tauri::AppHandle, shell: State<'_, Shell>, updates: State<'_, Updates>, lending: State<'_, Arc<Lending>>, kept: Kept) -> ApiResult<()> {
    lending.check_idle()?;
    let (file, setup) = updates.ready()?;
    let program = std::env::current_exe()?;
    let folder = program.parent().ok_or_else(|| ApiError::new("file_failed", "This program is in no folder."))?;
    let mut command = std::process::Command::new(&setup);
    #[cfg(windows)]
    std::os::windows::process::CommandExt::raw_arg(&mut command, setup_arguments(folder));
    #[cfg(not(windows))]
    command.arg(setup_arguments(folder));
    // Windows or an antivirus may stop it, because it has no certificate.
    command.spawn().map_err(|e| ApiError::new("update_blocked", format!("{}: {e}", setup.display())))?;
    drop(file);
    // From here on the setup waits for us, so nothing may keep the window open.
    let _ = kept::keep(&shell.core.data_dir()?, &kept);
    let _ = save_place(&app);
    app.exit(0);
    Ok(())
}

pub fn run() {
    #[cfg(windows)]
    crate::overlay_guard::start();
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            let profile = profile::Profile::locate();
            let staging = Staging::new(profile.as_ref().map(|p| p.attachments_dir()).ok());
            let window_dir = profile.as_ref().ok().and_then(|p| p.window_dir());
            let update_dir = profile.as_ref().ok().and_then(|p| p.update_dir());
            app.manage(Updates::new(update_dir, &app.package_info().version.to_string()));
            app.manage(Reports::new(&app.package_info().version.to_string()));
            let data_dir = profile.as_ref().ok().map(|p| p.data_dir.clone());
            app.manage(Shell {
                core: CoreProcess::new(profile),
                staging,
                streams: Mutex::default(),
            });
            let shell = app.handle().clone();
            let ask = move |method: &'static str, params: Value| -> futures_util::future::BoxFuture<'static, _> {
                let shell = shell.clone();
                Box::pin(async move {
                    // Core may have stopped while only the phone uses it, and then no screen starts it again.
                    let core = &shell.state::<Shell>().core;
                    core.ensure_running().await?;
                    core.request(method, params).await
                })
            };
            let lending = Lending::new(data_dir.clone(), Arc::new(ask));
            app.manage(lending.clone());
            // When it fails the settings say so, and offer to turn it on again.
            tauri::async_runtime::spawn(async move { lending.resume().await });
            // Made here, not by the configuration alone, to say where its files go.
            let mut window = WebviewWindowBuilder::from_config(app, &app.config().app.windows[0])?;
            if let Some(folder) = window_dir {
                window = window.data_directory(folder);
            }
            if let Some(script) = data_dir.as_deref().and_then(kept::give_back) {
                window = window.initialization_script(script);
            }
            let _window = window.build()?;
            #[cfg(windows)]
            {
                let place = WindowPlace::new(data_dir.as_deref());
                place.restore(_window.hwnd()?);
                app.manage(place);
                if let Some(data) = data_dir {
                    app_icon::show(&_window, &data);
                }
                crate::recovery::watch(&_window)?;
            }
            Ok(())
        })
        // Show the window once it has something to show, so there is no white flash.
        .on_page_load(|webview, payload| {
            if matches!(payload.event(), tauri::webview::PageLoadEvent::Finished) {
                #[cfg(windows)]
                if webview.state::<WindowPlace>().take_maximize() {
                    let _ = webview.window().maximize();
                }
                let _ = webview.window().show();
            }
        })
        .on_window_event(|window, event| {
            // Also when the user goes to another program, because a computer that shuts down closes no window.
            #[cfg(windows)]
            if let (Some(place), Ok(handle)) = (window.try_state::<WindowPlace>(), window.hwnd()) {
                match event {
                    WindowEvent::Moved(_) | WindowEvent::Resized(_) => place.moved(handle),
                    WindowEvent::Focused(false) | WindowEvent::CloseRequested { .. } => place.save(handle),
                    _ => {}
                }
            }
            if let WindowEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. }) = event {
                let (window, paths) = (window.clone(), paths.clone());
                tauri::async_runtime::spawn(async move {
                    let _ = match add_files(window.app_handle().clone(), paths).await {
                        Ok(files) => window.emit("attachments-dropped", &files),
                        Err(error) => window.emit("attachments-failed", &error),
                    };
                });
            }
        })
        .invoke_handler(tauri::generate_handler![
            core_start,
            core_call,
            chat_stream,
            chat_stop,
            pick_attachments,
            discard_attachments,
            keep_attachments,
            open_attachment,
            save_attachment,
            open_place,
            add_model_files,
            app_icon,
            restart_with_icon,
            updates::update_status,
            updates::update_check,
            updates::update_download,
            updates::update_stop,
            update_install,
            reports::report_status,
            reports::report_send,
            lending::phones_status,
            lending::phones_turn,
            lending::phones_invite,
            lending::phones_cancel,
            lending::phones_stop,
            lending::phones_remove
        ])
        .build(tauri::generate_context!())
        .expect("DarLLM could not start its window")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                let shell = app.state::<Shell>();
                shell.staging.clear();
                shell.core.shutdown();
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_page_cannot_reach_the_rest_of_core() {
        for method in ["run_skill", "prompt_path", "models_path", "chat", "chat_stream", "add_and_install_model", "add_model_files", "model_operation", "lend_status", "lend_stream", ""] {
            assert_eq!(allowed(method).unwrap_err().code, "forbidden");
        }
        assert!(allowed("models").is_ok());
    }

    #[test]
    fn the_setup_gets_the_folder_as_nsis_reads_it() {
        let folder = r"C:\Users\اسم مع مسافة\App Data\Programs\DarLLM";
        assert_eq!(setup_arguments(Path::new(folder)), format!("/UPDATE /D={folder}"));
        let script = include_str!("../../../installer/DarLLM.nsi");
        assert!(script.contains(r#"${GetOptions} $0 "/UPDATE""#));
    }

    #[test]
    fn a_message_reaches_core_whole() {
        let steps = json!([{ "tool": "merge" }]);
        let sent = chat_request("c", "ادمج", &["a.pdf".into()], &["id".into()], "edit", Some(steps.clone()), Some(json!({ "question": 0, "text": "س" })));
        assert_eq!(
            sent,
            json!({ "conversation_id": "c", "message": "ادمج", "attachments": ["a.pdf"], "confirmation_ids": ["id"], "mode": "edit", "steps": steps, "edit": { "question": 0, "text": "س" } })
        );
        let core = include_str!("../../../DarLLM_Core/app/core_service/server.py");
        for name in sent.as_object().unwrap().keys() {
            assert!(core.contains(&format!("params.get(\"{name}\"")), "Core does not read {name}");
        }
    }

    #[test]
    fn the_page_and_the_window_agree_on_the_methods() {
        let page = include_str!("../../src/core/client.ts");
        let (list, _) = page.split_once("CORE_METHODS = [").unwrap().1.split_once("] as const").unwrap();
        let mut named: Vec<&str> = list.split('\'').skip(1).step_by(2).collect();
        let mut allowed = ALLOWED_METHODS.to_vec();
        named.sort();
        allowed.sort();
        assert_eq!(named, allowed);
    }
}
