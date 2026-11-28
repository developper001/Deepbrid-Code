from __future__ import annotations

import re
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from src.ai_api import (
    AiAssistant,
    AiChatResponse,
    AiConversation,
    AiMediaFile,
    AiPrompt,
)
from src.app import DeepbridCodeApp
from src.context import build_prompt
from src.settings import (
    DARK_THEME,
    DIAGNOSTICS_ENABLED,
    LAST_PROJECT,
    OUTPUT_LOG_PATH,
    REMOVE_IMAGES_AFTER_SEND,
    SELECTED_ASSISTANT,
    SELECTED_MODEL,
    TERMINAL_COMMAND_WHITELIST,
    TERMINAL_TOOLS_ENABLED,
    WEB_SEARCH_ENABLED,
    WRAP_TEXT,
    SettingsStore,
)
from src.personalization_dialog import PersonalizationDialog
from src.settings_dialog import SettingsDialog
from src.terminal_tools import DEFAULT_TERMINAL_COMMAND_WHITELIST


class AppStartupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.api_key_patcher = patch.object(SettingsStore, "get_secret", return_value=None)
        self.api_key_patcher.start()

    def tearDown(self) -> None:
        self.api_key_patcher.stop()

    def test_startup_reopens_saved_project_without_launching_a_browser(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            project.mkdir()
            (project / "main.py").write_text("print('saved')", encoding="utf-8")
            store = SettingsStore(root_path / "settings.sqlite3")
            store.set(LAST_PROJECT, str(project))

            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._startup()

                self.assertEqual(app.project_root, project.resolve())
                self.assertEqual(len(app.tree_paths), 1)
                self.assertFalse(hasattr(app, "chat_browser"))
            finally:
                root.destroy()

    def test_dark_theme_is_restored_and_progress_is_hidden_when_idle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            store = SettingsStore(root_path / "settings.sqlite3")
            store.set_bool(DARK_THEME, True)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    self.assertTrue(app.dark_theme)
                    self.assertTrue(app.wrap_text)
                    self.assertTrue(app.remove_images_after_send)
                    self.assertTrue(root.geometry().startswith("1180x760"))
                    self.assertEqual(app.chat_output.cget("height"), 20)
                    self.assertEqual(app.message.cget("height"), 7)
                    self.assertEqual(app.file_tree.cget("height"), 10)
                    self.assertEqual(app.file_tree.master.grid_rowconfigure(1, "weight"), 0)
                    self.assertEqual(app.file_tree.master.grid_rowconfigure(4, "weight"), 1)
                    self.assertEqual(app.console_toggle_button.cget("text"), "Toggle Console")
                    # toggle pinned in always-visible status bar, outside workspace
                    self.assertIs(app.console_toggle_button.master, app.status_bar)
                    self.assertIs(app.status_bar.master, app.root)
                    action_buttons = app.add_files_button.master.pack_slaves()
                    self.assertLess(
                        action_buttons.index(app.add_files_button),
                        action_buttons.index(app.model_selector),
                    )
                    self.assertLess(
                        action_buttons.index(app.model_selector),
                        action_buttons.index(app.send_button),
                    )
                    self.assertEqual(app.assistant_selector.get(), "Default")
                    self.assertFalse(app.web_enabled)
                    self.assertEqual(app.web_button.cget("text"), "Web: OFF")
                    app.web_var.set(True)
                    app._web_changed()
                    self.assertEqual(app.web_button.cget("text"), "Web: ON")
                    self.assertEqual(
                        app.web_button.cget("style"),
                        "ToggleOn.TCheckbutton",
                    )
                    style = ttk.Style(root)
                    self.assertEqual(
                        style.lookup("TCombobox", "foreground", ("readonly",)),
                        "#e8eee9",
                    )
                    self.assertEqual(
                        style.lookup("TCombobox", "fieldbackground", ("readonly",)),
                        "#171c19",
                    )
                    self.assertEqual(
                        app.output_log_path,
                        str(Path(__file__).resolve().parents[1] / "diagnostics" / "deepbrid-code.log"),
                    )
                    self.assertFalse(app.diagnostics_enabled)
                    self.assertFalse(app.output_log_enabled)
                    self.assertFalse(hasattr(app, "project_label"))
                    self.assertEqual(app.sessions_button.cget("text"), "Conversations")
                    self.assertEqual(app.send_button.cget("text"), "Send")
                    self.assertEqual(app.send_button.pack_info()["side"], "right")
                    self.assertEqual(
                        ttk.Style(root).lookup("ToggleOff.TCheckbutton", "background"),
                        "#8f353d",
                    )
                    with patch.object(app.main_pane, "winfo_height", return_value=600):
                        app._size_project_tree(SimpleNamespace())
                    self.assertEqual(app.file_tree.master.grid_rowconfigure(1, "minsize"), 270)
                    self.assertEqual((app.logo_image.width(), app.logo_image.height()), (48, 48))
                    self.assertEqual(
                        [icon.width() for icon in app.window_icons],
                        [16, 32, 48],
                    )
                    self.assertEqual(app.preview.cget("background"), "#171c19")
                    self.assertFalse(app.progress.winfo_manager())
                    app._initial_sash_set = False
                    with (
                        patch.object(app.main_pane, "winfo_width", return_value=1200),
                        patch.object(app.main_pane, "sashpos") as set_sash,
                    ):
                        app._size_initial_panes(SimpleNamespace())
                    set_sash.assert_called_once_with(0, 300)
                    self.assertFalse(hasattr(app, "add_context_button"))
                    self.assertFalse(hasattr(app, "remove_context_button"))

                    app._start_progress()
                    self.assertEqual(app.progress.winfo_manager(), "pack")
                    app._stop_progress()
                    self.assertFalse(app.progress.winfo_manager())
            finally:
                root.destroy()

    def test_wrap_setting_persists_and_controls_preview_wrap(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            store = SettingsStore(root_path / "settings.sqlite3")
            store.set_bool(WRAP_TEXT, False)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    self.assertFalse(app.wrap_text)
                    self.assertEqual(app.preview.cget("wrap"), "none")
                    app._set_wrap_text(True)
                    self.assertTrue(app.wrap_text)
                    self.assertEqual(app.preview.cget("wrap"), "word")
            finally:
                root.destroy()

    def test_terminal_tools_are_disabled_by_default_and_require_an_open_project(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            project.mkdir()
            store = SettingsStore(root_path / "settings.sqlite3")
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    self.assertFalse(app.allow_terminal_tools)
                    self.assertFalse(app.terminal_tools_var.get())
                    self.assertEqual(
                        app.terminal_tools_button.cget("text"),
                        "Allow safe commands: OFF",
                    )
                    self.assertEqual(
                        app.terminal_tools_button.cget("style"),
                        "ToggleOff.TCheckbutton",
                    )

                    app.terminal_tools_var.set(True)
                    app._set_terminal_tools_enabled()
                    self.assertFalse(app.terminal_tools_var.get())
                    self.assertFalse(
                        store.get_bool(TERMINAL_TOOLS_ENABLED, default=False)
                    )

                    app._load_project(project)
                    app.terminal_tools_var.set(True)
                    app._set_terminal_tools_enabled()
                    self.assertTrue(app.allow_terminal_tools)
                    self.assertEqual(
                        app.terminal_tools_button.cget("text"),
                        "Allow safe commands: ON",
                    )
                    self.assertEqual(
                        app.terminal_tools_button.cget("style"),
                        "ToggleOn.TCheckbutton",
                    )
                    self.assertTrue(
                        store.get_bool(TERMINAL_TOOLS_ENABLED, default=False)
                    )
                    app.terminal_tools_var.set(False)
                    app._set_terminal_tools_enabled()
                    self.assertFalse(
                        store.get_bool(TERMINAL_TOOLS_ENABLED, default=True)
                    )
            finally:
                root.destroy()

    def test_web_search_preference_is_loaded_and_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            store = SettingsStore(root_path / "settings.sqlite3")
            store.set_bool(WEB_SEARCH_ENABLED, True)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    self.assertTrue(app.web_enabled)
                    self.assertTrue(app.web_var.get())
                    self.assertEqual(app.web_button.cget("text"), "Web: ON")
                    self.assertEqual(
                        app.web_button.cget("style"),
                        "ToggleOn.TCheckbutton",
                    )

                    app.web_var.set(False)
                    app._web_changed()
                    self.assertFalse(app.web_enabled)
                    self.assertFalse(store.get_bool(WEB_SEARCH_ENABLED, default=True))
                    self.assertEqual(app.web_button.cget("text"), "Web: OFF")

                    app.web_var.set(True)
                    app._web_changed()
                    self.assertTrue(app.web_enabled)
                    self.assertTrue(store.get_bool(WEB_SEARCH_ENABLED, default=False))
                    self.assertEqual(app.web_button.cget("text"), "Web: ON")
            finally:
                root.destroy()

    def test_model_and_assistant_preferences_are_saved_and_restored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            store = SettingsStore(root_path / "settings.sqlite3")
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.model_selector.set("GPT-6 Luna · Fast")
                    app._model_changed(SimpleNamespace())
                    self.assertEqual(store.get(SELECTED_MODEL), "gpt-6-luna")

                    assistant = AiAssistant("assistant-7", "Code Helper", "")
                    app.api_assistants = [assistant]
                    app.assistant_selector.configure(
                        values=("Default", assistant.label)
                    )
                    app.assistant_selector.set(assistant.label)
                    app._assistant_changed(SimpleNamespace())
                    self.assertEqual(store.get(SELECTED_ASSISTANT), "assistant-7")
            finally:
                root.destroy()

            restored_root = tk.Tk()
            restored_root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", store.database_path),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    restored_app = DeepbridCodeApp(restored_root)
                    self.assertEqual(
                        restored_app.model_selector.get(),
                        "GPT-6 Luna · Fast",
                    )
                    self.assertEqual(
                        restored_app.assistant_selector.get(),
                        "Default",
                    )
                    restored_app.api_options_events.put(
                        (
                            "success",
                            (
                                restored_app.api_key_generation,
                                list(restored_app.api_models),
                                [assistant],
                            ),
                        )
                    )
                    restored_app._poll_api_options_events()
                    self.assertEqual(
                        restored_app.model_selector.get(),
                        "GPT-6 Luna · Fast",
                    )
                    self.assertEqual(
                        restored_app.assistant_selector.get(),
                        assistant.label,
                    )
                    self.assertEqual(restored_app.ai_assistant, "assistant-7")
            finally:
                restored_root.destroy()

    def test_project_file_context_menu_adds_the_selected_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            project.mkdir()
            (project / "main.py").write_text("print('hello')", encoding="utf-8")
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._load_project(project)
                    item = "f:main.py"
                    event = SimpleNamespace(y=10, x_root=20, y_root=30)
                    with (
                        patch.object(app.file_tree, "identify_row", return_value=item),
                        patch.object(app.file_context_menu, "tk_popup") as popup,
                    ):
                        self.assertEqual(app._show_file_context_menu(event), "break")
                    self.assertEqual(app.file_tree.selection(), (item,))
                    popup.assert_called_once_with(20, 30)

                    app.file_context_menu.invoke(0)
                    self.assertEqual(len(app.context_files), 1)
                    self.assertEqual(app.file_tree.item(item, "text"), "* main.py")
                    self.assertIn("Added main.py", app.status.get())
            finally:
                root.destroy()

    def test_right_click_context_menu_adds_and_removes_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            project.mkdir()
            (project / "main.py").write_text("print('hello')", encoding="utf-8")
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._load_project(project)
                    item = "f:main.py"
                    event = SimpleNamespace(y=10, x_root=20, y_root=30)
                    with (
                        patch.object(app.file_tree, "identify_row", return_value=item),
                        patch.object(app.file_context_menu, "tk_popup"),
                    ):
                        app._show_file_context_menu(event)
                    self.assertEqual(app.file_context_menu.index("end"), 0)
                    self.assertEqual(
                        app.file_context_menu.entrycget(0, "label"),
                        "Add selected to context",
                    )
                    app.file_context_menu.invoke(0)

                    self.assertEqual(len(app.context_files), 1)
                    self.assertEqual(app.file_tree.item("f:main.py", "text"), "* main.py")
                    self.assertIn("Added main.py", app.status.get())

                    with (
                        patch.object(app.file_tree, "identify_row", return_value=item),
                        patch.object(app.file_context_menu, "tk_popup"),
                    ):
                        app._show_file_context_menu(event)
                    self.assertEqual(app.file_context_menu.index("end"), 1)
                    self.assertEqual(
                        app.file_context_menu.entrycget(1, "label"),
                        "Remove selected from context",
                    )
                    app.file_context_menu.invoke(1)
                    self.assertEqual(len(app.context_files), 0)
                    self.assertEqual(app.file_tree.item("f:main.py", "text"), "main.py")
                    self.assertFalse(hasattr(app, "add_context_button"))
                    self.assertFalse(hasattr(app, "remove_context_button"))
            finally:
                root.destroy()

    def test_directory_context_adds_supported_uploads_and_ignores_unsupported_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            source = project / "src"
            nested = source / "nested"
            nested.mkdir(parents=True)
            (source / "main.py").write_text("print('hello')", encoding="utf-8")
            (nested / "README").write_text("read me", encoding="utf-8")
            (nested / "report.pdf").write_bytes(b"\x00\x01document")
            (source / "asset.bin").write_bytes(b"\x00\x01\xff")
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._load_project(project)
                    item = "d:src"
                    event = SimpleNamespace(y=10, x_root=20, y_root=30)
                    with (
                        patch.object(app.file_tree, "identify_row", return_value=item),
                        patch.object(app.file_context_menu, "tk_popup"),
                    ):
                        app._show_file_context_menu(event)
                    app.file_context_menu.invoke(0)

                    self.assertEqual(len(app.context_files), 3)
                    self.assertEqual(
                        {context.label for context in app.context_files.values()},
                        {"src/main.py", "src/nested/README", "src/nested/report.pdf"},
                    )
                    self.assertIn("Ignored 1 unsupported file", app.status.get())
                    self.assertIn("asset.bin", {path.name for path in app.tree_paths.values()})
                    with (
                        patch.object(app.file_tree, "identify_row", return_value=item),
                        patch.object(app.file_context_menu, "tk_popup"),
                    ):
                        app._show_file_context_menu(event)
                    self.assertEqual(app.file_context_menu.index("end"), 1)
                    app.file_context_menu.invoke(1)
                    self.assertFalse(app.context_files)
                    self.assertEqual(app.file_tree.item("f:src/main.py", "text"), "main.py")
            finally:
                root.destroy()

    def test_selected_folders_share_add_and_remove_context_actions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            first = project / "first"
            second = project / "second"
            first.mkdir(parents=True)
            second.mkdir()
            (first / "one.py").write_text("one", encoding="utf-8")
            (first / "two.txt").write_text("two", encoding="utf-8")
            (second / "three.md").write_text("three", encoding="utf-8")
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._load_project(project)
                    first_row = "d:first"
                    second_row = "d:second"
                    app.file_tree.selection_set(first_row, second_row)
                    event = SimpleNamespace(y=10, x_root=20, y_root=30)
                    with (
                        patch.object(app.file_tree, "identify_row", return_value=first_row),
                        patch.object(app.file_context_menu, "tk_popup"),
                    ):
                        app._show_file_context_menu(event)
                    self.assertEqual(app.file_context_menu.index("end"), 0)
                    app.file_context_menu.invoke(0)
                    self.assertEqual(len(app.context_files), 3)

                    app.file_tree.selection_set(first_row, second_row)
                    with (
                        patch.object(app.file_tree, "identify_row", return_value=first_row),
                        patch.object(app.file_context_menu, "tk_popup"),
                    ):
                        app._show_file_context_menu(event)
                    self.assertEqual(app.file_context_menu.index("end"), 1)
                    self.assertEqual(
                        app.file_context_menu.entrycget(1, "label"),
                        "Remove selected from context",
                    )
                    app.file_context_menu.invoke(1)
                    self.assertFalse(app.context_files)
            finally:
                root.destroy()

    def test_pasting_clipboard_image_adds_visible_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                    patch("src.app.ImageGrab.grabclipboard", return_value=Image.new("RGB", (4, 4), "red")),
                ):
                    app = DeepbridCodeApp(root)
                    result = app._paste_clipboard_image(SimpleNamespace())

                    self.assertEqual(result, "break")
                    self.assertEqual(len(app.context_files), 1)
                    item = next(iter(app.context_files.values()))
                    self.assertEqual(item.kind, "image")
                    self.assertTrue(item.external)
                    self.assertTrue(item.path.is_file())
                    self.assertEqual(
                        app.additional_files_tree.item("context:additional:1", "text"),
                        "* Clipboard image 1",
                    )
                    self.assertIn("Additional files (1)", app.additional_files_label.cget("text"))
                    self.assertEqual(len(app.additional_file_thumbnails), 1)
                    self.assertIn("Added clipboard-1.png", app.status.get())
                    app.additional_files_tree.selection_set("context:additional:1")
                    app._remove_selected_context()
                    self.assertFalse(app.context_files)
                    self.assertFalse(app.additional_files_frame.winfo_manager())
                    app._cleanup_clipboard_images()
                    self.assertIsNone(app.clipboard_image_directory)
            finally:
                root.destroy()

    def test_pasting_windows_clipboard_image_path_attaches_image_not_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            source_image = root_path / "ScreenClip" / "screen.png"
            source_image.parent.mkdir()
            Image.new("RGB", (4, 4), "blue").save(source_image)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                    patch("src.app.ImageGrab.grabclipboard", return_value=[str(source_image)]),
                ):
                    app = DeepbridCodeApp(root)
                    result = app._paste_clipboard_image(SimpleNamespace())
                    prompt = build_prompt(
                        "Can you describe this image?",
                        list(app.context_files.values()),
                    )

                    self.assertEqual(result, "break")
                    self.assertEqual(len(app.context_files), 1)
                    self.assertIn("[Selected image: Clipboard image 1]", prompt)
                    self.assertNotIn(str(source_image), prompt)
                    self.assertNotIn("ScreenClip", prompt)
                    context_iid = app.context_tree_iids[
                        str(next(iter(app.context_files.values())).path)
                    ]
                    self.assertTrue(app.additional_files_tree.exists(context_iid))
                    app.additional_files_tree.selection_set(context_iid)
                    app._remove_selected_context()
                    self.assertEqual(len(app.context_files), 0)
                    self.assertFalse(app.additional_files_tree.exists(context_iid))
                    app._cleanup_clipboard_images()
            finally:
                root.destroy()

    def test_pasting_clipboard_text_path_to_image_is_added_as_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            image_path = root_path / "screenshot.png"
            Image.new("RGB", (4, 4), "green").save(image_path)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                    patch("src.app.ImageGrab.grabclipboard", return_value=None),
                    patch.object(root, "clipboard_get", return_value=str(image_path)),
                ):
                    app = DeepbridCodeApp(root)
                    self.assertEqual(app._paste_clipboard_image(SimpleNamespace()), "break")
                    self.assertEqual(len(app.context_files), 1)
                    app._cleanup_clipboard_images()
            finally:
                root.destroy()

    def test_manual_file_picker_adds_external_uploads_to_additional_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            source = root_path / "large-report.pdf"
            source.write_bytes(b"\x00binary document")
            image = root_path / "manual-image.png"
            Image.new("RGB", (4, 4), "blue").save(image)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    with patch(
                        "src.app.filedialog.askopenfilenames",
                        return_value=(str(source), str(image)),
                    ) as picker:
                        app._add_additional_files()

                    picker.assert_called_once()
                    self.assertEqual(len(app.context_files), 2)
                    items = {item.path.name: item for item in app.context_files.values()}
                    item = items[source.name]
                    self.assertEqual(item.kind, "file")
                    self.assertTrue(item.external)
                    self.assertEqual(items[image.name].kind, "image")
                    self.assertFalse(items[image.name].show_thumbnail)
                    self.assertEqual(
                        app.additional_files_tree.item(
                            app.context_tree_iids[str(image.resolve())],
                            "image",
                        ),
                        "",
                    )
                    self.assertIn(
                        source.name,
                        app.additional_files_tree.item(
                            app.context_tree_iids[str(source.resolve())],
                            "text",
                        ),
                    )
                    self.assertIn(
                        f"[Selected file: {source.name}]",
                        build_prompt("Summarize this document", [item]),
                    )
                    self.assertIn("Additional files (2)", app.additional_files_label.cget("text"))
            finally:
                root.destroy()

    def test_accepted_send_removes_image_context_when_preference_is_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                    patch("src.app.ImageGrab.grabclipboard", return_value=Image.new("RGB", (4, 4), "red")),
                    patch.object(root, "after", return_value="after-id"),
                ):
                    app = DeepbridCodeApp(root)
                    app._paste_clipboard_image(SimpleNamespace())
                    image_key = next(iter(app.context_files))
                    app.pending_image_context_keys = [image_key]
                    app.pending_remove_images_after_send = True
                    app.chat_events.put(("chat-submitted", ""))
                    app._poll_chat_events()

                    self.assertNotIn(image_key, app.context_files)
                    self.assertTrue(app.remove_images_after_send)
                    self.assertTrue(app.settings.get_bool(REMOVE_IMAGES_AFTER_SEND, default=True))
                    app._cleanup_clipboard_images()
            finally:
                root.destroy()

    def test_plain_clipboard_text_uses_normal_paste_behavior(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                    patch("src.app.ImageGrab.grabclipboard", return_value=None),
                    patch.object(root, "clipboard_get", return_value="ordinary text"),
                ):
                    app = DeepbridCodeApp(root)
                    self.assertIsNone(app._paste_clipboard_image(SimpleNamespace()))
                    self.assertEqual(len(app.context_files), 0)
            finally:
                root.destroy()

    def test_each_prompt_has_a_timestamped_separator(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._append_chat("You", "First prompt")
                    app._append_chat("Deepbrid AI", "First response")
                    app._append_chat("You", "Second prompt")
                    transcript = app.chat_output.get("1.0", "end")

                    self.assertEqual(
                        len(re.findall(r"-{20} \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} -{20}", transcript)),
                        2,
                    )
                    self.assertLess(
                        transcript.index("First prompt"),
                        transcript.index("Second prompt"),
                    )
            finally:
                root.destroy()

    def test_settings_dialog_persists_dark_theme_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    dialog = SettingsDialog(
                        root,
                        app.settings,
                        app.dark_theme,
                        app._set_dark_theme,
                        app.wrap_text,
                        app._set_wrap_text,
                        app.remove_images_after_send,
                        app._set_remove_images_after_send,
                        app.diagnostics_enabled,
                        app._set_diagnostics_enabled,
                        app.output_log_path,
                        app._set_output_logging,
                        app.api_key,
                        app._set_api_key,
                        app.terminal_command_whitelist,
                        app._set_terminal_command_whitelist,
                    )
                    self.assertIsInstance(dialog.settings_canvas, tk.Canvas)
                    self.assertIsInstance(dialog.settings_scrollbar, ttk.Scrollbar)
                    with patch.object(dialog.settings_canvas, "yview_scroll") as scroll:
                        self.assertEqual(
                            dialog._scroll_settings(SimpleNamespace(delta=-120)),
                            "break",
                        )
                        scroll.assert_called_once_with(1, "units")
                    dialog.api_key.set("unsaved-test-key")
                    with (
                        patch("src.settings_dialog.DeepbridApiClient") as api_client,
                        patch("src.settings_dialog.threading.Thread") as thread,
                    ):
                        dialog._test_api_key()
                        api_client.assert_not_called()
                        worker = thread.call_args.kwargs
                        worker["target"](*worker["args"])
                        self.assertIsNotNone(dialog.api_key_test_after_id)
                        dialog.dialog.after_cancel(dialog.api_key_test_after_id)
                        dialog.api_key_test_after_id = None
                        dialog._poll_api_key_test_events()
                    api_client.assert_called_once_with("unsaved-test-key")
                    api_client.return_value.list_models.assert_called_once_with()
                    api_client.return_value.list_assistants.assert_called_once_with()
                    self.assertIn("works", dialog.api_key_status.get())
                    self.assertEqual(
                        str(dialog.api_key_test_button.cget("state")),
                        "normal",
                    )
                    self.assertEqual(app.api_key, "")
                    self.assertEqual(
                        dialog._scroll_settings(SimpleNamespace(num=5)),
                        "break",
                    )
                    dialog.dark_theme.set(True)
                    dialog._save_dark_theme()
                    dialog.wrap_text.set(False)
                    dialog._save_wrap_text()
                    dialog.remove_images_after_send.set(False)
                    dialog._save_remove_images_after_send()
                    dialog._open_terminal_whitelist()
                    whitelist = dialog.terminal_whitelist_dialog
                    self.assertIsNotNone(whitelist)
                    assert whitelist is not None
                    patterns_without_ls = tuple(
                        pattern
                        for pattern in app.terminal_command_whitelist
                        if pattern != "ls"
                    )
                    whitelist.pattern_editor.delete("1.0", "end")
                    whitelist.pattern_editor.insert(
                        "1.0",
                        "\n".join(patterns_without_ls),
                    )
                    whitelist._save()
                    self.assertNotIn("ls", app.terminal_command_whitelist)
                    self.assertEqual(
                        app.settings.get(TERMINAL_COMMAND_WHITELIST),
                        "\n".join(patterns_without_ls),
                    )
                    dialog._open_terminal_whitelist()
                    empty_whitelist = dialog.terminal_whitelist_dialog
                    self.assertIsNotNone(empty_whitelist)
                    assert empty_whitelist is not None
                    empty_whitelist.pattern_editor.delete("1.0", "end")
                    empty_whitelist._save()
                    self.assertTrue(empty_whitelist.dialog.winfo_exists())
                    self.assertIn("at least one", empty_whitelist.status.get())
                    empty_whitelist.dialog.destroy()
                    self.assertFalse(hasattr(dialog, "output_log_enabled"))
                    self.assertFalse(app.diagnostics_enabled)
                    log_path = root_path / "diagnostics.log"
                    dialog.output_log_path.set(str(log_path))
                    dialog._save_output_logging()
                    self.assertFalse(app.output_log_enabled)
                    dialog.diagnostics_enabled.set(True)
                    dialog._save_diagnostics_enabled()
                    self.assertTrue(app.output_log_enabled)
                    self.assertEqual(app.settings.get(OUTPUT_LOG_PATH), str(log_path))
                    dialog._clear_output_log_path()

                self.assertTrue(app.dark_theme)
                self.assertTrue(app.settings.get_bool(DARK_THEME, default=False))
                self.assertFalse(app.settings.get_bool(WRAP_TEXT, default=True))
                self.assertFalse(app.wrap_text)
                self.assertFalse(app.remove_images_after_send)
                self.assertFalse(
                    app.settings.get_bool(REMOVE_IMAGES_AFTER_SEND, default=True)
                )
                self.assertFalse(app.output_log_enabled)
                self.assertTrue(app.diagnostics_enabled)
                self.assertEqual(app.settings.get(OUTPUT_LOG_PATH), "")
                self.assertTrue(app.settings.get_bool(DIAGNOSTICS_ENABLED, default=False))
                self.assertEqual(dialog.status.get(), "Saved.")
                dialog.dialog.destroy()
            finally:
                root.destroy()

    def test_bottom_console_and_path_controlled_file_logging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            log_path = root_path / "logs" / "deepbrid-code.log"
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app._set_output_logging(str(log_path))
                    self.assertFalse(app.output_log_enabled)
                    app._set_diagnostics_enabled(True)
                    app._log("A diagnostic message")
                    app._toggle_console()

                    self.assertTrue(log_path.is_file())
                    self.assertIn(str(app.console_panel), app.workspace.panes())
                    self.assertTrue(app.console_visible)
                    self.assertIn("A diagnostic message", log_path.read_text(encoding="utf-8"))
                    self.assertIn(
                        "A diagnostic message",
                        app.console_output.get("1.0", "end"),
                    )
                    self.assertEqual(app.settings.get(OUTPUT_LOG_PATH), str(log_path))
                    self.assertIn("A diagnostic message", app.console_history[-1])
                    app._toggle_console()
                    self.assertNotIn(str(app.console_panel), app.workspace.panes())
                    self.assertFalse(app.console_visible)
                    app._set_output_logging("")
                    app._log("Not written to file")
                    self.assertFalse(app.output_log_enabled)
                    self.assertEqual(app.settings.get(OUTPUT_LOG_PATH), "")
                    self.assertNotIn(
                        "Not written to file",
                        log_path.read_text(encoding="utf-8"),
                    )
            finally:
                root.destroy()

    def test_sessions_modal_lists_searches_and_opens_loaded_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    with patch.object(app, "_start_sessions_request") as request:
                        app._open_sessions()
                    request.assert_called_once_with("list")
                    app.sessions = [
                        AiConversation("23", "Code review", "Today", "gpt-6.1-sol", True),
                        AiConversation("24", "Research", "Yesterday", "gpt-6-luna"),
                    ]
                    app._filter_sessions()
                    self.assertEqual(len(app.session_rows), 2)
                    app.sessions_filter.set("research")
                    self.assertEqual(len(app.session_rows), 1)
                    row, session = next(iter(app.session_rows.items()))
                    self.assertEqual(session.conversation_id, "24")
                    app.sessions_tree.selection_set(row)
                    with patch.object(app, "_start_sessions_request") as open_request:
                        app._open_selected_session()
                    open_request.assert_called_once_with("open", "24")
                    app._close_sessions()
                    self.assertIsNone(app.sessions_window)
            finally:
                root.destroy()

    def test_model_assistant_web_defaults_and_send_state_are_wired(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.api_key = "test-api-key"
                    app.message.insert("1.0", "Review")
                    with patch("src.app.threading.Thread") as thread:
                        app._send()
                    args = thread.call_args.kwargs["args"]
                    self.assertEqual(
                        args[-3:],
                        ("gpt-6.1-sol", None, False),
                    )
                    self.assertEqual(app.model_selector.get(), "GPT-6.1 Sol · Best")
                    self.assertEqual(app.assistant_selector.get(), "Default")
                    self.assertFalse(app.web_var.get())
                    self.assertEqual(app.send_button.cget("text"), "Stop")
                    self.assertEqual(str(app.send_button.cget("state")), "disabled")
            finally:
                root.destroy()

    def test_enabled_terminal_tools_add_protocol_only_to_the_api_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            project = root_path / "project"
            project.mkdir()
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.api_key = "test-api-key"
                    app._load_project(project)
                    app.allow_terminal_tools = True
                    app.terminal_command_whitelist = ("python --version",)
                    app.terminal_tools_var.set(True)
                    app.message.insert("1.0", "List the project files.")
                    with patch("src.app.threading.Thread") as thread:
                        app._send()

                    api_prompt = thread.call_args.kwargs["args"][0]
                    transcript = app.chat_output.get("1.0", "end")
                    self.assertIn("deepbrid_tool", api_prompt)
                    self.assertIn("List the project files.", api_prompt)
                    self.assertIn("python --version", api_prompt)
                    self.assertNotIn("git status --short --branch", api_prompt)
                    self.assertNotIn("deepbrid_tool", transcript)
                    self.assertTrue(app.chat_tool_mode)
                    diagnostics = "\n".join(app.console_history)
                    self.assertIn("POST /api/v1/ai/chat", diagnostics)
                    self.assertIn("safe_commands_setting=on", diagnostics)
                    self.assertIn("terminal_protocol=included", diagnostics)
                    self.assertIn("whitelist_entries=1", diagnostics)
                    self.assertIn("base_prompt_chars=", diagnostics)
                    self.assertNotIn("List the project files.", diagnostics)
            finally:
                root.destroy()

    def test_terminal_command_requires_approval_before_worker_starts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.project_root = root_path
                    app.active_project_root = root_path
                    app.active_terminal_command_whitelist = (
                        DEFAULT_TERMINAL_COMMAND_WHITELIST
                    )
                    app.allow_terminal_tools = True
                    app.terminal_always_allow = False
                    app.chat_tool_mode = True
                    app.chat_request_active = True
                    app.active_chat_options = ("gpt-6.1-sol", None, False)
                    with (
                        patch("src.app.messagebox.askyesno", return_value=True) as confirm,
                        patch("src.app.threading.Thread") as thread,
                    ):
                        app._handle_terminal_tool_request("ls")

                    confirmation = confirm.call_args.args[1]
                    self.assertIn("ls", confirmation)
                    self.assertIn(str(root_path), confirmation)
                    thread.assert_called_once()
                    self.assertEqual(
                        thread.call_args.kwargs["args"],
                        ("ls", root_path, DEFAULT_TERMINAL_COMMAND_WHITELIST),
                    )
                    self.assertEqual(
                        thread.call_args.kwargs["target"].__name__,
                        "_terminal_command_worker",
                    )
                    thread.return_value.start.assert_called_once()
            finally:
                root.destroy()

    def test_terminal_always_allow_skips_confirmation_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    # default: always allow, no per-command confirmation
                    self.assertTrue(app.terminal_always_allow)
                    app.allow_terminal_tools = True
                    app.chat_tool_mode = True
                    app.chat_request_active = True
                    app.active_project_root = root_path
                    app.active_terminal_command_whitelist = DEFAULT_TERMINAL_COMMAND_WHITELIST
                    app.active_chat_options = ("gpt-6.1-sol", None, False)
                    with (
                        patch("src.app.messagebox.askyesno", return_value=False) as confirm,
                        patch("src.app.threading.Thread") as thread,
                    ):
                        app._handle_terminal_tool_request("ls")
                    confirm.assert_not_called()
                    thread.assert_called_once()
                    self.assertEqual(thread.call_args.kwargs["target"].__name__, "_terminal_command_worker")
                    # toggle off -> ask again
                    app._set_terminal_always_allow(False)
                    self.assertFalse(app.terminal_always_allow)
                    with (
                        patch("src.app.messagebox.askyesno", return_value=False) as confirm2,
                        patch("src.app.threading.Thread") as thread2,
                    ):
                        app._handle_terminal_tool_request("ls")
                    confirm2.assert_called_once()
            finally:
                root.destroy()

    def test_declined_terminal_request_is_not_run_and_assistant_gets_the_denial(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.allow_terminal_tools = True
                    app.terminal_always_allow = False
                    app.chat_tool_mode = True
                    app.chat_request_active = True
                    app.active_project_root = root_path
                    app.active_terminal_command_whitelist = (
                        DEFAULT_TERMINAL_COMMAND_WHITELIST
                    )
                    app.active_chat_options = ("gpt-6.1-sol", None, False)
                    app.chat_events.put(
                        (
                            "chat-success",
                            AiChatResponse(
                                '{"deepbrid_tool":"terminal","command":"ls"}',
                                "42",
                            ),
                        )
                    )
                    with (
                        patch("src.app.messagebox.askyesno", return_value=False) as confirm,
                        patch("src.app.threading.Thread") as thread,
                    ):
                        app._poll_chat_events()

                    confirm.assert_called_once()
                    self.assertEqual(
                        thread.call_args.kwargs["target"].__name__,
                        "_chat_worker",
                    )
                    self.assertIn("declined", thread.call_args.kwargs["args"][0])
                    self.assertNotIn(
                        '{"deepbrid_tool":"terminal","command":"ls"}',
                        app.chat_output.get("1.0", "end"),
                    )
                    self.assertTrue(app.chat_request_active)
            finally:
                root.destroy()

    def test_streamed_response_displays_generated_media_controls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.chat_request_active = True
                    app.chat_events.put(("chat-start", "42"))
                    app.chat_events.put(("chat-delta", "A generated scene"))
                    app.chat_events.put(
                        (
                            "chat-success",
                            AiChatResponse(
                                "A generated scene",
                                "42",
                                (
                                    AiMediaFile(
                                        93,
                                        "generated",
                                        "scene.png",
                                        "",
                                        1200,
                                        "/api/v1/ai/media?id=93",
                                    ),
                                ),
                            ),
                        )
                    )
                    app._poll_chat_events()

                    output = app.chat_output.get("1.0", "end")
                    self.assertIn("A generated scene", output)
                    self.assertEqual(app.api_conversation_id, "42")
                    self.assertEqual(len(app.chat_output.window_names()), 2)
                    self.assertFalse(app.chat_request_active)
            finally:
                root.destroy()

    def test_generate_image_action_uses_prompt_and_current_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.api_key = "test-api-key"
                    app.api_conversation_id = "42"
                    with (
                        patch("src.app.simpledialog.askstring", return_value="A lighthouse"),
                        patch("src.app.threading.Thread") as thread,
                    ):
                        app._generate_image_dialog()

                    self.assertTrue(app.image_generation_active)
                    self.assertEqual(
                        thread.call_args.kwargs["args"],
                        ("A lighthouse", "42"),
                    )
                    self.assertIn("Generate image: A lighthouse", app.chat_output.get("1.0", "end"))
                    app._set_image_generation_idle()
            finally:
                root.destroy()

    def test_personalization_dialog_builds_prompt_and_memory_controls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = tk.Tk()
            root.withdraw()
            inserted: list[str] = []
            try:
                with (
                    patch("src.personalization_dialog.threading.Thread"),
                    patch("src.personalization_dialog.DeepbridApiClient") as client_type,
                ):
                    dialog = PersonalizationDialog(
                        root,
                        "test-api-key",
                        inserted.append,
                        {
                            "background": "#202522",
                            "field": "#171c19",
                            "foreground": "#e8eee9",
                            "selection": "#2e426e",
                        },
                    )
                    client = client_type.return_value
                    client.list_prompts.return_value = [
                        AiPrompt("3", "Review", "Review this code")
                    ]
                    dialog._request_worker(
                        "prompts",
                        "create",
                        None,
                        {"title": "Review", "body": "Review this code"},
                    )
                    dialog._poll_events()
                    client.create_prompt.assert_called_once_with(
                        "Review",
                        "Review this code",
                    )

                self.assertEqual(len(dialog.trees), 2)
                self.assertEqual(len(dialog.editors), 2)
                self.assertEqual(
                    dialog.editors["prompts"].cget("background"),
                    "#171c19",
                )
                self.assertEqual(len(dialog.buttons["prompts"]), 4)
                self.assertEqual(len(dialog.buttons["memories"]), 4)
                self.assertIn("3", dialog.records["prompts"])
                dialog.records["prompts"]["3"] = AiPrompt(
                    "3",
                    "Review",
                    "Review this code",
                )
                dialog.selected_ids["prompts"] = "3"
                dialog._insert_selected_prompt()
                self.assertEqual(inserted, ["Review this code"])
                dialog._close()
            finally:
                root.destroy()

    def test_console_defaults_to_one_third_and_remembers_resized_height(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    with (
                        patch.object(app.root, "after", return_value="console-after-id") as after,
                        patch.object(app.workspace, "winfo_height", return_value=900),
                        patch.object(app.workspace, "sashpos") as set_sash,
                    ):
                        app._toggle_console()
                        after.assert_called_once_with(50, app._restore_console_pane)
                        app._restore_console_pane()
                        set_sash.assert_called_with(0, 600)

                    with (
                        patch.object(app.workspace, "winfo_height", return_value=900),
                        patch.object(app.workspace, "sashpos", return_value=500),
                    ):
                        app._toggle_console()
                    self.assertEqual(app.console_sash_position, 500)

                    with (
                        patch.object(app.root, "after"),
                        patch.object(app.workspace, "winfo_height", return_value=900),
                        patch.object(app.workspace, "sashpos") as set_sash,
                    ):
                        app._toggle_console()
                        app._restore_console_pane()
                    set_sash.assert_called_with(0, 500)
            finally:
                root.destroy()

    def test_enter_sends_and_control_enter_inserts_newline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    with patch.object(app, "_send") as send:
                        self.assertEqual(app._send_on_return(SimpleNamespace()), "break")
                    send.assert_called_once_with()

                    app.message.insert("1.0", "first")
                    app.message.mark_set("insert", "end-1c")
                    self.assertEqual(
                        app._insert_message_newline(SimpleNamespace(widget=app.message)),
                        "break",
                    )
                    app.message.insert("insert", "second")
                    self.assertEqual(app.message.get("1.0", "end-1c"), "first\nsecond")
            finally:
                root.destroy()

    def test_send_submits_directly_without_a_confirmation_window(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root_path = Path(temporary_directory)
            root = tk.Tk()
            root.withdraw()
            try:
                with (
                    patch("src.app.SETTINGS_DATABASE", root_path / "settings.sqlite3"),
                    patch("src.app.APP_DATA_DIR", root_path),
                ):
                    app = DeepbridCodeApp(root)
                    app.api_key = "test-api-key"
                    app.message.insert("1.0", "What is 3 minus 1?")
                    with (
                        patch("src.app.threading.Thread") as thread,
                        patch("src.app.tk.Toplevel", side_effect=AssertionError("unexpected dialog")),
                    ):
                        app._send()

                thread.assert_called_once()
                thread.return_value.start.assert_called_once()
                self.assertTrue(app.chat_request_active)
                self.assertEqual(app.status.get(), "Sending message to Deepbrid AI Chat. Waiting for its response...")
                self.assertIn("What is 3 minus 1?", app.chat_output.get("1.0", "end"))
                self.assertEqual(app.message.get("1.0", "end-1c"), "")
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
