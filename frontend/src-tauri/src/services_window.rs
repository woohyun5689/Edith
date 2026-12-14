use serde::{Deserialize, Serialize};
use serde_json::Value;
#[cfg(windows)]
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{Emitter, Manager, PhysicalPosition, State, Webview, WebviewUrl};
use tokio::sync::Mutex;

pub(super) const LABEL: &str = "voice-services";
const NAVER_CREDENTIAL: &str = "NAVER_SERVICES";

#[derive(Default)]
pub struct ServicesWindow {
    opening: Mutex<()>,
    naver: Mutex<()>,
    #[cfg(windows)]
    pub(super) discord_alerts: AtomicBool,
    #[cfg(windows)]
    pub(super) discord_alerts_available: AtomicBool,
}

pub(super) fn is_services_view(webview: &Webview) -> bool {
    webview.label() == LABEL && webview.window().label() == LABEL
}

fn require_services_view(webview: &Webview) -> Result<(), String> {
    if !is_services_view(webview) {
        return Err("연결 서비스 창에서 사용해 주세요.".into());
    }
    Ok(())
}

#[tauri::command]
pub async fn show_voice_services(
    webview: Webview,
    state: State<'_, ServicesWindow>,
    tab: Option<String>,
) -> Result<(), String> {
    if !super::is_main_view(&webview) {
        return Err("메인 창에서 연결 서비스를 열어 주세요.".into());
    }
    let _guard = state.opening.lock().await;
    let app = webview.app_handle();
    let tab = tab
        .as_deref()
        .filter(|tab| matches!(*tab, "naver" | "discord"));
    let window = if let Some(window) = app.get_window(LABEL) {
        if let Some(tab) = tab {
            let _ = app.emit_to(LABEL, "services-tab-selected", tab);
        }
        window
    } else {
        let window = tauri::window::WindowBuilder::new(app, LABEL)
            .title("이디스 · 연결 서비스")
            .theme(Some(tauri::Theme::Dark))
            .inner_size(920.0, 640.0)
            .min_inner_size(420.0, 340.0)
            .visible(false)
            .build()
            .map_err(|error| error.to_string())?;
        let page = tab.map_or_else(
            || "voice/services".into(),
            |tab| format!("voice/services?tab={tab}"),
        );
        let shell =
            tauri::webview::WebviewBuilder::new(LABEL, WebviewUrl::App(page.into())).auto_resize();
        let result = window
            .inner_size()
            .and_then(|size| window.add_child(shell, PhysicalPosition::new(0, 0), size));
        if let Err(error) = result {
            let _ = window.destroy();
            return Err(error.to_string());
        }
        window
    };
    window
        .show()
        .and_then(|()| window.unminimize())
        .and_then(|()| window.set_focus())
        .map_err(|error| error.to_string())
}

#[derive(Deserialize, Serialize)]
struct NaverCredentials {
    account: String,
    password: String,
}

fn stored_naver() -> Result<Option<NaverCredentials>, String> {
    super::read_desktop_credential(NAVER_CREDENTIAL)?
        .map(|value| {
            serde_json::from_str(&value).map_err(|_| "네이버 계정 정보를 읽을 수 없어요.".into())
        })
        .transpose()
}

#[tauri::command]
pub fn services_naver_account(webview: Webview) -> Result<Option<String>, String> {
    require_services_view(&webview)?;
    Ok(stored_naver()?.map(|credentials| credentials.account))
}

#[tauri::command]
pub async fn services_naver_preview(
    webview: Webview,
    state: State<'_, ServicesWindow>,
) -> Result<Option<Value>, String> {
    require_services_view(&webview)?;
    let _guard = state.naver.lock().await;
    let Some(credentials) = stored_naver()? else {
        return Ok(None);
    };
    let value =
        serde_json::to_vec(&credentials).map_err(|_| "네이버 계정 정보가 올바르지 않아요.")?;
    super::local_read_json(
        &["-m", "openjarvis.server.naver_preview"],
        None,
        Some(&value),
    )
    .await
    .map(Some)
}

#[tauri::command]
pub async fn connect_services_naver(
    webview: Webview,
    state: State<'_, ServicesWindow>,
    account: String,
    password: String,
) -> Result<Value, String> {
    require_services_view(&webview)?;
    let _guard = state.naver.lock().await;
    let lower = account.trim().to_ascii_lowercase();
    let account = lower.strip_suffix("@naver.com").unwrap_or(&lower);
    let password = password.trim();
    if account.is_empty()
        || account.len() > 64
        || !account
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || b"_.-".contains(&byte))
        || password.is_empty()
        || password.len() > 128
    {
        return Err("네이버 아이디와 앱 비밀번호를 확인해 주세요.".into());
    }
    let credentials = NaverCredentials {
        account: account.into(),
        password: password.into(),
    };
    let value =
        serde_json::to_string(&credentials).map_err(|_| "네이버 계정 정보가 올바르지 않아요.")?;
    let preview = super::local_read_json(
        &["-m", "openjarvis.server.naver_preview"],
        None,
        Some(value.as_bytes()),
    )
    .await?;
    let connected = ["mail", "calendar"]
        .iter()
        .any(|service| preview[*service]["ok"] == true);
    if connected {
        super::write_desktop_credential(NAVER_CREDENTIAL, &value)?;
    }
    Ok(serde_json::json!({"account": connected.then_some(account), "preview": preview}))
}

#[tauri::command]
pub async fn disconnect_services_naver(
    webview: Webview,
    state: State<'_, ServicesWindow>,
) -> Result<(), String> {
    require_services_view(&webview)?;
    let _guard = state.naver.lock().await;
    super::write_desktop_credential(NAVER_CREDENTIAL, "")
}

#[tauri::command]
pub fn set_services_discord_alerts(webview: Webview, enabled: bool) -> Result<(), String> {
    require_services_view(&webview)?;
    #[cfg(windows)]
    {
        let state = webview.state::<ServicesWindow>();
        if enabled && !state.discord_alerts_available.load(Ordering::Relaxed) {
            return Err("이 WebView2에서 Discord 알림을 시작할 수 없어요.".into());
        }
        state.discord_alerts.store(enabled, Ordering::Relaxed);
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = enabled;
        Err("Discord 알림은 Windows에서 사용할 수 있어요.".into())
    }
}
