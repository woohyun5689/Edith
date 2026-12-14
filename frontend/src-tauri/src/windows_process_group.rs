use std::collections::{HashMap, HashSet};
use std::io;
use std::mem::{offset_of, size_of};
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::path::PathBuf;
use std::sync::Mutex;
use tokio::process::{Child, Command};
use windows::core::PCWSTR;
use windows::Win32::Foundation::{ERROR_INSUFFICIENT_BUFFER, FILETIME, HANDLE};
use windows::Win32::NetworkManagement::IpHelper::{
    GetExtendedTcpTable, MIB_TCPROW_OWNER_PID, TCP_TABLE_OWNER_PID_LISTENER,
};
use windows::Win32::Networking::WinSock::AF_INET;
use windows::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, Thread32First, Thread32Next,
    PROCESSENTRY32W, TH32CS_SNAPPROCESS, TH32CS_SNAPTHREAD, THREADENTRY32,
};
use windows::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectBasicProcessIdList,
    JobObjectExtendedLimitInformation, QueryInformationJobObject, SetInformationJobObject,
    JOBOBJECT_BASIC_PROCESS_ID_LIST, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows::Win32::System::Threading::{
    GetProcessTimes, OpenProcess, OpenThread, ResumeThread, CREATE_NO_WINDOW, CREATE_SUSPENDED,
    PROCESS_QUERY_LIMITED_INFORMATION, THREAD_SUSPEND_RESUME,
};

use crate::JarvisProcess;

static JOB: Mutex<Option<Job>> = Mutex::new(None);

fn owned(handle: HANDLE) -> OwnedHandle {
    // Callers pass newly acquired Win32 handles, each with a single owner.
    unsafe { OwnedHandle::from_raw_handle(handle.0) }
}

fn handle(owned: &OwnedHandle) -> HANDLE {
    HANDLE(owned.as_raw_handle())
}

struct Job(OwnedHandle);

impl Job {
    fn new() -> io::Result<Self> {
        let job = owned(unsafe { CreateJobObjectW(None, PCWSTR::null()) }?);
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        unsafe {
            SetInformationJobObject(
                handle(&job),
                JobObjectExtendedLimitInformation,
                (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )?;
        }
        Ok(Self(job))
    }

    fn spawn(&self, command: &mut Command) -> io::Result<Child> {
        // Assign before the launcher can start a Python interpreter or another child.
        command.creation_flags((CREATE_NO_WINDOW | CREATE_SUSPENDED).0);
        let mut child = command.spawn()?;
        if let Err(error) = self.attach_and_resume(&child) {
            let _ = child.start_kill();
            return Err(error);
        }
        Ok(child)
    }

    fn attach_and_resume(&self, child: &Child) -> io::Result<()> {
        let pid = child
            .id()
            .ok_or_else(|| io::Error::other("missing child PID"))?;
        let process = child
            .raw_handle()
            .ok_or_else(|| io::Error::other("missing child process handle"))?;
        let thread = primary_thread(pid)?;
        unsafe { AssignProcessToJobObject(handle(&self.0), HANDLE(process)) }?;
        if unsafe { ResumeThread(handle(&thread)) } == u32::MAX {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    fn pids(&self) -> io::Result<Vec<u32>> {
        let header = offset_of!(JOBOBJECT_BASIC_PROCESS_ID_LIST, ProcessIdList);
        let mut capacity = 16;
        loop {
            let bytes = header + capacity * size_of::<usize>();
            let mut buffer = vec![0usize; bytes.div_ceil(size_of::<usize>())];
            let result = unsafe {
                QueryInformationJobObject(
                    Some(handle(&self.0)),
                    JobObjectBasicProcessIdList,
                    buffer.as_mut_ptr().cast(),
                    bytes as u32,
                    None,
                )
            };
            let list = unsafe { &*buffer.as_ptr().cast::<JOBOBJECT_BASIC_PROCESS_ID_LIST>() };
            let assigned = list.NumberOfAssignedProcesses as usize;
            if assigned > capacity {
                capacity = assigned.max(capacity * 2);
                continue;
            }
            result?;
            let count = (list.NumberOfProcessIdsInList as usize).min(capacity);
            let start = unsafe { buffer.as_ptr().cast::<u8>().add(header).cast::<usize>() };
            let ids = unsafe { std::slice::from_raw_parts(start, count) };
            return Ok(ids.iter().map(|&id| id as u32).collect());
        }
    }
}

fn primary_thread(pid: u32) -> io::Result<OwnedHandle> {
    let snapshot = owned(unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0) }?);
    let mut entry = THREADENTRY32 {
        dwSize: size_of::<THREADENTRY32>() as u32,
        ..Default::default()
    };
    unsafe { Thread32First(handle(&snapshot), &mut entry) }?;
    loop {
        if entry.th32OwnerProcessID == pid {
            return Ok(owned(unsafe {
                OpenThread(THREAD_SUSPEND_RESUME, false, entry.th32ThreadID)
            }?));
        }
        entry.dwSize = size_of::<THREADENTRY32>() as u32;
        if unsafe { Thread32Next(handle(&snapshot), &mut entry) }.is_err() {
            return Err(io::Error::new(
                io::ErrorKind::NotFound,
                "child thread not found",
            ));
        }
    }
}

pub(super) fn spawn(command: &mut Command) -> io::Result<Child> {
    let mut state = JOB
        .lock()
        .map_err(|_| io::Error::other("OpenJarvis job lock failed"))?;
    match state.as_ref() {
        Some(job) => job.spawn(command),
        None => state.insert(Job::new()?).spawn(command),
    }
}

pub(super) fn stop() {
    // Closing the job also stops grandchildren after their original launcher exits.
    let mut state = JOB.lock().unwrap_or_else(|err| err.into_inner());
    *state = None;
}

struct Process {
    name: String,
    parent: u32,
}

fn process_snapshot() -> io::Result<HashMap<u32, Process>> {
    let snapshot = owned(unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) }?);
    let mut entry = PROCESSENTRY32W {
        dwSize: size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    unsafe { Process32FirstW(handle(&snapshot), &mut entry) }?;
    let mut processes = HashMap::new();
    loop {
        let end = entry
            .szExeFile
            .iter()
            .position(|&c| c == 0)
            .unwrap_or(entry.szExeFile.len());
        processes.insert(
            entry.th32ProcessID,
            Process {
                name: String::from_utf16_lossy(&entry.szExeFile[..end]),
                parent: entry.th32ParentProcessID,
            },
        );
        if unsafe { Process32NextW(handle(&snapshot), &mut entry) }.is_err() {
            return Ok(processes);
        }
    }
}

fn creation_time(pid: u32) -> Option<u64> {
    let process =
        owned(unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) }.ok()?);
    let (mut created, mut exited, mut kernel, mut user) = (
        FILETIME::default(),
        FILETIME::default(),
        FILETIME::default(),
        FILETIME::default(),
    );
    unsafe {
        GetProcessTimes(
            handle(&process),
            &mut created,
            &mut exited,
            &mut kernel,
            &mut user,
        )
    }
    .ok()?;
    Some((u64::from(created.dwHighDateTime) << 32) | u64::from(created.dwLowDateTime))
}

fn is_child(parent: u32, child: u32) -> bool {
    // A parent PID in a Toolhelp snapshot can already have been reused.
    matches!((creation_time(parent), creation_time(child)), (Some(parent), Some(child)) if parent <= child)
}

fn include_descendants(
    processes: &HashMap<u32, Process>,
    members: &mut HashSet<u32>,
    matches_name: impl Fn(&str) -> bool,
) {
    loop {
        let descendants: Vec<_> = processes
            .iter()
            .filter_map(|(&pid, process)| {
                (matches_name(&process.name)
                    && members.contains(&process.parent)
                    && !members.contains(&pid)
                    && is_child(process.parent, pid))
                .then_some(pid)
            })
            .collect();
        if descendants.is_empty() {
            return;
        }
        members.extend(descendants);
    }
}

fn is_python(name: &str) -> bool {
    name.eq_ignore_ascii_case("python.exe") || name.eq_ignore_ascii_case("pythonw.exe")
}

fn is_ollama(name: &str) -> bool {
    name.eq_ignore_ascii_case("ollama.exe") || name.eq_ignore_ascii_case("ollama_llama_server.exe")
}

fn local_listeners() -> HashMap<u16, u32> {
    let mut bytes = 0;
    let query = |buffer, size| unsafe {
        GetExtendedTcpTable(
            buffer,
            size,
            false,
            u32::from(AF_INET.0),
            TCP_TABLE_OWNER_PID_LISTENER,
            0,
        )
    };
    if query(None, &mut bytes) != ERROR_INSUFFICIENT_BUFFER.0 {
        return HashMap::new();
    }
    // New listeners can appear between the size and data queries.
    for _ in 0..3 {
        let mut buffer = vec![0u32; (bytes as usize).div_ceil(size_of::<u32>())];
        match query(Some(buffer.as_mut_ptr().cast()), &mut bytes) {
            0 => {
                let max_rows = (buffer.len().saturating_sub(1) * size_of::<u32>())
                    / size_of::<MIB_TCPROW_OWNER_PID>();
                let count = (buffer[0] as usize).min(max_rows);
                let rows = unsafe {
                    std::slice::from_raw_parts(
                        buffer.as_ptr().add(1).cast::<MIB_TCPROW_OWNER_PID>(),
                        count,
                    )
                };
                return rows
                    .iter()
                    .filter(|row| {
                        matches!(row.dwLocalAddr.to_ne_bytes(), [127, 0, 0, 1] | [0, 0, 0, 0])
                    })
                    .map(|row| (u16::from_be(row.dwLocalPort as u16), row.dwOwningPid))
                    .collect();
            }
            error if error == ERROR_INSUFFICIENT_BUFFER.0 => continue,
            _ => break,
        }
    }
    HashMap::new()
}

fn recorded_jarvis_pid() -> Option<u32> {
    let runtime = std::env::var_os("OPENJARVIS_HOME")
        .filter(|path| !path.is_empty())
        .map(PathBuf::from)
        .or_else(|| {
            std::env::var_os("XDG_DATA_HOME").map(|path| PathBuf::from(path).join("openjarvis"))
        })
        .unwrap_or_else(|| PathBuf::from(crate::home_dir()).join(".openjarvis"));
    std::fs::read_to_string(runtime.join("server.pid"))
        .ok()?
        .trim()
        .parse()
        .ok()
}

pub(super) fn list(jarvis_port: u16, ollama_port: u16) -> io::Result<Vec<JarvisProcess>> {
    let mut managed: HashSet<u32> = {
        let state = JOB
            .lock()
            .map_err(|_| io::Error::other("OpenJarvis job lock failed"))?;
        match state.as_ref() {
            Some(job) => job.pids()?.into_iter().collect(),
            None => HashSet::new(),
        }
    };
    let root = std::process::id();
    managed.insert(root);
    let processes = process_snapshot()?;
    // The job is the authority for processes we start. The WebView runtime also
    // starts helpers for the desktop shell, outside that job.
    include_descendants(&processes, &mut managed, |name| {
        name.eq_ignore_ascii_case("msedgewebview2.exe")
    });

    let listeners = local_listeners();
    let recorded_pid = recorded_jarvis_pid();
    let uses_ollama = !matches!(
        crate::read_configured_inference_config().map(|config| config.kind),
        Some(crate::SourceKind::Custom)
    );
    let jarvis_listener = listeners
        .get(&jarvis_port)
        .copied()
        .filter(|pid| managed.contains(pid) || recorded_pid == Some(*pid));
    let mut ports = HashMap::new();
    let mut connected = HashSet::new();
    for port in [jarvis_port, ollama_port] {
        let Some(&pid) = listeners.get(&port) else {
            continue;
        };
        let Some(process) = processes.get(&pid) else {
            continue;
        };
        let name = process.name.to_ascii_lowercase();
        if port == ollama_port
            && (name != "ollama.exe" || !uses_ollama || jarvis_listener.is_none())
        {
            continue;
        }
        if port == jarvis_port && jarvis_listener != Some(pid) {
            continue;
        }
        ports.insert(pid, port);
        if !managed.contains(&pid) {
            // A linked service can open a normal browser or another independent
            // program. Only its engine or interpreter helpers are linked here.
            let mut service = HashSet::from([pid]);
            let helper: fn(&str) -> bool = if port == ollama_port {
                is_ollama
            } else {
                is_python
            };
            include_descendants(&processes, &mut service, helper);
            connected.extend(service);
            // A virtualenv Python shim starts the interpreter holding the socket.
            if let Some(parent) = processes.get(&process.parent) {
                if port == jarvis_port && is_python(&parent.name) && is_child(process.parent, pid) {
                    connected.insert(process.parent);
                }
            }
        }
    }

    let mut rows: Vec<_> = processes
        .into_iter()
        .filter_map(|(pid, process)| {
            let kind = if pid == root {
                "app"
            } else if managed.contains(&pid) {
                "managed"
            } else if connected.contains(&pid) {
                "connected"
            } else {
                return None;
            };
            Some(JarvisProcess {
                pid,
                name: process.name,
                kind,
                port: ports.get(&pid).copied(),
            })
        })
        .collect();
    rows.sort_unstable_by_key(|row| (row.kind, row.port.is_none(), row.pid));
    Ok(rows)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;
    use windows::Win32::Foundation::WAIT_OBJECT_0;
    use windows::Win32::System::Threading::{WaitForSingleObject, PROCESS_SYNCHRONIZE};

    #[test]
    fn job_test_launcher() {
        let Ok(mode) = std::env::var("OPENJARVIS_JOB_TEST_MODE") else {
            return;
        };
        if mode == "leaf" {
            std::thread::sleep(Duration::from_secs(25));
        } else {
            let mut child = std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "windows_process_group::tests::job_test_launcher"])
                .env("OPENJARVIS_JOB_TEST_MODE", "leaf")
                .spawn()
                .unwrap();
            child.wait().unwrap();
        }
    }

    #[tokio::test]
    async fn job_tracks_and_stops_a_process_started_by_its_child() {
        let job = Job::new().unwrap();
        let mut cmd = Command::new(std::env::current_exe().unwrap());
        cmd.args(["--exact", "windows_process_group::tests::job_test_launcher"])
            .env("OPENJARVIS_JOB_TEST_MODE", "launcher")
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null());
        let mut launcher = job.spawn(&mut cmd).unwrap();
        let launcher_pid = launcher.id().unwrap();
        let mut grandchild = None;
        for _ in 0..100 {
            grandchild = job
                .pids()
                .unwrap()
                .into_iter()
                .find(|pid| *pid != launcher_pid);
            if grandchild.is_some() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        let grandchild = grandchild.expect("the new child should inherit the job");
        let process =
            owned(unsafe { OpenProcess(PROCESS_SYNCHRONIZE, false, grandchild) }.unwrap());
        drop(job);
        assert_eq!(
            unsafe { WaitForSingleObject(handle(&process), 2000) },
            WAIT_OBJECT_0
        );
        tokio::time::timeout(Duration::from_secs(2), launcher.wait())
            .await
            .expect("the launcher should exit after its job closes")
            .unwrap();
    }
}
