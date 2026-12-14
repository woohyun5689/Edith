use std::collections::{HashMap, HashSet};
use std::os::windows::io::{FromRawHandle, OwnedHandle};
use std::ptr;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::thread;
use std::time::Duration;

use windows::core::{Interface, Result, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::S_OK;
use windows::Win32::Media::Audio::{
    eRender, IAudioSessionControl2, IAudioSessionManager2, IMMDeviceEnumerator, MMDeviceEnumerator,
    DEVICE_STATE_ACTIVE,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_ALL,
    COINIT_MULTITHREADED,
};
use windows::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};

pub(crate) struct AudioSessionMonitor {
    // Dropping the app state disconnects the channel and wakes the worker.
    _lifetime: Sender<()>,
}

impl AudioSessionMonitor {
    pub(crate) fn start(display_name: String) -> std::io::Result<Self> {
        let mut icon_path = std::env::current_exe()?.into_os_string();
        // Tauri embeds the Windows app icon under resource ID 32512.
        icon_path.push(",-32512");
        let (lifetime, stop) = mpsc::channel();
        thread::Builder::new()
            .name("windows-audio-sessions".into())
            .spawn(move || {
                let result =
                    unsafe { CoInitializeEx(None, COINIT_MULTITHREADED).ok() }.and_then(|()| {
                        let result = monitor_sessions(
                            &HSTRING::from(display_name),
                            &HSTRING::from(icon_path),
                            stop,
                        );
                        unsafe { CoUninitialize() };
                        result
                    });
                if let Err(err) = result {
                    eprintln!("Could not monitor Windows audio sessions: {err}");
                }
            })?;
        Ok(Self {
            _lifetime: lifetime,
        })
    }
}

fn monitor_sessions(display_name: &HSTRING, icon_path: &HSTRING, stop: Receiver<()>) -> Result<()> {
    let devices: IMMDeviceEnumerator =
        unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)? };
    loop {
        // Refresh the process tree and active output devices as WebView2 and Windows recreate sessions.
        if let Ok(processes) = webview_processes() {
            if !processes.is_empty() {
                let _ = label_sessions(&devices, &processes, display_name, icon_path);
            }
        }
        if stop.recv_timeout(Duration::from_secs(2)) != Err(RecvTimeoutError::Timeout) {
            return Ok(());
        }
    }
}

fn webview_processes() -> Result<HashSet<u32>> {
    let snapshot = unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)? };
    let _snapshot_owner = unsafe { OwnedHandle::from_raw_handle(snapshot.0) };
    let mut entry = PROCESSENTRY32W {
        dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    let mut children: HashMap<u32, Vec<u32>> = HashMap::new();
    unsafe { Process32FirstW(snapshot, &mut entry)? };
    loop {
        let name_end = entry
            .szExeFile
            .iter()
            .position(|&ch| ch == 0)
            .unwrap_or(entry.szExeFile.len());
        let name = String::from_utf16_lossy(&entry.szExeFile[..name_end]);
        if name.eq_ignore_ascii_case("msedgewebview2.exe") {
            children
                .entry(entry.th32ParentProcessID)
                .or_default()
                .push(entry.th32ProcessID);
        }
        if unsafe { Process32NextW(snapshot, &mut entry) }.is_err() {
            break;
        }
    }

    let mut processes = HashSet::new();
    let mut parents = vec![std::process::id()];
    while let Some(parent) = parents.pop() {
        if let Some(webviews) = children.remove(&parent) {
            processes.extend(webviews.iter().copied());
            parents.extend(webviews);
        }
    }
    Ok(processes)
}

fn label_sessions(
    devices: &IMMDeviceEnumerator,
    processes: &HashSet<u32>,
    display_name: &HSTRING,
    icon_path: &HSTRING,
) -> Result<()> {
    let outputs = unsafe { devices.EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)? };
    for index in 0..unsafe { outputs.GetCount()? } {
        let Ok(sessions) = (unsafe {
            outputs
                .Item(index)
                .and_then(|device| device.Activate::<IAudioSessionManager2>(CLSCTX_ALL, None))
                .and_then(|manager| manager.GetSessionEnumerator())
        }) else {
            continue;
        };
        let Ok(count) = (unsafe { sessions.GetCount() }) else {
            continue;
        };
        for index in 0..count {
            let Ok(session) = (unsafe { sessions.GetSession(index) }) else {
                continue;
            };
            let Ok(owner) = session.cast::<IAudioSessionControl2>() else {
                continue;
            };
            let mut pid = 0;
            // S_OK identifies sessions with one owning process, even though the wrapper also accepts success codes for shared sessions.
            let status = unsafe { (owner.vtable().GetProcessId)(owner.as_raw(), &mut pid) };
            if status != S_OK || !processes.contains(&pid) {
                continue;
            }
            unsafe {
                if !property_matches(session.GetDisplayName(), display_name) {
                    let _ = session.SetDisplayName(PCWSTR(display_name.as_ptr()), ptr::null());
                }
                if !property_matches(session.GetIconPath(), icon_path) {
                    let _ = session.SetIconPath(PCWSTR(icon_path.as_ptr()), ptr::null());
                }
            }
        }
    }
    Ok(())
}

fn property_matches(current: Result<PWSTR>, expected: &HSTRING) -> bool {
    let Ok(current) = current else { return false };
    let matches = !current.is_null() && unsafe { current.as_wide() == &expected[..] };
    unsafe { CoTaskMemFree(Some(current.as_ptr().cast())) };
    matches
}
