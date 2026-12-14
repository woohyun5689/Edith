# 이디스 (Edith)

**한국어로 말하거나 입력하면 내 PC에서 답하는 Windows 데스크톱 AI 비서입니다.** [OpenJarvis](https://github.com/open-jarvis/OpenJarvis)를 기반으로 한국어 대화, 음성 호출, 데스크톱 펫, 일정과 메일 확인 기능을 한 화면에 모았습니다.

**[Windows x64 설치 파일 받기](https://github.com/woohyun5689/Edith/releases/download/v1.0.1/Edith-1.0.1-windows-x64-setup.exe)** · [릴리즈와 무결성 확인](https://github.com/woohyun5689/Edith/releases/tag/v1.0.1) · [음성 포함 시연 보기](https://github.com/woohyun5689/Edith/releases/download/v1.0.1/Edith-voice-demo-ko.mp4)

[빌드 없이 설치하기](#빌드-없이-설치하기) · [실행 화면](#실행-화면) · [주요 기능](#주요-기능) · [소스에서 빌드하기](#소스에서-빌드하기) · [첫 대화](#실행과-첫-대화) · [문제 해결](#문제-해결)

## 음성 대화 시연

**“이디스, 우주에 가면 소리가 들릴까?”** 이디스가 한국어 질문을 인식하고 로컬 모델로 답한 뒤 소희 목소리로 읽어 줍니다.

[![이디스 음성 대화 무음 미리보기. 클릭하면 음성이 포함된 MP4를 받습니다.](docs/media/edith-voice-preview.gif)](https://github.com/woohyun5689/Edith/releases/download/v1.0.1/Edith-voice-demo-ko.mp4)

**[소리와 함께 보기 · MP4, 20초](https://github.com/woohyun5689/Edith/releases/download/v1.0.1/Edith-voice-demo-ko.mp4)**

미리보기는 무음입니다. 시연용 합성 음성을 마이크 입력으로 사용해 실제 음성 인식, Qwen3.5 4B의 응답과 [소희 음성](#소희-음성-설정) 재생을 녹화했습니다. 자막을 넣고 응답 대기 시간을 줄였습니다.

## 빌드 없이 설치하기

Windows 11 x64용입니다. 설치 파일에 이디스 앱과 Python 백엔드가 포함되어 있어 Git, Python, Node.js, Rust를 따로 설치할 필요가 없습니다.

1. **로컬 대화**를 사용하려면 [Ollama for Windows](https://ollama.com/download/windows)를 설치하세요. [Microsoft Edge WebView2 런타임](https://developer.microsoft.com/microsoft-edge/webview2/)이 없는 PC는 함께 설치하세요.
2. [Edith 1.0.1 설치 파일](https://github.com/woohyun5689/Edith/releases/download/v1.0.1/Edith-1.0.1-windows-x64-setup.exe)을 받아 실행합니다. 새 폴더를 지정하세요. 앱을 설치하면 약 2.16GB를 사용합니다. 설치 중 임시 공간과 대화 모델용 공간도 필요합니다.
3. 시작 메뉴나 바탕화면에서 **이디스 (Edith)**를 엽니다. 처음에는 **Local Ollama → Use Ollama and continue**를 선택합니다. 기존 대화 모델을 찾지 못하면 모델을 다운로드합니다.
4. [첫 대화](#실행과-첫-대화)로 동작을 확인하세요. 소희 음성과 Google 연동은 선택 사항입니다.

설치 파일에는 코드 서명이 없어 Windows에서 게시자를 확인할 수 없다고 표시할 수 있습니다. [릴리즈의 SHA256SUMS.txt](https://github.com/woohyun5689/Edith/releases/download/v1.0.1/SHA256SUMS.txt)와 아래 명령의 결과를 비교할 수 있습니다. 다운로드한 폴더에서 PowerShell을 여세요.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\Edith-1.0.1-windows-x64-setup.exe
```

**설치판 설정 파일**은 `%LOCALAPPDATA%\Edith\config\config.toml`입니다. [채팅 도구 설정](#채팅-도구-설정)을 적용할 때 이 파일을 사용하세요. 제거하려면 트레이에서 **이디스 완전히 종료**를 선택한 뒤 Windows **설정 → 앱 → 설치된 앱**에서 제거하세요. 사용자 설정과 모델은 유지됩니다.

## 실행 화면

| 음성 콘솔과 대화 내역 | 마이크와 답변 읽기 설정 |
| --- | --- |
| [![이디스 음성 콘솔, 하드웨어 사용량과 대화 내역](docs/media/edith-console.png)](docs/media/edith-console.png) | [![호출어, 마이크, 답변 자동 읽기와 목소리 미리 듣기](docs/media/edith-settings.png)](docs/media/edith-settings.png) |

이미지를 누르면 원본 크기로 볼 수 있습니다. 개인 계정에 연결하지 않은 시연용 환경에서 실행 화면을 캡처했습니다.

## 주요 기능

| 기능 | 이렇게 사용해 보세요 |
| --- | --- |
| 한국어 대화 | 키보드나 마이크로 질문하세요. 로컬 대화는 Ollama와 내려받은 모델로 실행할 수 있습니다. |
| 음성 호출과 답변 읽기 | “이디스, 지금 몇 시야?”처럼 호출어와 질문을 이어서 말하세요. 원하는 마이크를 고르고 답변을 음성으로 들을 수 있습니다. |
| 손바닥 호출과 데스크톱 펫 | 카메라 앞에 손바닥을 펴서 음성 입력을 시작하거나, 작은 펫과 자막을 바탕화면에 띄워 두세요. |
| 일정과 메일 | Google 계정을 연결하면 Gmail, 캘린더, Drive 파일을 확인할 수 있습니다. 네이버 메일과 일정도 별도로 연결할 수 있습니다. |
| 계산과 검색 | [채팅 도구](#채팅-도구-설정)를 켜면 `/계산 12500 * 3`, `/날씨 서울` 같은 명령을 쓸 수 있습니다. |
| 뉴스와 미디어 | 대시보드에서 뉴스 헤드라인을 확인하고 YouTube 영상을 재생하세요. |
| PC 상태와 게임 모드 | 성능 패널에서 자원 사용량을 확인하세요. 게임 모드를 지원하는 환경에서는 대화 처리를 CPU로 전환해 GPU 부하를 줄일 수 있습니다. |

로컬 대화에는 유료 API 키가 필요하지 않습니다. 첫 설치와 모델 다운로드에는 인터넷 연결이 필요합니다. 웹 검색, 뉴스, YouTube, 외부 계정 연동은 해당 서비스와 통신합니다.

## 소스에서 빌드하기

설치판을 사용한다면 이 단계를 건너뛰세요. 직접 코드를 변경하거나 빌드하려는 분을 위한 **Windows 11 x64와 PowerShell** 기준 안내입니다. 이미 소스에서 빌드했다면 [실행 명령](#실행과-첫-대화)부터 확인하세요.

### 1. 개발 도구 준비

| 도구 | 준비할 내용 |
| --- | --- |
| [Git](https://git-scm.com/downloads/win)과 [uv](https://docs.astral.sh/uv/getting-started/installation/) | 저장소를 복제하고 Python 3.12 가상환경을 만듭니다. Python 3.12가 없으면 아래 `uv sync` 명령으로 받을 수 있습니다. |
| [Node.js](https://nodejs.org/en/download) | 22.22 이상을 사용하세요. 아래 명령은 [프로젝트 지정 버전](frontend/package.json)인 npm 11.19.0을 `npx.cmd`로 실행합니다. |
| [Windows 빌드 도구](https://v2.tauri.app/start/prerequisites/) | Visual Studio Build Tools의 **C++를 사용한 데스크톱 개발**, Windows SDK, Microsoft Edge WebView2 런타임을 준비하세요. |
| [Rust](https://rustup.rs/) | rustup으로 Windows x64용 stable MSVC 도구 모음을 설치하세요. |
| [Ollama](https://docs.ollama.com/windows) | 이 안내에서는 Windows x64용 `ollama-windows-amd64.zip`을 사용합니다. 아래 폴더를 만든 뒤 압축을 풉니다. |

도구를 설치한 뒤 새 PowerShell 창을 열고 아래 단계를 **같은 창에서 순서대로** 실행하세요. [실행 스크립트](scripts/windows/start-edith.cmd)가 `D:\openJavis`를 기준으로 경로를 찾으므로 폴더 이름을 그대로 사용하세요.

### 2. 저장 위치 설정과 소스 복제

```powershell
$ErrorActionPreference = 'Stop'
$base = 'D:\openJavis'
$repo = "$base\development\OpenJarvis-pet"
$cache = "$base\cache\openjarvis-pet"
$release = "$base\releases\edith-windows-x64"
$runtime = "$base\outputs\OpenJarvis-pet-preview\runtime"

$dirs = @(
    "$base\development", "$base\OpenJarvis", "$base\Ollama\models",
    "$cache\temp", $release, "$runtime\openjarvis",
    "$runtime\preferences", "$runtime\webview"
)
New-Item -ItemType Directory -Force -Path $dirs | Out-Null

$env:TEMP = "$cache\temp"
$env:TMP = $env:TEMP
$env:UV_CACHE_DIR = "$cache\uv"
$env:UV_PYTHON_INSTALL_DIR = "$cache\python-install"
$env:CARGO_HOME = "$cache\cargo"
$env:RUSTUP_TOOLCHAIN = 'stable'
$env:NPM_CONFIG_CACHE = "$cache\npm"
$env:OLLAMA_MODELS = "$base\Ollama\models"
$env:HF_HOME = "$base\cache\huggingface"
$env:HF_HUB_CACHE = "$env:HF_HOME\hub"
$env:HF_XET_CACHE = "$env:HF_HOME\xet"
$env:TORCH_HOME = "$base\cache\torch"

git clone https://github.com/woohyun5689/Edith.git $repo
if ($LASTEXITCODE -ne 0) { throw '저장소 복제 실패' }
Set-Location -LiteralPath $repo
```

[Ollama Windows 배포 파일](https://github.com/ollama/ollama/releases)을 `D:\openJavis\OpenJarvis`에 풉니다. `ollama.exe`와 `lib` 폴더가 나란히 있어야 합니다. 이미 이 경로에 설치했다면 기존 파일을 사용하세요.

```powershell
Test-Path -LiteralPath "$base\OpenJarvis\ollama.exe"
Test-Path -LiteralPath "$base\OpenJarvis\lib"
```

두 명령 모두 `True`를 반환하면 다음 단계로 진행하세요. 이미 다른 Ollama 서버가 실행 중이라면 [모델 저장 위치 확인](#문제-해결)을 먼저 읽어 주세요.

### 3. Python 백엔드 설치

[프로젝트의 Python 의존성](pyproject.toml)과 로컬 Rust 확장을 `.venv`에 함께 설치합니다. 첫 설치에는 패키지 다운로드와 컴파일 시간이 걸립니다.

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$repo\.venv"
$env:CARGO_TARGET_DIR = "$cache\python-target"
uv sync --locked --python 3.12 --extra desktop --extra inference-cloud --extra inference-google --group desktop-native
if ($LASTEXITCODE -ne 0) { throw '백엔드 설치 실패' }

& "$repo\.venv\Scripts\python.exe" -c "import openjarvis, openjarvis_rust, fastapi, faster_whisper"
if ($LASTEXITCODE -ne 0) { throw '백엔드 모듈 확인 실패' }
```

### 4. 화면과 Windows 앱 빌드

```powershell
Set-Location -LiteralPath "$repo\frontend"
npx.cmd --yes npm@11.19.0 ci
if ($LASTEXITCODE -ne 0) { throw '화면 패키지 설치 실패' }
npx.cmd --yes npm@11.19.0 run build:tauri
if ($LASTEXITCODE -ne 0) { throw '화면 빌드 실패' }

Set-Location -LiteralPath "$repo\frontend\src-tauri"
$env:CARGO_TARGET_DIR = "$cache\target"
cargo build --locked --release --bin openjarvis-desktop
if ($LASTEXITCODE -ne 0) { throw 'Windows 앱 빌드 실패' }

Copy-Item -LiteralPath "$cache\target\release\openjarvis-desktop.exe" -Destination "$release\edith.exe"
Set-Location -LiteralPath $repo
```

빌드 결과는 `D:\openJavis\releases\edith-windows-x64\edith.exe`입니다. 이 파일은 소스 폴더의 Python 환경을 함께 사용합니다. 설치 후에도 소스 폴더와 `.venv`를 유지하세요.

## 실행과 첫 대화

**설치판**은 시작 메뉴에서 **이디스 (Edith)**를 엽니다. **소스에서 빌드한 경우**에는 아래 명령을 사용하세요.

```powershell
& 'D:\openJavis\development\OpenJarvis-pet\scripts\windows\start-edith.cmd'
```

1. **Choose your inference source** 화면에서 **Local Ollama**를 선택하고 **Use Ollama and continue**를 누릅니다. 이디스가 Ollama와 Python 서버를 시작합니다.
2. 이디스가 이미 설치된 대화 모델을 먼저 찾습니다. 없으면 PC 메모리에 맞는 모델을 골라 다운로드합니다. 모델에 따라 수 GB 이상이 필요할 수 있습니다.
3. 대화 화면에 **“회의 준비물 세 가지를 체크리스트로 적어 줘”**라고 입력합니다. 답변이 나타나면 기본 설정이 끝났습니다.
4. 음성으로 대화하려면 **콘솔 설정 → 음성**에서 입력 마이크를 선택하고 **호출어로 시작**을 켭니다. 마이크 권한을 허용하고 설정 창을 닫은 뒤 “이디스, 지금 몇 시야?”라고 말해 보세요. 첫 음성 인식에는 모델을 받는 시간이 걸릴 수 있습니다.

**손바닥 호출**은 같은 음성 설정에서 켜며 카메라 권한이 필요합니다. **데스크톱 펫 표시**는 **콘솔 설정 → 화면**에서 켤 수 있습니다. 메일과 일정은 **연결 서비스**에서 계정별로 설정하세요. Google 연동에는 별도의 OAuth 클라이언트 설정이 필요합니다. 소스 빌드의 실행 스크립트는 `D:\openJavis\OpenJarvis\lib\google-desktop-client.json`이 있으면 해당 파일을 사용합니다.

소스에서 빌드한 경우 `start-edith.cmd`의 바로가기를 만들어 두면 편리합니다. 이 스크립트가 Python, 모델, 사용자 설정 경로를 지정합니다. 창을 닫아도 백그라운드 호출 대기가 계속될 수 있습니다. 앱을 종료하려면 작업 표시줄의 트레이 메뉴에서 **이디스 완전히 종료**를 선택하세요.

## 채팅 도구 설정

새로 설치하면 채팅의 로컬 도구와 웹 검색은 기본적으로 꺼져 있습니다. 계산, 날씨, 웹 검색을 사용하려면 이디스를 완전히 종료하고 아래 파일을 UTF-8로 저장하세요. 파일이 없으면 새로 만듭니다.

- 설치판은 `%LOCALAPPDATA%\Edith\config\config.toml`을 사용합니다.
- 소스 빌드는 `D:\openJavis\outputs\OpenJarvis-pet-preview\runtime\openjarvis\config.toml`을 사용합니다.

아래는 새 설정 파일에 넣을 예시입니다. 기존 설정이 있다면 같은 섹션을 중복해서 만들지 마세요. 특히 `[tools]`의 `enabled`에는 사용 중인 도구를 유지하고 필요한 이름만 쉼표로 구분해 추가하세요.

```toml
[server]
chat_local_tools = true
chat_web_search = true

[tools]
enabled = "think,calculator,get_weather,web_search"
```

이디스를 다시 열고 채팅에 `/기능`을 입력하면 설정된 도구 목록이 표시됩니다. `/계산 12500 * 3`으로 계산을 확인해 보세요. `/날씨 서울`과 웹 검색은 외부 서비스에 지역이나 검색어를 보냅니다.

## 소희 음성 설정

**선택 사항입니다.** 소희는 답변을 한국어로 읽어 주는 [Qwen3-TTS CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) 음성입니다. 글로 대화하거나 마이크로 질문하는 데는 이 단계가 필요하지 않습니다.

현재 [음성 합성 코드](src/openjarvis/speech/_sohee_worker.py)는 CUDA와 BF16을 사용합니다. 지원하는 NVIDIA GPU와 드라이버가 있는 PC에서 진행하세요. 앱을 완전히 종료한 뒤 별도 Python 3.12 환경에 [소희 전용 패키지](scripts/windows/requirements-sohee.txt)를 설치합니다.

<details>
<summary>설치 명령과 음성 설정 펼치기</summary>

기본 설치를 마친 후 PowerShell에서 실행합니다. 아래 예시는 D 드라이브에 전용 환경을 만들고 [모델 다운로드](https://huggingface.co/docs/huggingface_hub/guides/cli) 버전을 고정합니다. **설치판에서 소희 음성을 추가할 때만** 별도로 [uv](https://docs.astral.sh/uv/getting-started/installation/)가 필요합니다. Python 3.12와 음성 패키지는 uv가 준비합니다.

```powershell
$ErrorActionPreference = 'Stop'
$base = 'D:\openJavis'
$cache = "$base\cache\openjarvis-pet"
$voice = "$cache\sohee-env"
$model = "$base\models\speech\Qwen3-TTS-12Hz-1.7B-CustomVoice"
New-Item -ItemType Directory -Force -Path "$cache\temp", "$model" | Out-Null
$env:TEMP = "$cache\temp"
$env:TMP = $env:TEMP
$env:UV_CACHE_DIR = "$cache\uv"
$env:UV_PYTHON_INSTALL_DIR = "$cache\python-install"
$env:HF_HOME = "$base\cache\huggingface"
$env:HF_HUB_CACHE = "$env:HF_HOME\hub"
$env:HF_XET_CACHE = "$env:HF_HOME\xet"

$requirements = "$cache\requirements-sohee-1.0.1.txt"
Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/woohyun5689/Edith/v1.0.1/scripts/windows/requirements-sohee.txt' -OutFile $requirements
if (-not (Test-Path -LiteralPath "$voice\Scripts\python.exe")) {
    uv venv --python 3.12 "$voice"
    if ($LASTEXITCODE -ne 0) { throw '소희 가상환경 생성 실패' }
}
uv pip install --python "$voice\Scripts\python.exe" -r "$requirements"
if ($LASTEXITCODE -ne 0) { throw '소희 패키지 설치 실패' }

$revision = '0c0e3051f131929182e2c023b9537f8b1c68adfe'
& "$voice\Scripts\hf.exe" download Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice --revision $revision --local-dir "$model"
if ($LASTEXITCODE -ne 0) { throw '소희 모델 다운로드 실패' }
```

[설치 방식에 맞는 설정 파일](#채팅-도구-설정)을 엽니다. 파일이 없으면 UTF-8로 새로 만드세요. 이미 `[speech]` 항목이 있으면 해당 섹션의 값만 아래와 같이 수정합니다. 같은 섹션을 두 번 작성하면 설정을 읽지 못합니다.

```toml
[speech]
tts_backend = "qwen3_tts"
tts_local_only = true
voice_id = "Sohee"
voice_name = "소희"
```

이디스를 다시 실행하고 **콘솔 설정 → 음성 → 목소리 미리 듣기**에서 **재생**을 누릅니다. 소리가 들리면 **답변 자동 읽기**를 켜세요. 처음 재생할 때는 모델을 GPU에 올리는 시간이 걸립니다.

</details>

## 문제 해결

앱이 실행된 상태에서 PowerShell로 두 서버를 확인할 수 있습니다.

```powershell
(Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health').status
(Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags').models.name
```

첫 명령은 이디스 서버의 상태를, 두 번째 명령은 Ollama에 등록된 모델 이름을 보여 줍니다. 정상적으로 연결되면 `ok`와 대화 모델 이름을 확인할 수 있습니다.

| 증상 | 확인할 내용 |
| --- | --- |
| 실행 파일을 찾을 수 없음 | 설치판은 시작 메뉴의 **이디스 (Edith)**를 사용합니다. 소스 빌드는 4단계에서 빌드한 파일을 `releases\edith-windows-x64\edith.exe`로 복사했는지 확인하세요. |
| `Prepared Python was not found` | `D:\openJavis\development\OpenJarvis-pet\.venv\Scripts\python.exe`가 있는지 확인하고 3단계의 설치 결과를 점검하세요. |
| 모델이 보이지 않거나 다른 드라이브에 저장됨 | 모델 위치는 **Ollama 서버가 시작될 때** 결정됩니다. 기존 서버가 있다면 해당 서버의 `OLLAMA_MODELS`를 확인하세요. 이디스 실행 스크립트는 `D:\openJavis\Ollama\models`를 사용합니다. |
| 음성 인식이 되지 않음 | Windows 마이크 권한과 선택된 입력 장치를 확인하세요. 첫 사용 시 음성 인식 모델을 받을 수 있도록 인터넷 연결을 확인하세요. |
| 소희 음성이 재생되지 않음 | 전용 Python 환경, 모델 폴더의 `model.safetensors`와 `speech_tokenizer\model.safetensors`, CUDA 및 BF16 지원 여부를 확인하세요. |

## 저장 위치와 프로젝트 정보

설치판은 기본적으로 `%LOCALAPPDATA%\Programs\Edith`에 설치합니다. 사용자 설정과 화면 데이터는 `%LOCALAPPDATA%\Edith`에 별도로 저장합니다. 아래 표는 **소스 빌드** 기준입니다.

| 항목 | `D:\openJavis` 아래의 위치 |
| --- | --- |
| 소스와 Python 환경 | `development\OpenJarvis-pet` |
| Windows 실행 파일 | `releases\edith-windows-x64\edith.exe` |
| 대화 모델 | `Ollama\models` |
| 음성 모델과 다운로드 캐시 | `models\speech`, `cache\huggingface` |
| 백엔드 설정과 화면 데이터 | `outputs\OpenJarvis-pet-preview\runtime\openjarvis`, `outputs\OpenJarvis-pet-preview\runtime\webview` |

모델, 개인 대화, 계정 인증 파일은 각 PC에서 별도로 관리하세요. 자세한 실행 경로와 업데이트 시 주의사항은 [Windows 실행 환경 문서](docs/edith-windows.md)에 있습니다.

이디스는 [OpenJarvis](https://github.com/open-jarvis/OpenJarvis)를 기반으로 한국어 음성 인터페이스와 Windows 데스크톱 기능을 확장한 프로젝트입니다. 저장소의 라이선스는 [Apache License 2.0](LICENSE)입니다. 별도로 내려받는 모델과 외부 서비스에는 각각의 이용 조건이 적용됩니다.
