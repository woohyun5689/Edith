use reqwest::{Client, RequestBuilder, StatusCode};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::json;
use std::time::Duration;
use tauri::Webview;

const API: &str = "https://discord.com/api/v10";
const CREDENTIAL: &str = "DISCORD_BOT_TOKEN";

fn require_console(webview: &Webview) -> Result<(), String> {
    if webview.label() == "main" && webview.window().label() == "main" {
        Ok(())
    } else {
        Err("메인 콘솔에서 Discord 봇을 사용할 수 있어요.".into())
    }
}

fn token() -> Result<Option<(String, bool)>, String> {
    let stored = super::read_desktop_credential(CREDENTIAL)
        .map_err(|_| "봇 토큰을 자격 증명 저장소에서 읽을 수 없어요.")?;
    if let Some(value) = stored.filter(|v| !v.is_empty()) {
        return Ok(Some((value, false)));
    }
    Ok(std::env::var(CREDENTIAL)
        .ok()
        .filter(|v| !v.trim().is_empty())
        .map(|v| (v.trim().to_owned(), true)))
}

fn client() -> Result<Client, String> {
    Client::builder()
        .user_agent(concat!(
            "DiscordBot (https://github.com/open-jarvis/OpenJarvis, ",
            env!("CARGO_PKG_VERSION"),
            ")"
        ))
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(12))
        .build()
        .map_err(|_| "Discord 연결을 준비할 수 없어요.".into())
}

fn snowflake(value: &str) -> bool {
    !value.starts_with('0')
        && value.bytes().all(|b| b.is_ascii_digit())
        && value.parse::<u64>().is_ok()
}

async fn request<T: DeserializeOwned>(
    req: RequestBuilder,
    token: &str,
    sending: bool,
) -> Result<T, String> {
    let unknown = if sending {
        "전송 결과를 확인하지 못했어요. 같은 메시지를 다시 부탁하기 전에 수신 여부를 확인해 주세요."
    } else {
        "Discord에 연결하지 못했어요. 인터넷 연결을 확인해 주세요."
    };
    let res = req
        .header("Authorization", format!("Bot {token}"))
        .send()
        .await
        .map_err(|_| unknown)?;
    let status = res.status();
    if status.is_success() {
        return res.json().await.map_err(|_| unknown.to_owned());
    }
    let body = res.json::<serde_json::Value>().await.unwrap_or_default();
    let message = match (status, body["code"].as_u64()) {
        (StatusCode::UNAUTHORIZED, _) => "봇 토큰을 확인해 주세요. 설정의 Discord 탭에서 다시 연결할 수 있어요.",
        (_, Some(50007 | 50278)) | (StatusCode::FORBIDDEN, _) => "이 사용자에게 DM을 보낼 수 없어요. 봇과 공유하는 서버와 상대방의 DM 수신 설정을 확인해 주세요.",
        (StatusCode::NOT_FOUND, _) => "Discord 사용자를 찾지 못했어요. 등록한 사용자 ID를 확인해 주세요.",
        (StatusCode::TOO_MANY_REQUESTS, _) => "Discord가 요청을 잠시 제한했어요. 잠시 뒤 다시 시도해 주세요.",
        (s, _) if s.is_server_error() => unknown,
        _ => "Discord가 요청을 거절했어요. 봇 설정과 받는 사람을 확인해 주세요.",
    };
    Err(message.into())
}

#[derive(Deserialize)]
struct User {
    id: String,
    username: String,
    #[serde(default)]
    bot: bool,
}

#[derive(Serialize)]
pub struct BotAccount {
    id: String,
    name: String,
    environment: bool,
}

async fn account(value: &str, environment: bool) -> Result<BotAccount, String> {
    let user: User = request(client()?.get(format!("{API}/users/@me")), value, false).await?;
    if !user.bot || !snowflake(&user.id) {
        return Err("Discord 개발자 포털의 봇 토큰을 입력해 주세요.".into());
    }
    Ok(BotAccount {
        id: user.id,
        name: user.username,
        environment,
    })
}

#[tauri::command]
pub async fn discord_bot_account(webview: Webview) -> Result<Option<BotAccount>, String> {
    require_console(&webview)?;
    match token()? {
        Some((value, env)) => account(&value, env).await.map(Some),
        None => Ok(None),
    }
}

#[tauri::command]
pub async fn save_discord_bot(
    webview: Webview,
    value: String,
) -> Result<Option<BotAccount>, String> {
    require_console(&webview)?;
    let value = value.trim();
    let checked = if value.is_empty() {
        None
    } else {
        Some(account(value, false).await?)
    };
    super::write_desktop_credential(CREDENTIAL, value)
        .map_err(|_| "봇 토큰을 자격 증명 저장소에 저장하지 못했어요.")?;
    if checked.is_none() {
        return discord_bot_account(webview).await;
    }
    Ok(checked)
}

#[derive(Deserialize)]
struct DmRecipient {
    id: String,
}

#[derive(Deserialize)]
struct DmChannel {
    id: String,
    #[serde(rename = "type")]
    kind: u8,
    recipients: Option<Vec<DmRecipient>>,
}

#[derive(Deserialize)]
struct SentMessage {
    id: String,
    channel_id: String,
}

async fn deliver(
    client: &Client,
    base: &str,
    token: &str,
    recipient: &str,
    content: &str,
    nonce: &str,
) -> Result<String, String> {
    let open = client
        .post(format!("{base}/users/@me/channels"))
        .json(&json!({"recipient_id": recipient}));
    let channel: DmChannel = request(open, token, false).await?;
    if channel.kind != 1 || !snowflake(&channel.id) {
        return Err("개인 DM 채널을 열지 못했어요.".into());
    }
    if let Some(recipients) = channel.recipients {
        if !recipients.iter().any(|user| user.id == recipient) {
            return Err(
                "Discord 채널의 수신자와 등록한 사용자 ID가 달라 DM을 보내지 않았어요.".into(),
            );
        }
    }
    let post = client.post(format!("{base}/channels/{}/messages", channel.id)).json(&json!({
        "content": content, "nonce": nonce, "enforce_nonce": true, "allowed_mentions": { "parse": [] }
    }));
    let sent: SentMessage = request(post, token, true).await?;
    if sent.channel_id != channel.id || !snowflake(&sent.id) {
        return Err("Discord의 전송 확인을 받지 못했어요.".into());
    }
    Ok(sent.id)
}

#[tauri::command]
pub async fn send_discord_dm(
    webview: Webview,
    recipient_id: String,
    content: String,
    nonce: String,
) -> Result<String, String> {
    require_console(&webview)?;
    if !snowflake(&recipient_id) {
        return Err("받는 사람의 Discord 사용자 ID를 확인해 주세요.".into());
    }
    if content.trim().is_empty() || content.encode_utf16().count() > 2000 {
        return Err("DM 본문은 1~2,000자로 입력해 주세요.".into());
    }
    if nonce.is_empty() || nonce.len() > 25 || !nonce.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return Err("메시지를 다시 준비해 주세요.".into());
    }
    let (value, _) = token()?.ok_or("설정의 Discord 탭에서 봇 토큰을 먼저 연결해 주세요.")?;
    deliver(&client()?, API, &value, &recipient_id, &content, &nonce).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;
    use std::io::{BufRead, BufReader, Read, Write};
    use std::net::TcpListener;
    use std::thread;

    fn fixture(replies: Vec<(u16, Value)>) -> (String, thread::JoinHandle<Vec<(String, Value)>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let thread = thread::spawn(move || {
            let mut requests = Vec::new();
            for (status, response) in replies {
                let (mut stream, _) = listener.accept().unwrap();
                stream
                    .set_read_timeout(Some(Duration::from_secs(3)))
                    .unwrap();
                let mut reader = BufReader::new(&stream);
                let mut start = String::new();
                reader.read_line(&mut start).unwrap();
                let mut len = None;
                let mut authenticated = false;
                for header in reader.by_ref().lines() {
                    let header = header.unwrap();
                    if header.is_empty() {
                        break;
                    }
                    let (key, value) = header.split_once(':').unwrap();
                    if key.eq_ignore_ascii_case("content-length") {
                        len = Some(value.trim().parse::<usize>().unwrap());
                    }
                    if key.eq_ignore_ascii_case("authorization") {
                        authenticated = value.trim() == "Bot fixture";
                    }
                }
                assert!(authenticated);
                let mut body = vec![0; len.unwrap()];
                reader.read_exact(&mut body).unwrap();
                requests.push((
                    start.trim_end().to_owned(),
                    serde_json::from_slice(&body).unwrap(),
                ));
                let body = response.to_string();
                write!(stream, "HTTP/1.1 {status} Mock\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}", body.len()).unwrap();
            }
            requests
        });
        (base, thread)
    }

    async fn send(base: &str) -> Result<String, String> {
        let http = Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(4))
            .build()
            .unwrap();
        deliver(
            &http,
            base,
            "fixture",
            "1234567890123456789",
            "테스트 @everyone",
            "draft1",
        )
        .await
    }

    #[tokio::test]
    async fn delivers_one_private_message_with_the_original_recipient_and_nonce() {
        let (base, wire) = fixture(vec![
            (
                200,
                json!({"id":"333","type":1,"recipients":[{"id":"1234567890123456789"}]}),
            ),
            (200, json!({"id":"444","channel_id":"333"})),
        ]);
        assert_eq!(send(&base).await.unwrap(), "444");
        assert_eq!(
            wire.join().unwrap(),
            vec![
                (
                    "POST /users/@me/channels HTTP/1.1".into(),
                    json!({"recipient_id":"1234567890123456789"})
                ),
                (
                    "POST /channels/333/messages HTTP/1.1".into(),
                    json!({"content":"테스트 @everyone","nonce":"draft1","enforce_nonce":true,"allowed_mentions":{"parse":[]}})
                ),
            ]
        );
    }

    #[tokio::test]
    async fn stops_if_the_dm_is_unavailable_or_not_an_individual_channel() {
        for (status, body, message) in [
            (403, json!({"code":50007}), "DM 수신 설정"),
            (401, json!({}), "봇 토큰"),
            (429, json!({}), "요청을 잠시 제한"),
            (200, json!({"id":"333","type":3}), "개인 DM"),
            (
                200,
                json!({"id":"333","type":1,"recipients":[{"id":"999"}]}),
                "수신자와 등록한 사용자 ID",
            ),
        ] {
            let (base, wire) = fixture(vec![(status, body)]);
            assert!(send(&base).await.unwrap_err().contains(message));
            assert_eq!(wire.join().unwrap().len(), 1);
        }
    }

    #[tokio::test]
    async fn never_reports_success_for_an_ambiguous_or_refused_post() {
        for (status, body, message) in [
            (403, json!({"code":50278}), "공유하는 서버"),
            (502, json!({}), "전송 결과를 확인하지 못했어요"),
            (200, json!({"id":"444","channel_id":"555"}), "전송 확인"),
        ] {
            let (base, wire) = fixture(vec![(200, json!({"id":"333","type":1})), (status, body)]);
            assert!(send(&base).await.unwrap_err().contains(message));
            assert_eq!(wire.join().unwrap().len(), 2);
        }
    }
}
