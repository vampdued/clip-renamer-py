# Coding Standards & UI Development Guidelines

This document establishes the architecture, styling, and testing standards for Clip Renamer Pro.

---

## 1. Design System & Component Styling

The application uses the **Studio** visual language implemented in `design_system/`.

### 1.1 Centralized QSS Architecture
- All widget visual styles must be declared centrally in `design_system/styles.py` inside `build_stylesheet(tokens)`.
- Use **object names** and widget selectors to target custom components:
  ```python
  self.setObjectName("HeroineChipsInput")
  ```
  ```css
  /* In design_system/styles.py */
  QFrame#HeroineChipsInput {
      background: ${tokens.BG_SURFACE};
      border: 1px solid ${tokens.BORDER_DEFAULT};
      border-radius: 6px;
  }
  ```

### 1.2 Prohibited: Instance-Level Inline Stylesheets
> [!IMPORTANT]
> **Never call `self.setStyleSheet(...)` with inline CSS on composite or theme-bearing widgets.**
> 
> In Qt, widget-level stylesheets take strict precedence over application-level stylesheets (`qApp.setStyleSheet(...)`). Baking colors or fonts directly into an instance stylesheet prevents global theme switches (light $\leftrightarrow$ dark) and leads to dark-mode startup bugs where components open with default light backgrounds.

### 1.3 Dynamic State Styling
To update widget styles based on state (e.g. focus, hover, error, active):
1. Set a dynamic QObject property:
   ```python
   self.setProperty("focused", True)
   ```
2. Force Qt to re-evaluate the application stylesheet:
   ```python
   self.style().unpolish(self)
   self.style().polish(self)
   ```
3. Style the property in `design_system/styles.py`:
   ```css
   QFrame#HeroineChipsInput[focused="true"] {
       border-color: ${tokens.BORDER_FOCUS};
   }
   ```

### 1.4 Token Integrity & Strict Attribute Access
- Color tokens are defined in `design_system/tokens.py` on the `ColorTokens` dataclass (`DARK_TOKENS` and `LIGHT_TOKENS`).
- Always check that token names exist on `ColorTokens`. Do not guess names (e.g. `BG_BASE` does not exist; use `BG_SURFACE`, `BG_CANVAS`, or `BG_INSET`).
- Use `active_tokens()` to retrieve the currently active theme's tokens for custom painters, delegates, or icons.

### 1.5 Early Theme Token Initialization
- When bootstrapping the application or opening windows, active theme tokens must be registered (`set_active_theme(theme)` or `ThemeManager.apply(...)`) **before** child widgets are instantiated.
- Components with custom painting or cached icons must implement a `refresh_theme()` method invoked on theme changes.

---

## 2. Testing & Test Environment Isolation

### 2.1 Headless Platform Guard
- Pytest runs with `pytest-xdist` parallel workers (`-n auto --dist=loadfile`).
- On Windows, running multiple GUI workers without an offscreen platform causes native window handle contention and deadlocks the desktop window manager (hanging tests indefinitely).
- `tests/conftest.py` strictly sets:
  ```python
  os.environ["QT_QPA_PLATFORM"] = "offscreen"
  ```
  Never remove or weaken this setting to `setdefault`.

### 2.2 Fast Targeted Execution
- During local iteration on specific components, bypass xdist worker spawning by overriding `addopts`:
  ```bash
  uv run pytest tests/test_heroine_chips_input.py -o addopts=""
  ```

### 2.3 Widget Lifecycle & Cleanup
- Tests that instantiate `QWidget` or `QDialog` subclasses must ensure widgets are closed and scheduled for deletion, or rely on the `clean_qt_widgets` autouse fixture in `conftest.py`.

---

## 3. Headless Core & Decoupling

- Business logic (`rename_engine.py`, `template_engine.py`, `database/`, `tmdb.py`, `control_plane.py`, etc.) must remain completely headless and free of any `PySide6` imports.
- Controllers (`ui/controllers/`) coordinate between presentation and headless services.
- Background asynchronous tasks (TMDB lookups, media probing) must use sequence-guarded workers (`ui/seq_worker.py`) so out-of-order or stale results are discarded automatically.
- `registry.py` and `dispatcher.py` are headless (no PySide6 imports). Frontend code (CLI, MCP, GUI) must route op calls through `dispatcher.dispatch`, never call `op_*` directly, except trusted local use; the completeness check is `tests/test_dispatcher.py`.
