use std::path::PathBuf;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{
    AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, PhysicalRect, PhysicalSize, State,
    Webview, WebviewWindow,
};

pub const LABEL: &str = "desktop-pet";
pub const CAPTION_LABEL: &str = "desktop-pet-caption";
const ACTIVITY_EVENT: &str = "desktop-pet-activity";
const OPEN_CHAT_EVENT: &str = "desktop-pet-open-chat";
const CAPTION_EVENT: &str = "desktop-pet-caption";
const CAPTION_WIDTH: f64 = 356.0;
const CAPTION_MAX_HEIGHT: u32 = 320;

#[derive(Clone, Copy, Default, Deserialize, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Activity {
    #[default]
    Idle,
    Listening,
    Processing,
    Speaking,
}

#[derive(Clone, Copy, Default, Serialize)]
pub struct Snapshot {
    activity: Activity,
    visible: bool,
    revision: u64,
}

#[derive(Clone, Deserialize, Serialize)]
pub struct VoiceTurn {
    id: String,
    question: String,
    answer: String,
    pending: bool,
}

#[derive(Clone, Serialize)]
pub struct CaptionSnapshot {
    turn: Option<VoiceTurn>,
    revision: u64,
}

#[derive(Default)]
struct CaptionState {
    turn: Option<VoiceTurn>,
    dismissed: bool,
    revision: u64,
    height: Option<u32>,
}

impl CaptionState {
    fn snapshot(&self) -> CaptionSnapshot {
        CaptionSnapshot {
            turn: if self.dismissed { None } else { self.turn.clone() },
            revision: self.revision,
        }
    }

    fn has_turn(&self, id: &str) -> bool {
        self.turn.as_ref().is_some_and(|turn| turn.id == id)
    }
}

#[derive(Clone, Copy, Deserialize, PartialEq, Serialize)]
struct Position {
    x: i32,
    y: i32,
}

#[derive(Clone, Copy, Deserialize, PartialEq, Serialize)]
#[serde(default)]
struct Preferences {
    visible: bool,
    position: Option<Position>,
}

impl Default for Preferences {
    fn default() -> Self {
        Self {
            visible: true,
            position: None,
        }
    }
}

#[derive(Default)]
pub struct DesktopPet {
    snapshot: Mutex<Snapshot>,
    preferences: Mutex<Preferences>,
    caption: Mutex<CaptionState>,
}

impl DesktopPet {
    fn update_visibility(&self, visible: bool) -> Snapshot {
        let mut snapshot = self.snapshot.lock().unwrap();
        if snapshot.visible != visible {
            snapshot.visible = visible;
            snapshot.revision += 1;
        }
        *snapshot
    }
}

fn preferences_path(app: &AppHandle) -> tauri::Result<PathBuf> {
    let directory = std::env::var_os("OPENJARVIS_PET_STATE_DIR")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .map(Ok)
        .unwrap_or_else(|| app.path().app_config_dir())?;
    Ok(directory.join("desktop-pet.json"))
}

pub fn restore(app: &AppHandle) -> tauri::Result<()> {
    let Some(pet) = app.get_webview_window(LABEL) else {
        return Ok(());
    };
    let preferences: Preferences = std::fs::read(preferences_path(app)?)
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default();
    let state = app.state::<DesktopPet>();
    *state.preferences.lock().unwrap() = preferences;

    let logical_size = pet.outer_size()?.to_logical::<f64>(pet.scale_factor()?);
    let monitors = pet.available_monitors()?;
    if let Some(position) = preferences.position {
        let fits_on_screen = monitors.iter().any(|monitor| {
            let area = monitor.work_area();
            let size = logical_size.to_physical::<i32>(monitor.scale_factor());
            position.x >= area.position.x
                && position.y >= area.position.y
                && position.x <= area.position.x + area.size.width as i32 - size.width
                && position.y <= area.position.y + area.size.height as i32 - size.height
        });
        if fits_on_screen {
            return pet.set_position(PhysicalPosition::new(position.x, position.y));
        }
    }
    if let Some(monitor) = pet.primary_monitor()? {
        let area = monitor.work_area();
        let scale = monitor.scale_factor();
        let size = logical_size.to_physical::<i32>(scale);
        let margin = (28.0 * scale).round() as i32;
        let x = area.position.x + margin.min((area.size.width as i32 - size.width).max(0));
        let y = area.position.y + (area.size.height as i32 - size.height - margin).max(0);
        pet.set_position(PhysicalPosition::new(x, y))?;
    }
    Ok(())
}

fn store_preferences(window: &WebviewWindow, visible: Option<bool>) -> Result<(), String> {
    let app = window.app_handle();
    let state = app.state::<DesktopPet>();
    let mut previous = state.preferences.lock().unwrap();
    let position = window
        .outer_position()
        .ok()
        .map(|position| Position { x: position.x, y: position.y })
        .or(previous.position);
    let preferences = Preferences {
        visible: visible.unwrap_or(previous.visible),
        position,
    };
    if preferences == *previous {
        return Ok(());
    }
    let path = preferences_path(app).map_err(|err| err.to_string())?;
    if let Some(directory) = path.parent() {
        std::fs::create_dir_all(directory).map_err(|err| err.to_string())?;
    }
    let temporary = path.with_extension("tmp");
    let bytes = serde_json::to_vec(&preferences).map_err(|err| err.to_string())?;
    std::fs::write(&temporary, bytes).map_err(|err| err.to_string())?;
    std::fs::rename(&temporary, path).map_err(|err| err.to_string())?;
    *previous = preferences;
    Ok(())
}

pub fn save_position(app: &AppHandle) {
    if let Some(pet) = app.get_webview_window(LABEL) {
        if let Err(err) = store_preferences(&pet, None) {
            eprintln!("Could not save the desktop pet position: {err}");
        }
    }
}

pub fn set_visibility(window: &WebviewWindow, visible: bool) -> Result<(), String> {
    if visible { window.show() } else { window.hide() }.map_err(|err| err.to_string())?;
    let update = window.state::<DesktopPet>().update_visibility(visible);
    let emitted = window.emit_to(LABEL, ACTIVITY_EVENT, update);
    let _ = window.emit_to("main", ACTIVITY_EVENT, update);
    let caption = if visible { Ok(()) } else { dismiss_caption(window.app_handle(), None) };
    store_preferences(window, Some(visible))?;
    emitted.map_err(|err| err.to_string())?;
    caption
}

pub fn captions_available(app: &AppHandle) -> bool {
    app.get_webview_window(CAPTION_LABEL).is_some()
        && app.get_webview_window(LABEL).is_some_and(|pet| pet.is_visible().unwrap_or(false))
}

fn pet_window(app: &AppHandle) -> Result<WebviewWindow, String> {
    app.get_webview_window(LABEL)
        .ok_or_else(|| "Desktop pet window is unavailable".to_string())
}

pub fn toggle(app: &AppHandle) -> Result<(), String> {
    let pet = pet_window(app)?;
    let visible = pet.is_visible().map_err(|err| err.to_string())?;
    set_visibility(&pet, !visible)
}

fn require_window(window: &WebviewWindow, label: &str) -> Result<(), String> {
    if window.label() == label {
        Ok(())
    } else {
        Err("Unexpected window for desktop pet command".into())
    }
}

fn caption_position(
    work: &PhysicalRect<i32, u32>,
    pet: PhysicalRect<i32, u32>,
    caption: PhysicalSize<u32>,
    gap: i32,
) -> PhysicalPosition<i32> {
    let width = caption.width as i32;
    let height = caption.height as i32;
    let left = work.position.x;
    let top = work.position.y;
    let right = left + work.size.width as i32;
    let bottom = top + work.size.height as i32;
    let pet_right = pet.position.x + pet.size.width as i32;
    let pet_bottom = pet.position.y + pet.size.height as i32;
    let companion_left = pet.position.x - gap - width;
    let companion_right = pet_right + gap;
    let (x, y) = if companion_right + width <= right {
        (companion_right, pet_bottom - height)
    } else if companion_left >= left {
        (companion_left, pet_bottom - height)
    } else {
        let x = pet.position.x + (pet.size.width as i32 - width) / 2;
        let above = pet.position.y - gap - height;
        (x, if above >= top { above } else { pet_bottom + gap })
    };
    PhysicalPosition::new(x.clamp(left, right - width), y.clamp(top, bottom - height))
}

fn place_caption(pet: &WebviewWindow, caption: &WebviewWindow, height: u32) -> tauri::Result<()> {
    let Some(monitor) = pet.current_monitor()?.or(pet.primary_monitor()?) else {
        return Ok(());
    };
    let work = monitor.work_area();
    let scale = monitor.scale_factor();
    let mut size = LogicalSize::new(CAPTION_WIDTH, f64::from(height)).to_physical::<u32>(scale);
    size.width = size.width.min(work.size.width);
    size.height = size.height.min(work.size.height);
    let pet_bounds = PhysicalRect { position: pet.outer_position()?, size: pet.outer_size()? };
    let target = caption_position(work, pet_bounds, size, (10.0 * scale).round() as i32);
    if caption.outer_position()? != target {
        caption.set_position(target)?;
    }
    if caption.outer_size()? != size {
        caption.set_size(size)?;
    }
    Ok(())
}

pub fn follow_pet(app: &AppHandle) -> tauri::Result<()> {
    let Some(height) = app.state::<DesktopPet>().caption.lock().unwrap().height else { return Ok(()) };
    if let (Some(pet), Some(caption)) = (app.get_webview_window(LABEL), app.get_webview_window(CAPTION_LABEL)) {
        place_caption(&pet, &caption, height)?;
    }
    Ok(())
}

pub fn dismiss_caption(app: &AppHandle, turn_id: Option<&str>) -> Result<(), String> {
    let state = app.state::<DesktopPet>();
    let update = {
        let mut caption = state.caption.lock().unwrap();
        if caption.dismissed || turn_id.is_some_and(|id| !caption.has_turn(id)) {
            return Ok(());
        }
        caption.dismissed = true;
        caption.height = None;
        caption.revision += 1;
        caption.snapshot()
    };
    if let Some(window) = app.get_webview_window(CAPTION_LABEL) {
        window.hide().map_err(|err| err.to_string())?;
        window.emit_to(CAPTION_LABEL, CAPTION_EVENT, update).map_err(|err| err.to_string())?;
    }
    Ok(())
}

#[tauri::command]
pub fn set_desktop_pet_voice_turn(webview: Webview, turn: VoiceTurn) -> Result<(), String> {
    if !super::is_main_view(&webview) {
        return Err("Only the main view can publish a desktop pet caption".into());
    }
    let visible = captions_available(webview.app_handle());
    let state = webview.state::<DesktopPet>();
    let update = {
        let mut caption = state.caption.lock().unwrap();
        if !caption.has_turn(&turn.id) {
            caption.dismissed = !visible;
        }
        caption.turn = Some(turn);
        if caption.dismissed {
            return Ok(());
        }
        caption.revision += 1;
        caption.snapshot()
    };
    webview.emit_to(CAPTION_LABEL, CAPTION_EVENT, update).map_err(|err| err.to_string())
}

#[tauri::command]
pub fn desktop_pet_caption_ready(window: WebviewWindow, state: State<'_, DesktopPet>) -> Result<CaptionSnapshot, String> {
    require_window(&window, CAPTION_LABEL)?;
    Ok(state.caption.lock().unwrap().snapshot())
}

#[tauri::command]
pub fn resize_desktop_pet_caption(window: WebviewWindow, turn_id: &str, height: u32) -> Result<(), String> {
    require_window(&window, CAPTION_LABEL)?;
    let app = window.app_handle();
    let Some(pet) = app.get_webview_window(LABEL) else { return Ok(()) };
    if !pet.is_visible().map_err(|err| err.to_string())? {
        return Ok(());
    }
    let state = app.state::<DesktopPet>();
    let height = height.clamp(1, CAPTION_MAX_HEIGHT);
    {
        let mut caption = state.caption.lock().unwrap();
        if caption.dismissed || !caption.has_turn(turn_id) {
            return Ok(());
        }
        caption.height = Some(height);
    }
    place_caption(&pet, &window, height).map_err(|err| err.to_string())?;
    if !window.is_visible().map_err(|err| err.to_string())? {
        window.show().map_err(|err| err.to_string())?;
    }
    Ok(())
}

#[tauri::command]
pub fn dismiss_desktop_pet_caption(window: WebviewWindow, turn_id: &str) -> Result<(), String> {
    require_window(&window, CAPTION_LABEL)?;
    dismiss_caption(window.app_handle(), Some(turn_id))
}

#[tauri::command]
pub fn set_desktop_pet_activity(
    webview: Webview,
    state: State<'_, DesktopPet>,
    activity: Activity,
) -> Result<(), String> {
    if !super::is_main_view(&webview) {
        return Err("Unexpected window for desktop pet command".into());
    }
    let update = {
        let mut snapshot = state.snapshot.lock().unwrap();
        if activity == snapshot.activity {
            return Ok(());
        }
        snapshot.activity = activity;
        snapshot.revision += 1;
        *snapshot
    };
    webview.emit_to(LABEL, ACTIVITY_EVENT, update).map_err(|err| err.to_string())
}

#[tauri::command]
pub fn get_desktop_pet_snapshot(
    webview: Webview,
    state: State<'_, DesktopPet>,
) -> Result<Snapshot, String> {
    if !super::is_main_view(&webview) {
        return Err("Unexpected window for desktop pet command".into());
    }
    pet_window(webview.app_handle())?;
    let snapshot = *state.snapshot.lock().unwrap();
    Ok(snapshot)
}

#[tauri::command]
pub fn set_desktop_pet_visibility(
    webview: Webview,
    state: State<'_, DesktopPet>,
    visible: bool,
) -> Result<Snapshot, String> {
    if !super::is_main_view(&webview) {
        return Err("Unexpected window for desktop pet command".into());
    }
    set_visibility(&pet_window(webview.app_handle())?, visible)?;
    let snapshot = *state.snapshot.lock().unwrap();
    Ok(snapshot)
}

#[tauri::command]
pub fn desktop_pet_ready(
    window: WebviewWindow,
    state: State<'_, DesktopPet>,
) -> Result<Snapshot, String> {
    require_window(&window, LABEL)?;
    if state.preferences.lock().unwrap().visible {
        window.show().map_err(|err| err.to_string())?;
    }
    let visible = window.is_visible().map_err(|err| err.to_string())?;
    let snapshot = state.update_visibility(visible);
    let _ = window.emit_to("main", ACTIVITY_EVENT, snapshot);
    Ok(snapshot)
}

#[tauri::command]
pub fn hide_desktop_pet(window: WebviewWindow) -> Result<(), String> {
    require_window(&window, LABEL)?;
    set_visibility(&window, false)
}

#[tauri::command]
pub fn move_desktop_pet(
    window: WebviewWindow,
    offset_x: i32,
    offset_y: i32,
    finished: bool,
) -> Result<(), String> {
    require_window(&window, LABEL)?;
    let cursor = window.cursor_position().map_err(|err| err.to_string())?;
    window
        .set_position(PhysicalPosition::new(
            (cursor.x - f64::from(offset_x)).round() as i32,
            (cursor.y - f64::from(offset_y)).round() as i32,
        ))
        .map_err(|err| err.to_string())?;
    if finished {
        store_preferences(&window, None)?;
    }
    Ok(())
}

#[tauri::command]
pub fn open_desktop_pet_chat(window: WebviewWindow) -> Result<(), String> {
    require_window(&window, LABEL)?;
    let main = window
        .app_handle()
        .get_window("main")
        .ok_or_else(|| "이디스 메인 창을 열 수 없어요.".to_string())?;
    super::show_jarvis_windows(&main).map_err(|err| err.to_string())?;
    main.emit_to("main", OPEN_CHAT_EVENT, ()).map_err(|err| err.to_string())
}
