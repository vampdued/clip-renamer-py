import os
import subprocess
import json
import hashlib
import re
from typing import Dict, Any, Optional, Tuple, List

# --- Constants ---
FFMPEG_PATH = 'ffmpeg'
FFPROBE_PATH = 'ffprobe'

# --- Functions ---

def get_media_info(filepath: str) -> Dict[str, Any]:
    """
    Runs ffprobe to get media information for a video file.
    """
    # Request full stream data to get side_data properly populated
    cmd = [
        FFPROBE_PATH, '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'stream',
        '-show_entries', 'format=duration', '-of', 'json', filepath
    ]
    default_error_info = {'width': 0, 'height': 0, 'video_codec': 'N/A', 'duration': 'N/A', 'media_format': 'UNK'}
    
    startupinfo = None
    if os.name == 'nt':
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True, startupinfo=startupinfo, timeout=15)
        data = json.loads(result.stdout)
        if 'streams' in data and data['streams']:
            stream = data['streams'][0]
            info = {
                'width': int(stream.get('width', 0)),
                'height': int(stream.get('height', 0)),
                'video_codec': stream.get('codec_name', 'N/A'),
                'media_format': _determine_media_format(stream.get('color_space'), stream.get('color_transfer'), stream.get('color_primaries'), stream.get('side_data_list', []), filepath)
            }
            duration_str = data.get('format', {}).get('duration')
            if duration_str:
                try:
                    secs = float(duration_str)
                    if secs < 3600:
                        m, s = divmod(secs, 60)
                        info['duration'] = f"{int(m):02d}:{int(s):02d}"
                    else:
                        h, r = divmod(secs, 3600)
                        m, s = divmod(r, 60)
                        info['duration'] = f"{int(h):01d}:{int(m):02d}:{int(s):02d}"
                except (ValueError, TypeError):
                    info['duration'] = "Unknown"
            else:
                info['duration'] = "Unknown"
            return info
        return default_error_info
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError) as e:
        print(f"ffprobe failed for {os.path.basename(filepath)}: {e}")
        # Re-raise FileNotFoundError so the main app can catch it and disable features.
        if isinstance(e, FileNotFoundError):
            raise e
        return default_error_info

def generate_thumbnail(filepath: str, cache_dir: str) -> Optional[str]:
    """
    Generates a high-quality thumbnail for the video if it doesn't already exist.
    """
    try:
        path_hash = hashlib.sha256(filepath.encode('utf-8')).hexdigest()
        thumbnail_filename = f"{path_hash}.jpg"
        thumbnail_filepath = os.path.join(cache_dir, thumbnail_filename)

        if os.path.exists(thumbnail_filepath):
            return thumbnail_filepath

        cmd = [
            FFMPEG_PATH, '-v', 'error', '-ss', '00:00:05', '-i', filepath,
            '-vframes', '1', '-q:v', '2', '-vf', 'scale=640:-1', thumbnail_filepath
        ]
        
        startupinfo = None
        if os.name == 'nt':
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE

        subprocess.run(cmd, check=True, startupinfo=startupinfo, timeout=20)
        
        return thumbnail_filepath if os.path.exists(thumbnail_filepath) else None

    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"Could not generate thumbnail for {os.path.basename(filepath)}: {e}")
        if isinstance(e, FileNotFoundError):
            raise e
        return None
    except Exception as e:
        print(f"An unexpected error occurred during thumbnail generation for {os.path.basename(filepath)}: {e}")
        return None

def _determine_media_format(color_space: str, color_transfer: str, color_primaries: str, side_data_list: List[Dict], filepath: str) -> str:
    """Helper function to determine HDR format."""
    # Check side_data_list for Dolby Vision metadata (most reliable)
    if side_data_list:
        for side_data in side_data_list:
            side_type = side_data.get('side_data_type', '')
            # Check for DOVI configuration record or other Dolby Vision indicators
            if 'DOVI' in side_type or 'dovi' in side_type.lower() or \
               'Dolby' in side_type or 'dolby' in side_type.lower() or \
               side_data.get('dv_profile') is not None:
                return "DoVi"
    
    # Check filename for Dolby Vision indicators
    if re.search(r'\b(DoVi|DV|Dolby\.?Vision)\b', os.path.basename(filepath), re.IGNORECASE):
        return "DoVi"
    
    # Check color_transfer for HDR10/HLG
    if color_transfer and color_transfer.lower() in ['smpte2084', 'smpte-st-2084', 'pq', 'smpt2084']:
        if re.search(r'\bHDR10\+\b', os.path.basename(filepath), re.IGNORECASE): 
            return "HDR10+"
        return "HDR10"
    elif color_transfer and color_transfer.lower() in ['arib-std-b67', 'hlg']:
        return "HLG"
    
    # Fallback: check filename for generic HDR
    if re.search(r'\bHDR\b', os.path.basename(filepath), re.IGNORECASE):
        return "HDR"
    
    return "SDR"

def get_standard_resolution(width: int, height: int) -> str:
    """Converts pixel dimensions to a standard resolution string like '1080p'."""
    standard_resolutions: List[Tuple[int, int, str]] = [
        (7680, 4320, "4320p"), (3840, 2160, "2160p"), (2560, 1440, "1440p"),
        (1920, 1080, "1080p"), (1280, 720, "720p"),   (854, 480, "480p"),
        (640, 360, "360p"),
    ]
    if width == 0 or height == 0: return "Unknown"
    for std_w, std_h, lbl in standard_resolutions:
        if width == std_w and height == std_h: return lbl
    for std_w, std_h, lbl in standard_resolutions:
        if abs(width - std_w) <= 40:
            if (height <= std_h + 20 and height >= std_h * 0.70) or \
               (height >= std_h - 20 and height <= std_h * 1.30) :
                return lbl
    
    if height >= 3800: return "4320p"
    if height >= 1800: return "2160p"
    if height >= 1200: return "1440p"
    if height >= 1000: return "1080p"
    if height >= 680:  return "720p"
    if height >= 440:  return "480p"
    if height >= 320:  return "360p"
    return f"{height}p"
