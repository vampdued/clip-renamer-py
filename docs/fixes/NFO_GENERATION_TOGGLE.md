# NFO Generation Toggle Feature

## Overview
Added a user-configurable setting to enable/disable NFO file generation during the rename process.

## Changes Made

### 1. Added Setting Variable
- **File:** `rename_app.py`
- Added `self.generate_nfo = True` in `__init__` (default: enabled)
- Loads from `settings.json` on startup
- Saves to `settings.json` when changed

### 2. Settings Persistence
**Location:** `load_settings()` and `save_settings()` methods

```python
# Load
self.generate_nfo = settings.get("generate_nfo", True)

# Save
"generate_nfo": getattr(self, 'generate_nfo', True)
```

### 3. Menu Action
**Location:** Settings menu

Added new checkable menu item:
- **Menu Path:** Settings → "Generate .NFO Files on Rename"
- **Default State:** Checked (enabled)
- **Function:** `toggle_nfo_generation()`

### 4. Toggle Function
```python
def toggle_nfo_generation(self):
    """Toggle NFO file generation on/off."""
    self.generate_nfo = self.nfo_generation_action.isChecked()
    self.save_settings()
    status = "enabled" if self.generate_nfo else "disabled"
    self.statusBar().showMessage(f"NFO file generation {status}", 3000)
```

### 5. Conditional NFO Generation
**Location:** `rename_selected_files()` method (around line 1631)

```python
# Generate NFO file if enabled in settings
if self.generate_nfo:
    try:
        video_data_for_nfo = {
            "title": f"{video.movie_name} - {video.scene_tag}",
            "year": video.year,
            "plot": f"{video.scene_tag} scene featuring {', '.join(video.heroines)}",
            "tags": [...],
            "actresses": video.heroines,
        }
        save_nfo(video_data_for_nfo, video.filepath)
    except Exception as nfo_e:
        QMessageBox.warning(self, "NFO Error", f"Could not generate .nfo for {video.filename}:\n{nfo_e}")
```

## How to Use

### For Users:
1. Open the app
2. Go to **Settings** menu
3. Check/uncheck **"Generate .NFO Files on Rename"**
4. Setting is automatically saved and will persist between sessions

### Default Behavior:
- NFO generation is **ENABLED** by default
- User can disable it if they don't need .nfo files
- Status message appears in status bar when toggled

## Benefits
- Users who don't need NFO files can disable generation
- Reduces file clutter for users who don't use media scrapers
- Setting persists across app restarts
- Clear visual feedback in menu (checkmark) and status bar

## Test Results
All tests passed:
- ✅ Default setting loads correctly (True)
- ✅ Toggle function works in both directions
- ✅ Settings persist to `settings.json`
- ✅ Settings reload correctly on app restart
- ✅ Menu action state syncs with setting

## Date: November 2, 2025
