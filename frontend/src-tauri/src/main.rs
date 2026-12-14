// Prevents additional console window on Windows in release
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

#[cfg(windows)]
mod windows_python_worker;

fn main() {
    #[cfg(windows)]
    {
        if let Some(status) = windows_python_worker::run_if_requested() {
            std::process::exit(status);
        }

        // WebView2's D3D11 AV1 decoder can run out of frames with buffered video.
        // Select software video decoding before WebView2 starts its browser process.
        const WEBVIEW_ARGS: &str = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS";
        let mut args = std::env::var_os(WEBVIEW_ARGS).unwrap_or_default();
        args.push(" --disable-accelerated-video-decode");
        std::env::set_var(WEBVIEW_ARGS, args);
    }

    openjarvis_desktop::run();
}
