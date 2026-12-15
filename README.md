# RoEV_So-101_Demo

Jetson Orin Nano에서 SO-101 리더와 팔로워를 원격 조종하는 전시용 데모입니다. 2026년 12월 14일에 장치에서 백업했습니다.

[한국어 사용 안내](so101-demo/README.ko.txt) · [실행 설정](so101-demo/config.json) · [손목 한계 설정](so101-demo/wrist_limits.json)

## 교육용 대시보드 인터페이스 가안

중학생의 SO-101 로봇 팔 실습을 위한 **학생용·강사용 인터페이스 가안**을 [so101_dashboard_ui](so101_dashboard_ui/) 폴더에 업로드했습니다.

| 학생용 · 시범 녹화 | 강사용 · 진행 모니터 |
| --- | --- |
| ![블록을 상자에 넣는 시범을 녹화하는 학생용 화면](so101_dashboard_ui/screenshots/중학생용/학생_4_시범녹화.png) | ![10개 조의 진행 상황과 AI 학습 대기열을 보여 주는 강사용 화면](so101_dashboard_ui/screenshots/중학생용/강사_1_진행모니터.png) |

[전체 화면 캡처 11장 보기](so101_dashboard_ui/screenshots/중학생용/) · [저장소 ZIP 다운로드](https://github.com/ETTE154/RoEV_So-101_Demo/archive/refs/heads/main.zip)

### 화면 열기

ZIP 파일의 압축을 풀고 `so101_dashboard_ui` 폴더에서 아래 파일을 웹 브라우저로 여세요. 별도 설치 없이 열 수 있습니다. 글꼴과 로고가 표시되도록 `shared` 폴더를 그대로 두세요.

- **학생용** `student/index.html` — 4단계 시범 녹화 화면이 먼저 열립니다. **처음부터 보기**를 누르면 0단계 연결 점검부터 6단계 자동 실행까지 왼쪽 목록에서 살펴볼 수 있습니다.
- **강사용** `instructor/index.html` — 상단 탭에서 진행 모니터, 수업 전 점검, 수업 후 리포트를 확인할 수 있습니다.

이 가안은 화면 구성과 실습 순서를 검토하기 위한 목업입니다. 화면에 표시된 값은 예시이며, 로봇 제어·카메라 촬영·녹화·AI 학습 기능은 작동하지 않습니다.

글꼴은 [Pretendard](https://github.com/orioncactus/pretendard)를 사용했습니다. [글꼴 라이선스](so101_dashboard_ui/shared/Pretendard-LICENSE.txt)를 함께 제공합니다.

## 백업 범위

| 저장소 | 젯슨의 원래 위치 | 내용 |
| --- | --- | --- |
| [so101-demo/](so101-demo/) | `/home/tae/.local/share/so101-demo/` | GTK 화면, 실행기, 설정, 아이콘, 사용 안내, 진단 도구와 테스트 |
| [calibration/](calibration/) | `/home/tae/.cache/huggingface/lerobot/calibration/` | 리더와 팔로워의 관절 보정 파일 2개 |
| [environment/constraints.txt](environment/constraints.txt) | `/home/tae/constraints.txt` | 패키지 버전 제약 3개 |

가상환경, 실행 로그, 잠금 파일, 파이썬 캐시와 이전 보정 이력은 제외했습니다. 바탕화면의 바로가기와 사용 안내는 프로그램 폴더에 같은 내용이 있어 한 번씩만 보관했습니다.

## 원래 장치에 복원할 때

1. 저장소 최상위 폴더에서 `sha256sum -c SHA256SUMS`로 원본 19개 파일을 확인합니다.
2. 설치된 프로그램과 현재 보정 파일을 별도로 보관합니다. 위 표에 따라 프로그램 폴더를 복사하고 `launch.sh`의 실행 권한을 확인합니다.
3. `config.json`에 지정된 두 보정 파일을 확인합니다. 로봇과 USB 어댑터가 백업 당시와 같은지 확인하고, 복원이 필요한 경우에만 위 표의 경로에 보정 파일을 복사합니다. `wrist_limits.json`은 팔로워의 USB ID와 보정 파일 해시에 연결되어 있습니다. 다른 로봇에 이 보정값을 그대로 적용하지 마세요.
4. 바탕화면 바로가기를 복원하려면 `so101-demo/SO101-Demo.desktop`을 `~/Desktop/`에 복사하고 실행 권한을 줍니다. 앱 메뉴에 사용한 사본은 `~/.local/share/applications/`에 있습니다. `so101-demo/README.ko.txt`의 바탕화면 파일명은 `SO-101 사용 안내.txt`입니다.
5. 원래 설치 경로에서 `/home/tae/.local/share/so101-demo/launch.sh --simulate`로 로봇 연결 없이 화면을 확인할 수 있습니다. 실제 시연 전에는 [사용 안내](so101-demo/README.ko.txt)를 확인하세요.

## 백업 당시 실행 환경

- Jetson Orin Nano, Ubuntu 22.04.5 LTS (aarch64), Jetson Linux R36.5.2
- 화면은 시스템 Python 3.10.12와 GTK 3, PyGObject를 사용합니다.
- 실행기는 `/home/tae/lerobot-env/bin/python`에서 LeRobot 0.4.4, feetech-servo-sdk 1.0.0, pyserial 3.5를 사용합니다.
- 설치된 주요 패키지는 torch 2.8.0, torchvision 0.23.0, numpy 1.26.4, opencv-python-headless 4.11.0.86입니다.
- [가상환경 패키지 목록](environment/lerobot-env-versions.txt)에 설치된 패키지 99개의 이름과 버전을 기록했습니다. 재설치 시 젯슨과 호환되는 패키지 빌드를 확인하세요.

## 검증

젯슨의 임시 폴더에서 백업 사본을 검증했습니다. 아래 명령으로 실행한 테스트 28개가 모두 통과했습니다. 실제 모터 동작과 GTK 화면은 테스트하지 않았습니다.

```sh
cd so101-demo
python3 -B -m unittest test_runner test_wrist_limits
```
