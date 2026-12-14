use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{collections::VecDeque, sync::Mutex, time::Duration};
use tauri::{Emitter, Manager, State, Webview};
use tokio::sync::oneshot;

use super::discord_panel::DISCORD;
const UI: &str = include_str!("discord_account_ui.js");

#[derive(Default)]
pub struct AccountSends(Mutex<VecDeque<String>>);

fn require_main(view: &Webview) -> Result<(), String> {
    if super::is_main_view(view) {
        Ok(())
    } else {
        Err("메인 창에서 Discord 음성 입력을 열어 주세요.".into())
    }
}

#[tauri::command]
pub async fn open_discord_account(webview: Webview) -> Result<(), String> {
    require_main(&webview)?;
    let main = webview.window();
    super::show_jarvis_windows(&main).map_err(|_| "이디스 메인 창을 열 수 없어요.")?;
    for tick in 0..40 {
        if webview.get_webview(DISCORD).is_some_and(|child| child.window().label() == "main") {
            return Ok(());
        }
        if tick % 5 == 0 {
            main
                .emit_to("main", "jarvis-open-account-discord", ())
                .map_err(|_| "메인 창의 Discord를 열 수 없어요.")?;
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    Err("메인 창에서 Discord를 연 뒤 다시 말씀해 주세요.".into())
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "op", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Action {
    OpenSearch,
    Type {
        query: String,
    },
    Search {
        query: String,
        #[serde(default)]
        refresh: bool,
    },
    Pick {
        query: String,
        choice: String,
    },
    Current,
    Submit {
        channel_id: String,
        name: String,
        content: String,
        nonce: String,
    },
    Check {
        channel_id: String,
        name: String,
        content: String,
        before: String,
    },
}

fn number(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 20
        && value.bytes().all(|v| v.is_ascii_digit())
        && value.parse::<u64>().is_ok()
}
fn name_ok(value: &str) -> bool {
    !value.trim().is_empty() && value.chars().count() <= 100 && !value.chars().any(char::is_control)
}
impl Action {
    fn valid(&self) -> bool {
        match self {
            Action::OpenSearch | Action::Current => true,
            Action::Type { query } | Action::Search { query, .. } => name_ok(query),
            Action::Pick { query, choice } => {
                name_ok(query) && !choice.is_empty() && choice.chars().count() <= 550
            }
            Action::Submit {
                channel_id,
                name,
                content,
                nonce,
            } => {
                number(channel_id)
                    && name_ok(name)
                    && !content.trim().is_empty()
                    && content.encode_utf16().count() <= 2000
                    && nonce.len() == 24
                    && nonce.bytes().all(|v| v.is_ascii_hexdigit())
            }
            Action::Check {
                channel_id,
                name,
                content,
                before,
            } => {
                number(channel_id)
                    && name_ok(name)
                    && !content.trim().is_empty()
                    && content.encode_utf16().count() <= 2000
                    && number(before)
            }
        }
    }
}

#[tauri::command]
pub async fn discord_account_step(
    webview: Webview,
    action: Action,
    sent: State<'_, AccountSends>,
) -> Result<Value, String> {
    require_main(&webview)?;
    if !action.valid() {
        return Err("Discord 수신자와 문구를 다시 확인해 주세요.".into());
    }
    let child = webview
        .get_webview(DISCORD)
        .ok_or("Discord 패널이 닫혔어요. 다시 열어 주세요.")?;
    let window = child.window();
    if window.label() != "main"
        || !window.is_visible().unwrap_or(false)
        || window.is_minimized().unwrap_or(true)
    {
        return Err("메인 창에 Discord를 표시한 뒤 다시 말씀해 주세요.".into());
    }
    let url = child
        .url()
        .map_err(|_| "Discord 화면을 확인할 수 없어요.")?;
    if url.scheme() != "https" || url.host_str() != Some("discord.com") || url.port().is_some() {
        return Ok(json!({"kind":"loading"}));
    }
    if !url.path().starts_with("/channels/") {
        let login = ["/login", "/register", "/verify", "/oauth2", "/mfa"]
            .iter()
            .any(|p| url.path().starts_with(p));
        return Ok(json!({"kind": if login { "login" } else { "loading" }}));
    }
    if let Action::Submit { nonce, .. } = &action {
        let mut used = sent.0.lock().map_err(|_| "전송 상태를 확인할 수 없어요.")?;
        if used.contains(nonce) {
            return Err("이미 처리한 전송 확인이에요. Discord 대화를 확인해 주세요.".into());
        }
        if used.len() >= 64 {
            used.pop_front();
        }
        used.push_back(nonce.clone());
    }
    // Only the fixed UI operations above can enter the child. Arguments remain serialized data.
    let args = serde_json::to_string(&action).map_err(|_| "Discord 입력을 준비할 수 없어요.")?;
    let first = read_screen(&child, &args, false).await?;
    if first["kind"] != "prepared" || !matches!(action, Action::Submit { .. }) {
        return Ok(first);
    }
    // Discord reconciles its editor after the input event. Only an explicitly unsent
    // 'settling' response may be polled again. A send or an unknown result is final.
    for _ in 0..10 {
        tokio::time::sleep(Duration::from_millis(140)).await;
        if !window.is_visible().unwrap_or(false) || window.is_minimized().unwrap_or(true) {
            return Err("메인 창에 Discord를 다시 표시해 주세요. 입력한 문구를 확인할 수 없어요.".into());
        }
        let result = read_screen(&child, &args, true).await?;
        if result["kind"] != "settling" {
            return Ok(result);
        }
    }
    Err("Discord 입력칸의 문구를 확인해 주세요. 전송 키를 누르지 않았어요.".into())
}

async fn read_screen(child: &Webview, args: &str, commit: bool) -> Result<Value, String> {
    let script = format!("(() => {{ try {{ return ({UI})({args},{commit}); }} catch {{ return {{kind:'error',message:'Discord 화면의 입력 상태를 확인할 수 없어요.'}}; }} }})()");
    let (tx, rx) = oneshot::channel();
    let tx = Mutex::new(Some(tx));
    child
        .eval_with_callback(script, move |result| {
            if let Some(sender) = tx.lock().ok().and_then(|mut v| v.take()) {
                let _ = sender.send(result);
            }
        })
        .map_err(|_| "Discord 화면에 연결하지 못했어요.")?;
    let raw = tokio::time::timeout(Duration::from_secs(3), rx)
        .await
        .map_err(|_| "Discord 화면의 응답을 확인할 수 없어요.")?
        .map_err(|_| "Discord 창이 닫혔어요.")?;
    serde_json::from_str::<Value>(&raw)
        .ok()
        .filter(|v| v["kind"].is_string())
        .ok_or_else(|| "Discord 화면 응답을 확인할 수 없어요.".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_only_typed_discord_screen_actions() {
        let action: Action = serde_json::from_value(json!({"op":"openSearch"})).unwrap();
        assert!(action.valid());
        assert!(serde_json::from_value::<Action>(
            json!({"op":"navigate","url":"https://example.com"})
        )
        .is_err());
        assert!(!name_ok("친구\n다른 사람"));
    }

    #[test]
    fn validates_the_composer_target_and_confirmation() {
        let mut args = json!({"op":"submit","channelId":"123","name":"친구","content":"안녕하세요","nonce":"0123456789abcdef12345678"});
        assert!(serde_json::from_value::<Action>(args.clone())
            .unwrap()
            .valid());
        args["content"] = json!("가".repeat(2001));
        assert!(!serde_json::from_value::<Action>(args.clone())
            .unwrap()
            .valid());
        args["content"] = json!("짧은 문구");
        args["channelId"] = json!("1e4");
        assert!(!serde_json::from_value::<Action>(args).unwrap().valid());
    }
}
