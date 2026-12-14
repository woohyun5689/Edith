# 이디스 Windows 실행 환경

이 문서는 D 드라이브에 설치한 이디스 개발 환경을 기준으로 한다.

## 실행 경로

바탕화면의 이디스 바로가기는 `D:\openJavis\outputs\OpenJarvis-pet-preview\Start OpenJarvis Pet.cmd`를 호출한다. 같은 실행 스크립트의 원본은 [scripts/windows/start-edith.cmd](../scripts/windows/start-edith.cmd)에 있다. 새 빌드는 `D:\openJavis\releases\edith-windows-x64\edith.exe`에서 실행한다. 해당 파일이 없으면 이전 미리보기 폴더의 `edith.exe`를 사용한다.

사용자 설정과 대화 저장 위치는 두 버전이 공유한다. 실행 파일을 직접 열면 실행 스크립트가 지정하는 경로가 적용되지 않을 수 있다. 업데이트 후에는 트레이에서 **이디스 완전히 종료**를 선택한 뒤 기존 바로가기로 연다.

| 항목 | D:\openJavis 아래 경로 |
| --- | --- |
| 소스와 가상환경 | `development\OpenJarvis-pet`, 그 안의 `.venv` |
| Ollama와 모델 | `OpenJarvis\ollama.exe`, `Ollama\models` |
| 음성 및 이미지 모델 | `cache\huggingface`, `models` |
| Python 백엔드 설정 | `outputs\OpenJarvis-pet-preview\runtime\openjarvis\config.toml` |
| 화면 설정 및 대화 | `outputs\OpenJarvis-pet-preview\runtime\webview` |
| 개발 도구 캐시 | `cache\openjarvis-pet` |

## 한국어 답변 음성

소희는 Qwen3-TTS 1.7B CustomVoice 모델로 이 PC에서 합성한다. 음성 인식과 별개로 [전용 의존성](../scripts/windows/requirements-sohee.txt)을 설치한 Python 3.12 환경을 사용한다. 실행 스크립트는 모델 경로를 `OPENJARVIS_SOHEE_MODEL`에, 전용 인터프리터 경로를 `OPENJARVIS_SOHEE_PYTHON`에 지정한다. 두 경로가 모두 있어야 한다.

로컬 설정 파일의 기존 `[speech]` 섹션에서 다음 항목을 사용한다. 호출 응답과 목소리 미리 듣기 두 문장만 디스크에 보관한다. 합성 후 2분 동안 요청이 없으면 GPU에서 음성 모델을 내리고, 15분이 지나면 음성 프로세스도 종료한다.

```toml
tts_backend = "qwen3_tts"
tts_local_only = true
voice_id = "Sohee"
voice_name = "소희"
```

## 빌드와 확인

기존 잠금 파일에 맞는 Python 가상환경, Node 의존성, Rust 도구 모음과 Windows 빌드 도구가 설치된 환경을 전제로 한다. 아래 PowerShell 명령은 웹 화면과 Windows 실행 파일을 빌드한다. 실행 중인 앱과 배포 폴더는 그대로 둔다.

```powershell
$ErrorActionPreference = 'Stop'
$cache = 'D:\openJavis\cache\openjarvis-pet'
$env:TEMP = "$cache\temp"
$env:TMP = $env:TEMP
$env:CARGO_HOME = "$cache\cargo"
$env:CARGO_TARGET_DIR = "$cache\target"
$env:RUSTUP_TOOLCHAIN = 'stable'
$env:NPM_CONFIG_CACHE = "$cache\npm"
Set-Location -LiteralPath 'D:\openJavis\development\OpenJarvis-pet\frontend'
npm.cmd run build:tauri
if ($LASTEXITCODE -ne 0) { throw '화면 빌드 실패' }
Set-Location -LiteralPath 'D:\openJavis\development\OpenJarvis-pet\frontend\src-tauri'
cargo build --locked --release --bin openjarvis-desktop
if ($LASTEXITCODE -ne 0) { throw 'Windows 빌드 실패' }
Get-FileHash -Algorithm SHA256 -LiteralPath "$cache\target\release\openjarvis-desktop.exe"
```

음성 화면이 먼저 열리고 채팅, 대시보드, 설정 등은 해당 화면을 열 때 불러온다. 변경 후에는 앱의 연결 표시, 트레이 복귀, 하드웨어 패널, Google 미리보기 새로고침, 핸즈프리 호출과 게임 모드를 확인한다.

## 복구할 때

실행 파일과 Python 코드는 함께 버전을 맞춘다. 이전 실행 파일을 쓰더라도 가상환경이 불러오는 Python 소스는 현재 체크아웃이다. 소스 복구 전에는 진행 중인 변경을 보존하고 앱을 완전히 종료한다. 과거 설정이나 대화 DB를 덮어쓰면 백업 이후의 내용이 사라질 수 있다.

모델, 가상환경, 계정 인증 정보, 브라우저 프로필은 로컬에 별도 보관한다. 특히 `cache\huggingface`에는 음성 인식 설정에서 직접 참조하는 파일이 있다. 프론트엔드의 `frontend/src/assets/gesture_recognizer.task`는 오프라인 손 인식 기능의 빌드 입력이므로 버전 관리에 포함한다.
