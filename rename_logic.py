import os
import re
from difflib import get_close_matches
from typing import List, Dict, Any, Optional

# --- Data Class ---
class VideoFile:
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.filename = os.path.basename(filepath)
        self.directory = os.path.dirname(filepath)
        self.ext = os.path.splitext(filepath)[1].lower()
        self.original_basename_no_ext = os.path.splitext(self.filename)[0]
        self.media_info: Dict[str, Any] = {}
        self.thumbnail_path: Optional[str] = None
        self.movie_name = ""
        self.year = ""
        self.source = ""
        self.heroines: List[str] = []
        self.scene_tag = ""
        self.new_filename = ""

        # Initial parsing of filename
        year_match = re.search(r'\b(19[5-9]\d|20\d{2})\b', self.filename)
        if year_match:
            self.year = year_match.group()

        base_name = os.path.splitext(self.filename)[0]
        name_no_year = re.sub(r'\b(19[5-9]\d|20\d{2})\b', '', base_name).strip()
        self.movie_name = ' '.join(re.sub(r'[._-]+', ' ', name_no_year).split()).strip()

    def __repr__(self):
        return f"<VideoFile: {self.filename}>"

# --- Logic Functions ---

def match_heroines(input_names: List[str], heroine_data: Dict[str, Dict[str, Any]],
                   tmdb_cache=None) -> List[str]:
    """Matches a list of names to heroine codes, with fuzzy matching.

    Resolution order per name:
      1. ``tmdb_cache`` (a ``tmdb.TmdbCache``, or any object with a
         ``find_by_name(name)`` method returning a record dict with
         ``tmdb_id``) -> ``TMDB<id>``. Cache-first so identified
         actresses resolve offline without re-hitting the API.
      2. Legacy ``heroine_data``: exact -> alias -> fuzzy (difflib 0.75).
      3. No match -> omitted here; ``format_filename`` falls back to ``HN0``.

    ``tmdb_cache=None`` preserves the exact 0.9.0 behavior.
    """
    matched_codes: List[str] = []
    if not heroine_data and tmdb_cache is None:
        return [name[:3].upper().replace(" ", "") for name in input_names if name.strip()][:3]

    for name in input_names:
        name_lower = name.lower().strip()
        if not name_lower: continue
        
        found_code: Optional[str] = None
        # (1) TMDB cache first — identified actresses resolve offline.
        if tmdb_cache is not None:
            try:
                hit = tmdb_cache.find_by_name(name)
            except Exception:
                hit = None
            if hit and hit.get("tmdb_id"):
                found_code = "TMDB%d" % int(hit["tmdb_id"])
        # (2) Legacy codebook: exact -> alias -> (fuzzy below).
        if not found_code and heroine_data:
            if name in heroine_data and 'code' in heroine_data[name]:
                found_code = heroine_data[name]['code']
            else:
                for full_n, data in heroine_data.items():
                    if name_lower == full_n.lower() or name_lower in [a.lower() for a in data.get('aliases', [])]:
                        found_code = data['code']
                        break
        
        if not found_code:
            all_names_aliases_for_fuzzy = []
            name_to_code_map_fuzzy = {}
            for f_name, h_data in heroine_data.items():
                f_name_l = f_name.lower()
                all_names_aliases_for_fuzzy.append(f_name_l)
                name_to_code_map_fuzzy[f_name_l] = h_data['code']
                for alias in h_data.get('aliases', []):
                    alias_l = alias.lower()
                    if alias_l not in name_to_code_map_fuzzy:
                       all_names_aliases_for_fuzzy.append(alias_l)
                       name_to_code_map_fuzzy[alias_l] = h_data['code']
            
            close_matches = get_close_matches(name_lower, list(set(all_names_aliases_for_fuzzy)), n=1, cutoff=0.75)
            if close_matches:
                found_code = name_to_code_map_fuzzy.get(close_matches[0])

        if found_code and found_code not in matched_codes:
            matched_codes.append(found_code)
    
    return sorted(list(set(matched_codes)))

def format_filename(movie: str, year: Any, resolution: str, source: str, 
                    heroine_codes: List[str], scene_tag: str, ext: str, 
                    media_format: str = "", include_media_format: bool = True) -> str:
    """Formats all the parts into a final, sanitized filename string."""
    def sanitize(text: Any, default_val: str = "UNK", is_movie_title: bool = False, allow_space=False, max_len: Optional[int] = None) -> str:
        text_str = str(text) if text is not None else ""
        if not text_str.strip():
            return default_val if not (is_movie_title and not text_str) else ""

        text_str = re.sub(r'[<>:"/\\|?*]', '', text_str)
        text_str = text_str.replace('&', 'and')

        if is_movie_title:
            text_str = re.sub(r'\s+', '.', text_str.strip())
        elif allow_space:
            text_str = text_str.strip()
        else:
            text_str = re.sub(r'\s+', '', text_str.strip())

        if max_len and len(text_str) > max_len:
            text_str = text_str[:max_len]

        return text_str if text_str else default_val

    movie_clean = sanitize(movie, "MovieName", is_movie_title=True)
    year_clean = sanitize(year if year else "XXXX", "Year", max_len=4)
    res_clean = sanitize(resolution if resolution and resolution.strip() else "Res", "Res", max_len=10)
    source_clean = sanitize(source.upper() if source and source.strip() else "SRC", "SRC", max_len=10)
    
    heroine_part = "".join(sorted(list(set(h.strip().upper() for h in heroine_codes if h.strip()))))
    if not heroine_part: heroine_part = "HN0"
    
    scene_clean = sanitize(scene_tag, "", allow_space=True)
    scene_part = ""
    if scene_clean:
        scene_part = "." + re.sub(r'[\s.]+', '.', scene_clean).strip('.')
    
    media_format_part = ""
    if include_media_format and media_format and media_format.upper() not in ["UNK", "SDR", ""]:
        media_format_part = "." + sanitize(media_format.upper(), max_len=10)

    ext_lower = (ext if ext.startswith('.') else '.' + ext).lower()
    
    parts = [part for part in [movie_clean, year_clean, res_clean, source_clean + media_format_part, heroine_part] if part]
    filename_base = ".".join(parts)
    
    filename_final = filename_base + scene_part + ext_lower
    
    filename_final = re.sub(r'\.+', '.', filename_final).strip('.')
    if not filename_final.endswith(ext_lower):
        base, _ = os.path.splitext(filename_final)
        filename_final = base + ext_lower

    return filename_final
