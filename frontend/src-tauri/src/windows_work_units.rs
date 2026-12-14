use std::collections::HashMap;
use std::io;
use std::mem::size_of;
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::time::Duration;
use windows::core::{GUID, PCWSTR};
use windows::Win32::Foundation::HANDLE;
use windows::Win32::System::Performance::{
    PerfCreateInstance, PerfDeleteInstance, PerfQueryCounterSetRegistrationInfo,
    PerfSetCounterSetInfo, PerfSetULongCounterValue, PerfStartProvider, PerfStopProvider,
    PERF_COUNTERSET_INFO, PERF_COUNTERSET_INSTANCE, PERF_COUNTERSET_MULTI_INSTANCES,
    PERF_COUNTER_INFO, PERF_REG_PROVIDER_GUID,
};

use crate::windows_process_group;

// This is the system-provided Work Unit counter set, shared with WebView2.
// https://learn.microsoft.com/en-us/windows/win32/perfctrs/using-workunit-perf-counters
const WORK_UNIT: GUID = GUID::from_u128(0xdd36a036_c923_4794_b696_70577630b5cf);
const APP_OWNER_PROCESS_ID: u32 = 1;
const HOST_PROCESS_ID: u32 = 2;
const RAW_DWORD_COUNTER: u32 = 0x00010000;

#[repr(C)]
struct CounterTemplate {
    info: PERF_COUNTERSET_INFO,
    counters: [PERF_COUNTER_INFO; 2],
}

fn check(code: u32) -> io::Result<()> {
    if code == 0 {
        Ok(())
    } else {
        Err(io::Error::from_raw_os_error(code as i32))
    }
}

struct WorkUnits {
    provider: HANDLE,
    next_id: u32,
    instances: HashMap<u32, Registration>,
}

struct Registration {
    instance: *mut PERF_COUNTERSET_INSTANCE,
    title: String,
}

impl WorkUnits {
    fn new() -> io::Result<Self> {
        let mut provider_id = GUID::default();
        let mut bytes_returned = 0;
        let provider_buffer = unsafe {
            std::slice::from_raw_parts_mut(
                (&mut provider_id as *mut GUID).cast::<u8>(),
                size_of::<GUID>(),
            )
        };
        check(unsafe {
            PerfQueryCounterSetRegistrationInfo(
                PCWSTR::null(),
                &WORK_UNIT,
                PERF_REG_PROVIDER_GUID,
                0,
                Some(provider_buffer),
                &mut bytes_returned,
            )
        })?;
        let mut provider = HANDLE::default();
        check(unsafe { PerfStartProvider(&provider_id, None, &mut provider) })?;
        let units = Self {
            provider,
            next_id: 1,
            instances: HashMap::new(),
        };
        let counter = |id, offset| PERF_COUNTER_INFO {
            CounterId: id,
            Type: RAW_DWORD_COUNTER,
            Size: size_of::<u32>() as u32,
            DetailLevel: 100,
            Offset: offset,
            ..Default::default()
        };
        let mut template = CounterTemplate {
            info: PERF_COUNTERSET_INFO {
                CounterSetGuid: WORK_UNIT,
                ProviderGuid: provider_id,
                NumCounters: 2,
                InstanceType: PERF_COUNTERSET_MULTI_INSTANCES,
            },
            counters: [
                counter(APP_OWNER_PROCESS_ID, 0),
                counter(HOST_PROCESS_ID, 4),
            ],
        };
        check(unsafe {
            PerfSetCounterSetInfo(
                provider,
                &mut template.info,
                size_of::<CounterTemplate>() as u32,
            )
        })?;
        Ok(units)
    }

    fn add(&mut self, owner: u32, pid: u32, title: &str) -> io::Result<()> {
        let id = self.next_id;
        self.next_id += 1;
        let name = format!("WorkUnit|{id}|{pid}|{owner}|{title}")
            .encode_utf16()
            .chain([0])
            .collect::<Vec<_>>();
        let instance =
            unsafe { PerfCreateInstance(self.provider, &WORK_UNIT, PCWSTR(name.as_ptr()), id) };
        if instance.is_null() {
            return Err(io::Error::last_os_error());
        }
        let values = check(unsafe {
            PerfSetULongCounterValue(self.provider, instance, APP_OWNER_PROCESS_ID, owner)
        })
        .and_then(|_| {
            check(unsafe {
                PerfSetULongCounterValue(self.provider, instance, HOST_PROCESS_ID, pid)
            })
        });
        if values.is_err() {
            unsafe { PerfDeleteInstance(self.provider, instance) };
            return values;
        }
        self.instances.insert(
            pid,
            Registration {
                instance,
                title: title.to_owned(),
            },
        );
        Ok(())
    }

    fn refresh(&mut self, jarvis_port: u16, ollama_port: u16) -> io::Result<()> {
        let owner = std::process::id();
        let processes = windows_process_group::list(jarvis_port, ollama_port)?;
        let visible: HashMap<_, _> = processes
            .iter()
            .filter_map(|process| {
                // WebView2 already registers its own Work Units with the same owner.
                if process.pid == owner || process.name.eq_ignore_ascii_case("msedgewebview2.exe") {
                    return None;
                }
                let title = if process.port == Some(jarvis_port) {
                    "이디스 Python 서버"
                } else if process.port == Some(ollama_port) {
                    "이디스 Ollama"
                } else {
                    &process.name
                };
                Some((process.pid, title))
            })
            .collect();
        self.sync(owner, visible)
    }

    fn sync(&mut self, owner: u32, visible: HashMap<u32, &str>) -> io::Result<()> {
        // A managed process can be registered before it opens its listening port.
        // Perflib fixes the instance name at creation, so replace it when its title changes.
        let obsolete: Vec<_> = self
            .instances
            .iter()
            .filter_map(|(&pid, registration)| {
                (visible.get(&pid).copied() != Some(registration.title.as_str())).then_some(pid)
            })
            .collect();
        for pid in obsolete {
            check(unsafe { PerfDeleteInstance(self.provider, self.instances[&pid].instance) })?;
            self.instances.remove(&pid);
        }
        for (pid, title) in visible {
            if !self.instances.contains_key(&pid) {
                self.add(owner, pid, title)?;
            }
        }
        Ok(())
    }
}

impl Drop for WorkUnits {
    fn drop(&mut self) {
        unsafe { PerfStopProvider(self.provider) };
    }
}

// Keeping the sender in Tauri state ties the reporting thread to the desktop app.
pub(super) struct Reporter {
    _alive: Sender<()>,
}

pub(super) fn start(jarvis_port: u16, ollama_port: u16) -> io::Result<Reporter> {
    let (alive, stop) = mpsc::channel();
    std::thread::Builder::new()
        .name("openjarvis-work-units".into())
        .spawn(move || {
            let mut units = match WorkUnits::new() {
                Ok(units) => units,
                Err(err) => {
                    eprintln!("Windows Work Unit counters are unavailable: {err}");
                    return;
                }
            };
            let mut reported_error = false;
            loop {
                match units.refresh(jarvis_port, ollama_port) {
                    Ok(()) => reported_error = false,
                    Err(err) if !reported_error => {
                        eprintln!("Could not refresh OpenJarvis Work Units: {err}");
                        reported_error = true;
                    }
                    Err(_) => {}
                }
                if !matches!(
                    stop.recv_timeout(Duration::from_secs(3)),
                    Err(RecvTimeoutError::Timeout)
                ) {
                    break;
                }
            }
        })?;
    Ok(Reporter { _alive: alive })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replaces_the_counter_when_a_process_gets_a_service_title() -> io::Result<()> {
        let mut units = match WorkUnits::new() {
            Ok(units) => units,
            Err(error) => {
                eprintln!("Work Unit counters are unavailable on this host: {error}");
                return Ok(());
            }
        };
        let pid = std::process::id();
        units.sync(pid, HashMap::from([(pid, "edith.exe")]))?;
        units.sync(pid, HashMap::from([(pid, "이디스 Python 서버")]))?;
        assert_eq!(units.instances[&pid].title, "이디스 Python 서버");
        assert_eq!(units.next_id, 3);
        units.sync(pid, HashMap::from([(pid, "이디스 Python 서버")]))?;
        assert_eq!(units.next_id, 3);
        units.sync(pid, HashMap::new())?;
        assert!(units.instances.is_empty());
        Ok(())
    }
}
