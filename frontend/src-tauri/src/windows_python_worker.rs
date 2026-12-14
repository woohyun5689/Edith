use std::ffi::{OsStr, OsString};
use std::os::windows::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use windows::core::{s, PCWSTR};
use windows::Win32::System::LibraryLoader::{
    GetProcAddress, LoadLibraryExW, LOAD_LIBRARY_SEARCH_DEFAULT_DIRS,
    LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR,
};

pub(super) fn run_if_requested() -> Option<i32> {
    let mut args = std::env::args_os().skip(1);
    if args.next().as_deref() != Some(OsStr::new("--python-worker")) {
        return None;
    }
    let result = match args.next() {
        Some(interpreter) => run_python(Path::new(&interpreter), args),
        None => Err("Python worker is missing its virtual environment interpreter path".into()),
    };
    Some(result.unwrap_or_else(|error| {
        eprintln!("Edith Python worker: {error}");
        1
    }))
}

fn run_python(
    interpreter: &Path,
    arguments: impl Iterator<Item = OsString>,
) -> Result<i32, Box<dyn std::error::Error>> {
    if !interpreter.is_absolute() || !interpreter.is_file() {
        return Err(format!("Invalid Python interpreter: {}", interpreter.display()).into());
    }
    let root = interpreter
        .parent()
        .and_then(Path::parent)
        .ok_or("The prepared interpreter must be inside a virtual environment")?;
    let config = std::fs::read_to_string(root.join("pyvenv.cfg"))?;
    let home = config
        .lines()
        .filter_map(|line| line.split_once('='))
        .find_map(|(key, value)| (key.trim() == "home").then(|| PathBuf::from(value.trim())))
        .ok_or("The virtual environment's Python home is missing")?;
    let python_dll = home.join("python3.dll");
    if !home.is_absolute() || !python_dll.is_file() {
        return Err(format!("Python runtime was not found at {}", python_dll.display()).into());
    }

    // Match the Windows virtual environment launcher's interpreter selection.
    // The worker runs before Tauri or any application threads are initialized.
    std::env::set_var("__PYVENV_LAUNCHER__", interpreter);
    let dll_path = wide(python_dll.as_os_str());
    let library = unsafe {
        LoadLibraryExW(
            PCWSTR(dll_path.as_ptr()),
            None,
            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS,
        )
    }?;
    let entry = unsafe { GetProcAddress(library, s!("Py_Main")) }
        .ok_or("Python runtime has no Py_Main entry point")?;
    // Py_Main is part of the Python stable ABI and we keep its DLL loaded until the worker exits.
    let py_main: unsafe extern "C" fn(i32, *mut *mut u16) -> i32 =
        unsafe { std::mem::transmute(entry) };
    let mut args: Vec<_> = std::iter::once(interpreter.as_os_str().to_os_string())
        .chain(arguments)
        .map(|arg| wide(&arg))
        .collect();
    let argc = i32::try_from(args.len())?;
    let mut argv: Vec<_> = args.iter_mut().map(|arg| arg.as_mut_ptr()).collect();
    argv.push(std::ptr::null_mut());
    Ok(unsafe { py_main(argc, argv.as_mut_ptr()) })
}

fn wide(value: &OsStr) -> Vec<u16> {
    value.encode_wide().chain([0]).collect()
}
