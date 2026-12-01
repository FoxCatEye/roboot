# Nostalgic Mahjong Automation Testing Tool

[English](./README_EN.md) | [Chinese](./README_CN.md)

## Project Introduction

An automated game testing tool designed for Android emulators/physical devices. It supports automatic recognition, decision-making, and operations for various games including Mahjong, Yaodiren, and Paodekuai.

### Core Capabilities

- 🎯 **Smart Recognition**: Hand, button, and interface recognition based on template matching and color segmentation.
- 🧠 **Decision Engine**: Mahjong tenpai analysis, Yaodiren/Paodekuai strategy algorithms.
- 🤖 **Multi-Robot**: Supports concurrent automation across multiple devices with synchronized states.
- 📊 **Statistics Reports**: Yaodiren-specific statistics and HTML report generation.
- 🔄 **Dual Recognition Modes**: Supports screenshot image recognition mode and Poco control tree mode.

### Supported Games

| Game Item | Project ID | Description |
|---------|---------|------|
| Rongchang Mahjong | `rongchang_mahjong` | Classic Sichuan Mahjong |
| Qijiang Mahjong | `qijiang_mahjong` | "Dao Dao Hu" style |
| Xuezhan Mahjong | `xuezhan_mahjong` | "Blood flows like a river" style |
| Rongchang Yaoji Bian | `rongchang_yaojibian` | One Jade Bird (Yaoji) as Wildcard |
| Yaodiren | `yaodiren` | Long card style, independent statistics |
| Paodekuai | `pdk_paodekuai` | Poker card game |

## Technical Architecture

### Layered Architecture

```
┌─────────────────────────────────────────┐
│           UI Layer (PySide6)            │
│  Main Interface / Robot Panel /         │
│  Template Management / Scripts          │
├─────────────────────────────────────────┤
│         Service Layer (services)        │
│  Script Engine / Template Mgmt / Replay │
├─────────────────────────────────────────┤
│         Core Layer (core)               │
│  ADB Wrapper / Screenshot Service /     │
│  Coordinate Conversion / CV             │
├─────────────────────────────────────────┤
│       Robot Layer (robot)               │
│  Loop Scheduler / Recognizer /          │
│  Decision Engine / Statistics           │
├─────────────────────────────────────────┤
│      Reasoning Kernel (advisor)         │
│  Mahjong Theory / Shanten /             │
│  Winning Hand Judgment                  │
└─────────────────────────────────────────┘
```

### Key Technology Stack

| Category | Technical Solution |
|------|----------|
| GUI | PySide6 (Qt for Python) |
| Device Communication | ADB (Android Debug Bridge) |
| Screen Recording | scrcpy |
| UI Control Recognition | Poco SDK |
| Image Processing | OpenCV (cv2) |
| Packaging & Release | PyInstaller |

## Directory Structure

```
automation-script/
├── main.py                 # Application Entry
├── config/                 # Configuration Layer
│   └── app_config.py       # App Configuration
├── core/                   # Core Functions
│   ├── adb_wrapper.py      # ADB Wrapper
│   ├── screenshot_service.py  # Screenshot Service
│   ├── scrcpy_capture.py  # scrcpy Quick Screenshot
│   └── cv_matcher.py       # Template Matching
├── advisor/                # Mahjong Reasoning Kernel
│   └── tiles.py            # Tenpai/Winning Algorithm
├── robot/                  # Robot Core
│   ├── robot_main.py       # Robot Main Loop
│   ├── manager.py          # Robot Manager
│   ├── recognizer.py       # Recognizer
│   ├── poco_game_provider.py  # Poco Game Interface
│   ├── engine/             # Decision Engine
│   │   ├── decision.py     # Decision Entry
│   │   ├── strategy.py     # Strategy Engine
│   │   ├── pdk_cards.py    # Paodekuai Card Types
│   │   ├── pdk_strategy.py # Paodekuai Strategy
│   │   └── state.py        # Game State Model
│   ├── stats/              # Statistics Module
│   │   ├── recorder.py     # Recorder
│   │   ├── ydr_analyzer.py # Yaodiren Analyzer
│   │   └── report_html.py  # HTML Report
│   ├── projects/           # Project Handlers
│   │   └── yaodiren.py     # Yaodiren Handler
│   └── ui/                 # Robot UI
│       └── robot_panel.py  # Robot Panel
├── services/               # Service Layer
│   ├── script_engine.py    # Script Engine
│   ├── template_manager.py # Template Manager
│   └── emulator_manager.py # Emulator Manager
├── ui/                     # Main Interface
│   └── main_window.py      # Main Window
├── design/                 # UI Theme Design
└── templates/              # Recognition Templates
    └── mahjong/
        ├── pai_zhang/      # Tile Templates
        ├── buttons/        # Button Templates
        └── others/         # Other Interface Templates
```

## Quick Start

### Environment Requirements

- Python 3.10+
- Android Emulator (Nox/夜神, LDPlayer/雷电, MuMu, etc.) or Physical Device
- ADB configured and added to PATH

### Install Dependencies

```bash
pip install -r requirements.txt
```

### Launch Application

```bash
python main.py
```

Or use the packaged executable:

```bash
# First-time packaging
python package.py

# Run packaged program
./dist/automation-script/automation-script.exe
```

## User Guide

### 1. Connect Device

Click the "Refresh" button in the "Emulator" section. Once detected, click "Connect".

### 2. Create Robot

1. Click the "+" button on the Robot Panel.
2. Select the game project (e.g., "Rongchang Mahjong").
3. Select the bound emulator.
4. Set run mode (Automatic / Manual Confirmation).
5. Click "OK".

### 3. Start Automation

Select the robot row and click the "Start" button. The robot will automatically:
- Enter the game room
- Recognize hand cards
- Play/Discard/Gang/Hu based on strategy
- Handle settlement and restart

### 4. View Statistics (Yaodiren)

After stopping, a statistical report is generated automatically:
- Detailed hand info for each round
- Tuo/Mao count statistics
- Fan count/Tu Huo statistics
- HTML format for easy sharing

## Configuration Instructions

### General Settings

Entry: "Function Panel" → "Settings"

| Config Item | Description | Scope |
|--------|------|----------|
| Screenshot Wait (sec) | Wait time after each screenshot | Global |
| Discard Retry Count | Retry count on discard failure | Robot |
| Decision Library Path | Custom decision library location | Global |

### Recognition Modes

Supports two recognition methods:

1. **Image Mode**: Recognizes hands and buttons via Screenshot + Template Matching.
2. **Poco Mode**: Reads game interface elements directly via control tree.

**Poco Mode Advantages:**
- More precise recognition, unaffected by screenshot quality
- Supports more control interactions
- Faster response speed

## Development Guide

### Run Tests

```bash
cd robot
python -m pytest tests/ -v
```

Or run a single test file:

```bash
python robot/tests/test_decision.py
```

### Add New Game Project

1. Create a project configuration file under `robot/knowledge_base/projects/`.
2. Implement the `ProjectHandler` subclass.
3. Register in `robot/projects/__init__.py`.

### Extend Decision Logic

Modify decision algorithms in `robot/engine/decision.py`, or configure strategy rules in the knowledge base.

## FAQ

### Startup Error

Check if ADB is running normally:
```bash
adb devices
```

### Poor Template Matching Performance

1. Recollect templates in "Template Management".
2. Adjust template matching threshold.
3. Ensure recognition area configuration is correct.

### Robot Stuck/Not Moving

1. Check log panel output.
2. Confirm if the game entered the correct interface.
3. Try switching recognition modes.

## Version History

See [CHANGELOG.md](./CHANGELOG.md)

Current Version: Check [VERSION](./VERSION) file

## License

This project is for learning and testing purposes only. Please do not use for commercial purposes.

## Contact

If you have any questions, please submit an Issue or contact the project maintainers.