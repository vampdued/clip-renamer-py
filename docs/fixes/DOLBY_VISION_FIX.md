# Dolby Vision Detection Fix - Summary

## Problem
The app was incorrectly detecting Dolby Vision (DoVi) video files as SDR (Standard Dynamic Range).

## Root Cause
The ffprobe command was only requesting specific stream fields, which caused the `side_data_list` to return empty dictionaries `[{}]` instead of the full Dolby Vision metadata.

Dolby Vision information is stored in the `side_data_list` as "DOVI configuration record" entries, which include fields like:
- `side_data_type: "DOVI configuration record"`
- `dv_profile: 5` (or other profile numbers)
- `dv_version_major`, `dv_version_minor`, etc.

## Solution Applied

### Files Modified:
1. `media_utils.py`
2. `rename_app.py`

### Changes Made:

#### 1. Updated ffprobe command
**Before:**
```python
cmd = [
    FFPROBE_PATH,
    '-v',
    'error',
    '-select_streams',
    'v:0',
    '-show_entries',
    'stream=width,height,codec_name,color_space,color_transfer,color_primaries',
    '-show_entries',
    'format=duration',
    '-of',
    'json',
    filepath,
]
```

**After:**
```python
cmd = [
    FFPROBE_PATH,
    '-v',
    'error',
    '-select_streams',
    'v:0',
    '-show_entries',
    'stream',  # Request ALL stream data
    '-show_entries',
    'format=duration',
    '-of',
    'json',
    filepath,
]
```

#### 2. Updated function signatures to accept side_data_list
**Before:**
```python
def determine_media_format(self, color_space: str, color_transfer: str, 
                          color_primaries: str, filepath: str) -> str:
```

**After:**
```python
def determine_media_format(self, color_space: str, color_transfer: str, 
                          color_primaries: str, side_data_list: List[Dict], 
                          filepath: str) -> str:
```

#### 3. Enhanced Dolby Vision detection logic
Added comprehensive checks for Dolby Vision in `side_data_list`:

```python
# Check side_data_list for Dolby Vision metadata (most reliable)
if side_data_list:
    for side_data in side_data_list:
        side_type = side_data.get('side_data_type', '')
        # Check for DOVI configuration record or other Dolby Vision indicators
        if (
            'DOVI' in side_type
            or 'dovi' in side_type.lower()
            or 'Dolby' in side_type
            or 'dolby' in side_type.lower()
            or side_data.get('dv_profile') is not None
        ):
            return "DoVi"
```

## Detection Priority (Most Reliable to Least)
1. ✅ **Side data metadata** - Checks for "DOVI configuration record" and `dv_profile` field
2. ✅ **Filename patterns** - DoVi, DV, Dolby.Vision
3. ✅ **Color transfer values** - smpte2084 for HDR10, arib-std-b67 for HLG
4. ✅ **Generic HDR in filename** - Fallback for generic HDR content

## Test Results
Tested with file: `Suvvi Suvvi.mkv`
- Format: HEVC (H.265)
- Profile: Main 10
- HDR Format: Dolby Vision Profile 5 (dvhe.05.06)
- Resolution: 3840x2160

**Before Fix:** Detected as "SDR" ❌
**After Fix:** Detected as "DoVi" ✅

## Additional Benefits
By requesting full stream data, the app now has access to all ffprobe metadata, which could be useful for future enhancements without needing to modify the ffprobe command again.

## Date: November 2, 2025
