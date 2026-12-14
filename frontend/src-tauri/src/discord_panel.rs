use serde::Deserialize;
use tauri::webview::{NewWindowResponse, WebviewBuilder};
use tauri::{Manager, PhysicalPosition, PhysicalSize, Rect, State, Url, Webview, WebviewUrl};
use tauri_plugin_shell::ShellExt;
use tokio::sync::Mutex;

pub(super) const DISCORD: &str = "voice-discord";
const SERVICES_DISCORD: &str = "services-discord";
const INBOX: &str = "https://discord.com/channels/@me";

#[derive(Default)]
pub struct PanelLock(Mutex<()>);

#[derive(Deserialize)]
pub struct PanelBounds {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

fn discord_navigation(url: &Url) -> bool {
    url.scheme() == "https"
        && matches!(url.host_str(), Some("discord.com" | "discord.gg"))
        && url.port().is_none()
}

#[tauri::command]
pub async fn set_discord_panel(
    webview: Webview,
    state: State<'_, PanelLock>,
    bounds: Option<PanelBounds>,
) -> Result<(), String> {
    let in_services = super::services_window::is_services_view(&webview);
    let label = if in_services { SERVICES_DISCORD } else if super::is_main_view(&webview) {
        DISCORD
    } else {
        return Err("이디스에서 Discord를 열어 주세요.".into());
    };
    let window = webview.window();
    let _guard = state.0.lock().await;
    let existing = webview.get_webview(label);
    let Some(bounds) = bounds else {
        if let Some(child) = existing {
            if in_services { child.hide() } else { child.close() }.map_err(|e| e.to_string())?;
        }
        return Ok(());
    };
    if bounds.x < 0 || bounds.y < 0 {
        return Err("Invalid Discord panel dimensions".into());
    }
    let inner = window.inner_size().map_err(|e| e.to_string())?;
    let width = bounds.width.min(inner.width.saturating_sub(bounds.x as u32));
    let height = bounds.height.min(inner.height.saturating_sub(bounds.y as u32));
    if width == 0 || height == 0 {
        return Err("Invalid Discord panel dimensions".into());
    }
    let position = PhysicalPosition::new(bounds.x, bounds.y);
    let size = PhysicalSize::new(width, height);
    let child = if let Some(child) = existing {
        child.set_bounds(Rect { position: position.into(), size: size.into() })
            .map_err(|e| e.to_string())?;
        child
    } else {
        let app = window.app_handle().clone();
        let profile = app.path().app_local_data_dir().map_err(|e| e.to_string())?
            .join("discord-web");
        let url = Url::parse(INBOX).map_err(|e| e.to_string())?;
        let builder = WebviewBuilder::new(label, WebviewUrl::External(url))
            .data_directory(profile)
            .disable_drag_drop_handler()
            .background_color(tauri::window::Color(30, 31, 34, 255))
            .on_navigation(discord_navigation)
            .on_new_window(move |url, _| {
                if url.scheme() == "https" {
                    #[allow(deprecated)]
                    let _ = app.shell().open(url.as_str(), None);
                }
                NewWindowResponse::Deny
            });
        let child = window.add_child(builder, position, size).map_err(|e| e.to_string())?;
        #[cfg(windows)]
        if in_services {
            watch_notifications(&child).await;
        }
        child
    };
    // Discord uses a desktop layout. Fit the channel list and composer into the split panel.
    let logical = size.to_logical::<f64>(window.scale_factor().map_err(|e| e.to_string())?);
    let zoom = (logical.width / 900.0).min(logical.height / 510.0).clamp(0.4, 1.0);
    child.set_zoom(zoom).map_err(|e| e.to_string())?;
    child.show().map_err(|e| e.to_string())
}

#[cfg(windows)]
async fn watch_notifications(child: &Webview) {
    use super::services_window::{ServicesWindow, LABEL};
    use std::sync::atomic::Ordering;
    use tauri::Emitter;
    use webview2_com::{
        take_pwstr, Microsoft::Web::WebView2::Win32::*, NotificationReceivedEventHandler,
        PermissionRequestedEventHandler,
    };
    use windows::core::{Interface, PWSTR};

    fn discord_origin(uri: PWSTR) -> bool {
        Url::parse(&take_pwstr(uri)).is_ok_and(|url| {
            url.scheme() == "https" && url.host_str() == Some("discord.com") && url.port().is_none()
        })
    }

    let (done, ready) = tokio::sync::oneshot::channel();
    let app = child.app_handle().clone();
    let scheduled = child.with_webview(move |view| {
        let result = (|| -> windows::core::Result<()> {
            let core = unsafe { view.controller().CoreWebView2()? };
            let notifications = core.cast::<ICoreWebView2_24>()?;
            let permission_app = app.clone();
            let permission = PermissionRequestedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                unsafe {
                    let mut kind = COREWEBVIEW2_PERMISSION_KIND_UNKNOWN_PERMISSION;
                    args.PermissionKind(&mut kind)?;
                    if kind != COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS {
                        return Ok(());
                    }
                    let mut uri = PWSTR::null();
                    args.Uri(&mut uri)?;
                    let enabled = discord_origin(uri)
                        && permission_app.state::<ServicesWindow>().discord_alerts.load(Ordering::Relaxed);
                    if let Ok(session) = args.cast::<ICoreWebView2PermissionRequestedEventArgs3>() {
                        session.SetSavesInProfile(false)?;
                    }
                    args.SetState(if enabled {
                        COREWEBVIEW2_PERMISSION_STATE_ALLOW
                    } else {
                        COREWEBVIEW2_PERMISSION_STATE_DENY
                    })
                }
            }));
            let notification = NotificationReceivedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                unsafe {
                    let mut uri = PWSTR::null();
                    args.SenderOrigin(&mut uri)?;
                    if discord_origin(uri) && app.state::<ServicesWindow>().discord_alerts.load(Ordering::Relaxed) {
                        // WebView2 presents the original notification. The local window only needs a signal.
                        let _ = app.emit_to(LABEL, "services-discord-notification", ());
                    } else {
                        args.SetHandled(true)?;
                    }
                }
                Ok(())
            }));
            unsafe {
                let mut token = 0;
                core.add_PermissionRequested(&permission, &mut token)?;
                let mut notification_token = 0;
                if let Err(error) = notifications.add_NotificationReceived(&notification, &mut notification_token) {
                    let _ = core.remove_PermissionRequested(token);
                    return Err(error);
                }
            }
            Ok(())
        })();
        let _ = done.send(result.is_ok());
    });
    let available = scheduled.is_ok() && matches!(
        tokio::time::timeout(std::time::Duration::from_secs(5), ready).await,
        Ok(Ok(true)),
    );
    child.state::<ServicesWindow>().discord_alerts_available.store(available, Ordering::Relaxed);
}
