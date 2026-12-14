//! Windows installer layout. Source builds keep their existing launcher and configuration.
use std::{env, fs, io, path::PathBuf};

pub fn bundled() -> bool {
    cfg!(target_os = "windows") && option_env!("EDITH_WINDOWS_BUNDLE") == Some("1")
}

pub fn config_dir() -> PathBuf {
    if bundled() {
        if let Some(home) = env::var_os("OPENJARVIS_HOME") {
            return PathBuf::from(home);
        }
    }
    PathBuf::from(super::home_dir()).join(".openjarvis")
}

pub fn configure() -> io::Result<()> {
    let mut root = env::current_exe()?;
    root.pop();
    let python = root.join("runtime/python.exe");
    for item in [&python, &root.join("pyproject.toml"), &root.join("src/openjarvis/__init__.py")] {
        fs::metadata(item)?;
    }
    let profile = PathBuf::from(env::var_os("LOCALAPPDATA").ok_or_else(|| {
        io::Error::new(io::ErrorKind::NotFound, "LOCALAPPDATA is missing")
    })?).join("Edith");
    let config = profile.join("config");
    fs::create_dir_all(&config)?;
    let drive = PathBuf::from(r"D:\openJavis");
    let storage = if drive.is_dir() { drive } else { profile.clone() };
    let cache = storage.join("cache");
    env::set_var("OPENJARVIS_ROOT", &root);
    env::set_var("OPENJARVIS_PREPARED_PYTHON", python);
    env::set_var("OPENJARVIS_HOME", &config);
    env::set_var("OPENJARVIS_CONFIG", config.join("config.toml"));
    env::set_var("OPENJARVIS_PET_STATE_DIR", profile.join("preferences"));
    env::set_var("WEBVIEW2_USER_DATA_FOLDER", profile.join("webview"));
    env::set_var("PYTHONDONTWRITEBYTECODE", "1");
    env::set_var("PYTHONNOUSERSITE", "1");
    env::remove_var("PYTHONHOME");
    env::remove_var("PYTHONPATH");
    env::remove_var("__PYVENV_LAUNCHER__");
    if env::var_os("OLLAMA_MODELS").is_none() && storage != profile {
        env::set_var("OLLAMA_MODELS", storage.join("Ollama/models"));
    }
    for (key, path) in [
        ("HF_HOME", cache.join("huggingface")),
        ("HF_HUB_CACHE", cache.join("huggingface/hub")),
        ("HF_XET_CACHE", cache.join("huggingface/xet")),
        ("HF_ASSETS_CACHE", cache.join("huggingface/assets")),
        ("TORCH_HOME", cache.join("torch")),
        ("OPENJARVIS_SOHEE_CACHE", profile.join("sohee-audio")),
        ("OPENJARVIS_SOHEE_PYTHON", cache.join("openjarvis-pet/sohee-env/Scripts/python.exe")),
        ("OPENJARVIS_SOHEE_MODEL", storage.join("models/speech/Qwen3-TTS-12Hz-1.7B-CustomVoice")),
    ] {
        if env::var_os(key).is_none() {
            env::set_var(key, path);
        }
    }
    Ok(())
}
