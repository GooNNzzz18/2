from __future__ import annotations

import json
import io
import os
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
import sys
from datetime import datetime
from pathlib import Path
from tkinter import filedialog

import ttkbootstrap as ttk
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk
from ttkbootstrap.dialogs import Messagebox

from .config import APP_DIR, HISTORY_FILE, RuntimeSettings, load_settings, save_settings
from .history import HistoryStore
from .models import ProcessingOptions, apply_profile
from .pipeline import PipelineBuilder, diagnostics, discover_runtime, probe_video
from .runner import PipelineRunner


PROFILE_NAMES = {
    "Быстро — просмотр результата": "fast",
    "Сбалансировано — на каждый день": "balanced",
    "Максимальное качество — финальный фильм": "quality",
}

CODEC_NAMES = {
    "H.264 — откроется почти везде": "h264",
    "H.265 — такой же вид, файл меньше": "h265",
    "ProRes 422 HQ — монтаж и архив": "prores",
    "FFV1 — без потерь, большой файл": "ffv1",
}

CONTAINER_NAMES = {"MP4 — телевизоры и телефоны": "mp4", "MKV — универсальный контейнер": "mkv", "MOV — монтаж": "mov"}
RESOLUTION_NAMES = {
    "Как в исходнике": "source", "HD 720p": "720p", "Full HD 1080p": "1080p",
    "2K 1440p": "1440p", "4K для кадра 4:3 (2880×2160)": "4k_43",
    "4K UHD 16:9 с полями (3840×2160)": "4k_uhd",
}
FPS_NAMES = {"Как в исходнике": "source", "20 кадр/с": "20", "25 кадр/с": "25", "30 кадр/с": "30", "50 кадр/с": "50", "60 кадр/с": "60"}
RATE_NAMES = {"Постоянное визуальное качество": "quality", "Заданный битрейт": "bitrate"}
PRESET_NAMES = {"Быстрое сохранение": "fast", "Баланс": "balanced", "Максимальная точность": "quality"}
AUDIO_CODEC_NAMES = {"AAC — совместимый": "aac", "FLAC — без потерь": "flac", "PCM — монтаж": "pcm"}

HELP = {
    "gpu": "Основная нейросетевая обработка идёт на видеокарте. Это заметно быстрее.",
    "cpu": "Процессор параллельно читает кадры и готовит данные для видеокарты.",
    "nvenc": "Готовое видео кодирует отдельный блок NVIDIA — быстрее и почти без нагрузки на процессор.",
    "color": "Добавляет естественный цвет чёрно-белым кадрам.",
    "faces": "Восстанавливает мелкие черты лица. Чем выше точность, тем меньше лицо меняется.",
    "fidelity": "0,80 исправляет сильнее; 0,95 лучше сохраняет исходное лицо. Для старой плёнки обычно 0,90.",
    "gaze": "Сохраняет исходные области глаз, чтобы оба глаза смотрели согласованно.",
    "skin": "Мягко убирает шум с открытой кожи на руках, шее и лице, а не только внутри рамки лица.",
    "clothes": "Сглаживает плёночную шероховатость ткани и затем возвращает чёткий контур рубашки и пиджака.",
    "noise": "Убирает зерно и цветной шум. Слишком сильное значение может замылить детали.",
    "scratches": "Удаляет одиночные белые и чёрные точки и мелкие повреждения плёнки.",
    "4k": "Увеличивает кадр до 4K с восстановлением контуров. Требует больше времени и памяти видеокарты.",
    "speed": "Замедляет только найденные ускоренные участки, чтобы движения выглядели естественно.",
    "music": "Добавляет выбранную музыку. Если файл не указан, создаётся спокойная инструментальная дорожка.",
    "batch": "Сколько кадров видеокарта обрабатывает одновременно. Больше — быстрее, но нужно больше видеопамяти.",
    "quality": "Меньшее число даёт более чистое изображение и больший файл. 16–19 — хорошее качество.",
}


class ThemedMessagebox:
    """Совместимый интерфейс диалогов с единым стилем ttkbootstrap."""

    @staticmethod
    def showinfo(title: str, message: str, parent=None) -> None:
        Messagebox.show_info(message, title, parent=parent)

    @staticmethod
    def showwarning(title: str, message: str, parent=None) -> None:
        Messagebox.show_warning(message, title, parent=parent)

    @staticmethod
    def showerror(title: str, message: str, parent=None) -> None:
        Messagebox.show_error(message, title, parent=parent)

    @staticmethod
    def askyesno(title: str, message: str, parent=None) -> bool:
        result = Messagebox.yesno(message, title, parent=parent)
        return str(result).strip().lower() in {"yes", "да"}


messagebox = ThemedMessagebox()


def format_seconds(value: float) -> str:
    seconds = max(0, int(round(value)))
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


class ToolTip:
    def __init__(self, widget: tk.Widget, text: str):
        self.widget = widget
        self.text = text
        self.popup: tk.Toplevel | None = None
        widget.bind("<Enter>", self.show, add=True)
        widget.bind("<Leave>", self.hide, add=True)

    def show(self, _event=None) -> None:
        if self.popup or not self.text:
            return
        self.popup = tk.Toplevel(self.widget)
        self.popup.wm_overrideredirect(True)
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        self.popup.geometry(f"+{x}+{y}")
        ttk.Label(self.popup, text=self.text, padding=8, wraplength=420,
                  relief="solid", background="#fffbe8").pack()

    def hide(self, _event=None) -> None:
        if self.popup:
            self.popup.destroy()
            self.popup = None


class VideoRestorerApp(ttk.Window):
    def __init__(self):
        initial_options, initial_runtime = load_settings()
        super().__init__(themename="darkly" if initial_runtime.dark_mode else "flatly")
        self.title("AI преобразователь — восстановление архивного видео")
        self.geometry("1360x860")
        self.minsize(780, 520)
        self.option_add("*Font", ("Segoe UI", 10))
        self.options, self.runtime = initial_options, initial_runtime
        self.history = HistoryStore(HISTORY_FILE)
        self.runner: PipelineRunner | None = None
        self.worker: threading.Thread | None = None
        self.current_run_id: int | None = None
        self.current_work_dir: Path | None = None
        self.started_monotonic = 0.0
        self.preview_source_image: Image.Image | None = None
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._media_photo: ImageTk.PhotoImage | None = None
        self._preview_generation = 0
        self._preview_queue: queue.SimpleQueue[tuple[int, Image.Image]] = queue.SimpleQueue()
        self._make_vars()
        self._build_ui()
        self.after(80, self._finish_window_setup)
        self.after(100, self._poll_preview_queue)
        if self.runtime.show_startup_guide:
            self.after(700, self._show_guide)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _finish_window_setup(self) -> None:
        # ttkbootstrap синхронизирует цвета старых Tk-виджетов после их создания,
        # поэтому тёмный экран предпросмотра задаётся после применения темы.
        self.preview_canvas.configure(background="#111a28", highlightbackground="#2b4261")
        self.shell_canvas.configure(background=self.colors["page"])
        self._update_scroll_region()
        try:
            self.state("zoomed")
        except tk.TclError:
            pass

    def _make_vars(self) -> None:
        o = self.options
        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        selected_profile = next((name for name, key in PROFILE_NAMES.items() if key == o.profile), list(PROFILE_NAMES)[1])
        self.profile_var = tk.StringVar(value=selected_profile)
        for name in (
            "use_gpu", "use_cpu", "use_nvenc", "colorize", "restore_faces", "protect_gaze",
            "restore_body_skin", "restore_clothes", "remove_noise", "remove_scratches",
            "upscale_4k", "correct_speed", "add_music", "keep_intermediate",
        ):
            setattr(self, f"{name}_var", tk.BooleanVar(value=getattr(o, name)))
        self.fidelity_var = tk.DoubleVar(value=o.face_fidelity)
        self.batch_var = tk.IntVar(value=o.batch_size)
        self.face_batch_var = tk.IntVar(value=o.face_batch)
        self.detect_var = tk.IntVar(value=o.detect_interval)
        self.restore_interval_var = tk.IntVar(value=o.restore_interval)
        self.denoise_var = tk.DoubleVar(value=o.denoise_strength)
        self.quality_var = tk.IntVar(value=o.quality)
        self.codec_var = tk.StringVar(value=next((name for name, key in CODEC_NAMES.items() if key == o.codec), list(CODEC_NAMES)[0]))
        self.container_var = tk.StringVar(value=next((name for name, key in CONTAINER_NAMES.items() if key == o.container), list(CONTAINER_NAMES)[0]))
        self.resolution_var = tk.StringVar(value=next((name for name, key in RESOLUTION_NAMES.items() if key == o.resolution), list(RESOLUTION_NAMES)[0]))
        self.fps_var = tk.StringVar(value=next((name for name, key in FPS_NAMES.items() if key == o.output_fps), list(FPS_NAMES)[0]))
        self.rate_var = tk.StringVar(value=next((name for name, key in RATE_NAMES.items() if key == o.rate_control), list(RATE_NAMES)[0]))
        self.bitrate_var = tk.DoubleVar(value=o.video_bitrate_mbps)
        self.encoder_preset_var = tk.StringVar(value=next((name for name, key in PRESET_NAMES.items() if key == o.encoder_preset), list(PRESET_NAMES)[1]))
        self.audio_codec_var = tk.StringVar(value=next((name for name, key in AUDIO_CODEC_NAMES.items() if key == o.audio_codec), list(AUDIO_CODEC_NAMES)[0]))
        self.audio_bitrate_var = tk.IntVar(value=o.audio_bitrate_kbps)
        self.audio_rate_var = tk.IntVar(value=o.audio_sample_rate)
        self.faststart_var = tk.BooleanVar(value=o.faststart)
        self.preserve_metadata_var = tk.BooleanVar(value=o.preserve_metadata)
        self.music_var = tk.StringVar(value=o.music_file)
        self.status_var = tk.StringVar(value="Готово к работе")
        self.stage_var = tk.StringVar(value="Выберите исходное видео и место сохранения")
        self.percent_var = tk.StringVar(value="0,0 %")
        self.eta_var = tk.StringVar(value="Осталось: --:--:--")
        self.elapsed_var = tk.StringVar(value="Прошло: 00:00:00")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.dark_mode_var = tk.BooleanVar(value=self.runtime.dark_mode)

    def _app_dir(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).parent
        return Path(__file__).resolve().parents[1]

    def _default_output_dir(self) -> Path:
        return self._app_dir()

    def _create_rounded_button_style(
        self, style: ttk.Style, name: str, colors: tuple[str, str, str, str], foreground: str, surface: str,
    ) -> None:
        """Создаёт растягиваемую кнопку с настоящими скруглёнными углами."""
        images: list[ImageTk.PhotoImage] = []
        for color in colors:
            picture = Image.new("RGBA", (102, 46), (0, 0, 0, 0))
            shadow = Image.new("RGBA", picture.size, (0, 0, 0, 0))
            shadow_alpha = 30 if "Accent" in name or "Success" in name else 12
            ImageDraw.Draw(shadow).rounded_rectangle((5, 6, 97, 41), radius=13, fill=(30, 30, 35, shadow_alpha))
            picture = Image.alpha_composite(picture, shadow.filter(ImageFilter.GaussianBlur(3)))
            ImageDraw.Draw(picture).rounded_rectangle((2, 2, 97, 39), radius=13, fill=color)
            images.append(ImageTk.PhotoImage(picture, master=self))
        self._rounded_button_images.extend(images)
        element = self._button_style_prefix + "_" + name.replace(".", "_") + "_surface"
        style.element_create(
            element, "image", images[0], ("disabled", images[3]), ("pressed", images[2]),
            ("active", images[1]), border=(16, 16, 16, 16), sticky="nsew",
        )
        style.layout(name, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})
        ]})])
        weight = "bold" if "Accent" in name or "Success" in name else "normal"
        style.configure(name, padding=(14, 8), foreground=foreground, background=surface,
                        borderwidth=0, anchor="center", font=("Segoe UI", 10, weight))
        style.map(name, foreground=[("disabled", "#a1a1a6")],
                  background=[("disabled", surface), ("pressed", surface), ("active", surface)])

    def _build_ui(self) -> None:
        if self.runtime.dark_mode:
            palette = {
                "navy": "#242426", "blue": "#64a8ff", "blue_hover": "#8abdff",
                "green": "#30b56a", "green_hover": "#46c47d", "page": "#1c1c1e",
                "panel": "#2c2c2e", "text": "#f5f5f7", "muted": "#a1a1a6",
            }
        else:
            palette = {
                "navy": "#f5f5f7", "blue": "#007aff", "blue_hover": "#0066d6",
                "green": "#30b56a", "green_hover": "#269759", "page": "#f2f2f7",
                "panel": "#ffffff", "text": "#1d1d1f", "muted": "#6e6e73",
            }
        self.colors = palette
        self.configure(background=palette["page"])
        style = ttk.Style()
        style.configure("TFrame", background=palette["page"])
        style.configure("TLabel", background=palette["page"], foreground=palette["text"])
        style.configure("Header.TFrame", background=palette["navy"])
        style.configure("Header.TLabel", background=palette["navy"], foreground=palette["text"])
        style.configure("SubHeader.TLabel", background=palette["navy"], foreground=palette["muted"])
        style.configure("Panel.TFrame", background=palette["panel"])
        style.configure("Panel.TLabel", background=palette["panel"], foreground=palette["text"])
        border_color = "#45454a" if self.runtime.dark_mode else "#d8d8dc"
        tab_idle = "#323236" if self.runtime.dark_mode else "#e8e8ed"
        tab_selected = palette["panel"]
        tab_active = "#3a3a3f" if self.runtime.dark_mode else "#eeeef2"
        style.configure("TLabelframe", background=palette["panel"], bordercolor=border_color, relief="solid")
        style.configure("TLabelframe.Label", background=palette["panel"], foreground=palette["text"], font=("Segoe UI", 10, "bold"))
        style.configure("TNotebook", background=palette["page"], borderwidth=0)
        style.configure("TNotebook.Tab", background=tab_idle, foreground=palette["muted"], padding=(16, 8), font=("Segoe UI", 10, "bold"))
        style.map("TNotebook.Tab", background=[("selected", tab_selected), ("active", tab_active)],
                  foreground=[("selected", palette["blue"]), ("active", palette["text"])])
        style.configure("Mac.TNotebook", background=palette["page"], borderwidth=0)
        style.configure("Mac.TNotebook.Tab", background=tab_idle, foreground=palette["muted"],
                        padding=(16, 8), font=("Segoe UI", 10, "bold"), borderwidth=0)
        style.map("Mac.TNotebook.Tab", background=[("selected", tab_selected), ("active", tab_active)],
                  foreground=[("selected", palette["blue"]), ("active", palette["text"])])
        style.configure("Ribbon.TButton", padding=(14, 10), font=("Segoe UI", 10, "bold"),
                        background="#ffffff", foreground=palette["navy"], bordercolor="#bdcbe0")
        style.map("Ribbon.TButton", background=[("active", "#e5effb")])
        style.configure("Accent.TButton", padding=(13, 8), font=("Segoe UI", 10, "bold"),
                        background=palette["blue"], foreground="white", bordercolor=palette["blue"])
        style.map("Accent.TButton", background=[("active", palette["blue_hover"]), ("disabled", "#9eb4d0")])
        style.configure("Start.TButton", padding=(20, 12), font=("Segoe UI", 11, "bold"),
                        background=palette["green"], foreground="white", bordercolor=palette["green"])
        style.map("Start.TButton", background=[("active", palette["green_hover"]), ("disabled", "#9ab9ad")])
        style.configure("Horizontal.TProgressbar", background=palette["blue"], troughcolor=border_color, bordercolor=border_color)
        self._rounded_button_images: list[ImageTk.PhotoImage] = []
        self._button_style_prefix = "Dark" if self.runtime.dark_mode else "Light"
        self._styled_modes = {"dark" if self.runtime.dark_mode else "light"}
        accent_colors = (("#163a5f", "#1d4d7a", "#235d91", "#343438") if self.runtime.dark_mode else
                         ("#e6f1ff", "#d4e8ff", "#c6e0ff", "#f0f0f3"))
        ghost_colors = ((palette["navy"], "#343438", "#3f3f44", "#303034") if self.runtime.dark_mode else
                        (palette["navy"], "#e5e5ea", "#d8d8dc", "#f0f0f3"))
        panel_colors = ((palette["panel"], "#35465a", "#3b526d", "#343438") if self.runtime.dark_mode else
                        (palette["panel"], "#edf5ff", "#dfedff", "#f0f0f3"))
        page_ghost = ((palette["page"], "#343438", "#3f3f44", "#303034") if self.runtime.dark_mode else
                      (palette["page"], "#e5e5ea", "#d8d8dc", "#f0f0f3"))
        self._create_rounded_button_style(style, "MacHeaderAccent.TButton", accent_colors, palette["blue"], palette["navy"])
        self._create_rounded_button_style(style, "MacHeaderGhost.TButton", ghost_colors, palette["text"], palette["navy"])
        self._create_rounded_button_style(style, "MacPageAccent.TButton", accent_colors, palette["blue"], palette["page"])
        self._create_rounded_button_style(style, "MacPageGhost.TButton", page_ghost, palette["text"], palette["page"])
        self._create_rounded_button_style(style, "MacPanelAccent.TButton", accent_colors, palette["blue"], palette["panel"])
        self._create_rounded_button_style(style, "MacPanelGhost.TButton", panel_colors, palette["blue"], palette["panel"])
        self._create_rounded_button_style(
            style, "MacSuccess.TButton", (palette["green"], palette["green_hover"], "#1f7f4a", "#b9dcc7"),
            "#ffffff", palette["page"],
        )

        shell = ttk.Frame(self)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(0, weight=1)
        self.shell_canvas = tk.Canvas(shell, background=palette["page"], highlightthickness=0,
                                      xscrollincrement=20, yscrollincrement=20)
        self.shell_canvas.grid(row=0, column=0, sticky="nsew")
        self.vertical_scroll = ttk.Scrollbar(shell, orient="vertical", command=self.shell_canvas.yview,
                                             bootstyle="primary-round")
        self.vertical_scroll.grid(row=0, column=1, sticky="ns")
        self.horizontal_scroll = ttk.Scrollbar(shell, orient="horizontal", command=self.shell_canvas.xview,
                                               bootstyle="primary-round")
        self.horizontal_scroll.grid(row=1, column=0, sticky="ew")
        self.shell_canvas.configure(yscrollcommand=self.vertical_scroll.set,
                                    xscrollcommand=self.horizontal_scroll.set)
        self._scrollbar_update_pending = False
        content = ttk.Frame(self.shell_canvas)
        self.content_window = self.shell_canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", lambda _event: self._update_scroll_region())
        self.shell_canvas.bind("<Configure>", self._resize_scroll_content)
        self.bind_all("<MouseWheel>", self._on_mousewheel, add=True)
        self.bind_all("<Shift-MouseWheel>", self._on_shift_mousewheel, add=True)

        title = ttk.Frame(content, padding=(14, 10), style="Header.TFrame")
        title.pack(fill="x")
        traffic = tk.Canvas(title, width=68, height=26, background=palette["navy"], highlightthickness=0)
        traffic.pack(side="left", padx=(0, 14))
        for x, color in ((10, "#ff5f57"), (32, "#febc2e"), (54, "#28c840")):
            traffic.create_oval(x - 7, 6, x + 7, 20, fill=color, outline="")
        ttk.Label(title, text="AI преобразователь", font=("Segoe UI", 18, "bold"), style="Header.TLabel").pack(side="left")
        ttk.Label(title, text="Студия восстановления", font=("Segoe UI", 10), style="SubHeader.TLabel").pack(side="left", padx=14)
        ttk.Button(title, text="История", command=self._show_history, style="MacHeaderGhost.TButton").pack(side="right")
        ttk.Button(title, text="О программе", command=self._show_about, style="MacHeaderGhost.TButton").pack(side="right", padx=(8, 0))
        ttk.Button(title, text="?", width=3, command=self._show_guide, style="MacHeaderAccent.TButton").pack(side="right", padx=(8, 0))
        ttk.Checkbutton(title, text="Тёмная тема", variable=self.dark_mode_var, command=self._toggle_dark_mode,
                        bootstyle="primary-round-toggle").pack(side="right", padx=(12, 2))
        ttk.Button(title, text="Проверить систему", command=self._show_diagnostics,
                   style="MacHeaderGhost.TButton").pack(side="right", padx=8)

        ribbon = ttk.Notebook(content, height=88, style="Mac.TNotebook")
        ribbon.pack(fill="x", padx=10)
        home = ttk.Frame(ribbon, padding=8); restore = ttk.Frame(ribbon, padding=8); export = ttk.Frame(ribbon, padding=8)
        ribbon.add(home, text="Главная"); ribbon.add(restore, text="Восстановление"); ribbon.add(export, text="Сохранение фильма")
        ribbon.bind("<<NotebookTabChanged>>", lambda event: self._animate_tab_switch(event.widget))
        for text, command in [
            ("＋ Добавить видео", self._choose_input), ("♫ Добавить музыку", self._choose_music),
            ("▶ Открыть исходник", self._open_source), ("▣ История", self._show_history),
        ]:
            ttk.Button(home, text=text, command=command, style="MacPageGhost.TButton").pack(side="left", padx=4)
        ttk.Label(home, text="1. Добавьте видео  →  2. Выберите профиль  →  3. Сохраните фильм",
                  foreground="#555").pack(side="left", padx=20)
        profile = ttk.Combobox(restore, textvariable=self.profile_var, values=list(PROFILE_NAMES), state="readonly", width=44)
        profile.pack(side="left", padx=6, pady=12); profile.bind("<<ComboboxSelected>>", lambda _event: self._apply_selected_profile())
        for text, variable in [("Цвет", self.colorize_var), ("Лица", self.restore_faces_var), ("Кожа", self.restore_body_skin_var),
                               ("Одежда", self.restore_clothes_var), ("4K", self.upscale_4k_var)]:
            ttk.Checkbutton(restore, text=text, variable=variable, bootstyle="primary-round-toggle").pack(side="left", padx=8, pady=12)
        ttk.Button(export, text="Выбрать место…", command=self._choose_output, style="MacPageAccent.TButton").pack(side="left", padx=4)
        ttk.Label(export, text="Формат, разрешение, кадры/с, битрейт и звук настраиваются справа.", foreground="#555").pack(side="left", padx=18)

        workspace = ttk.Panedwindow(content, orient="horizontal")
        workspace.pack(fill="both", expand=True, padx=10, pady=8)
        media = ttk.LabelFrame(workspace, text="Файлы проекта", padding=8, width=230)
        center = ttk.Frame(workspace)
        settings = ttk.LabelFrame(workspace, text="Параметры", padding=6, width=390)
        workspace.add(media, weight=1); workspace.add(center, weight=4); workspace.add(settings, weight=2)

        ttk.Button(media, text="＋ Добавить видео", command=self._choose_input, style="MacPanelAccent.TButton").pack(fill="x", pady=3)
        ttk.Button(media, text="♫ Добавить музыку", command=self._choose_music, style="MacPanelGhost.TButton").pack(fill="x", pady=3)
        self.media_thumb_canvas = tk.Canvas(media, height=88, background="#151518", highlightthickness=1,
                                            highlightbackground="#303034")
        self.media_thumb_canvas.pack(fill="x", pady=(8, 4))
        self.media_thumb_canvas.create_text(100, 59, text="Миниатюра видео", fill="#a7a7ad",
                                            font=("Segoe UI", 10), tags="media_thumb_text")
        self.media_thumb_canvas.bind("<Configure>", self._resize_media_thumbnail)
        self.media_list = tk.Listbox(media, height=8, borderwidth=0, highlightthickness=1,
                                     highlightbackground="#d5dfec", background="#f8fafc",
                                     foreground=palette["text"], selectbackground=palette["blue"],
                                     selectforeground="white", activestyle="none")
        self.media_list.pack(fill="both", expand=True, pady=8)
        ttk.Label(media, text="Файлы остаются на компьютере", foreground="#666", wraplength=190).pack(fill="x")

        preview = ttk.LabelFrame(center, text="Предпросмотр", padding=8)
        preview.pack(fill="both", expand=True)
        self.preview_canvas = tk.Canvas(preview, background="#151518", highlightthickness=1,
                                        highlightbackground="#303034", height=300)
        self.preview_canvas.pack(fill="both", expand=True)
        self.preview_canvas.create_text(400, 190, text="Добавьте видео\nдля предпросмотра", fill="#d7dce2",
                                        font=("Segoe UI", 18), justify="center", tags="preview_text")
        self.preview_canvas.bind("<Configure>", self._resize_preview)
        controls = ttk.Frame(preview); controls.pack(fill="x", pady=(7, 0))
        ttk.Button(controls, text="▶ Открыть в проигрывателе", command=self._open_source,
                   style="MacPanelAccent.TButton").pack(side="left")
        ttk.Label(controls, text="00:00:00 / исходная длительность", foreground="#555").pack(side="right")
        timeline = ttk.LabelFrame(center, text="Шкала фильма", padding=7)
        timeline.pack(fill="x", pady=(8, 0))
        self.timeline_canvas = tk.Canvas(timeline, height=72, background="#f4f7fb", highlightthickness=1, highlightbackground="#c8d4e4")
        self.timeline_canvas.pack(fill="x")
        self.timeline_canvas.create_text(12, 17, anchor="w", text="Видео", fill="#777")
        self.timeline_canvas.create_rectangle(70, 4, 520, 32, fill="#4d93dd", outline="#2466aa", width=2, tags="video_clip")
        self.timeline_canvas.create_text(82, 18, anchor="w", text="Фильм", fill="white", font=("Segoe UI", 9, "bold"), tags="video_title")
        self.timeline_canvas.create_text(12, 53, anchor="w", text="Звук", fill="#777")
        self.timeline_canvas.create_rectangle(70, 40, 520, 68, fill="#49b982", outline="#218455", width=2, tags="audio_clip")
        self.timeline_canvas.create_text(82, 54, anchor="w", text="Выпускная музыка", fill="white", font=("Segoe UI", 9, "bold"), tags="audio_title")

        side_tabs = ttk.Notebook(settings, style="Mac.TNotebook")
        side_tabs.pack(fill="both", expand=True)
        main_tab = ttk.Frame(side_tabs, padding=10); detail_tab = ttk.Frame(side_tabs, padding=10)
        speed_tab = ttk.Frame(side_tabs, padding=10); export_tab = ttk.Frame(side_tabs, padding=10)
        side_tabs.add(main_tab, text="Исправления"); side_tabs.add(detail_tab, text="Точность")
        side_tabs.add(speed_tab, text="Ускорение"); side_tabs.add(export_tab, text="Экспорт")
        side_tabs.bind("<<NotebookTabChanged>>", lambda event: self._animate_tab_switch(event.widget))
        self._build_main_tab(main_tab); self._build_detail_tab(detail_tab); self._build_speed_tab(speed_tab); self._build_export_tab(export_tab)

        progress = ttk.LabelFrame(content, text="Ход работы", padding=7)
        progress.pack(fill="x", padx=10, pady=(0, 6))
        top = ttk.Frame(progress)
        top.pack(fill="x")
        ttk.Label(top, textvariable=self.stage_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Label(top, textvariable=self.percent_var, font=("Segoe UI", 11, "bold")).pack(side="right")
        ttk.Progressbar(progress, variable=self.progress_var, maximum=100, bootstyle="primary-striped").pack(fill="x", pady=5)
        clocks = ttk.Frame(progress)
        clocks.pack(fill="x")
        ttk.Label(clocks, textvariable=self.eta_var, foreground="#1558a6").pack(side="left")
        ttk.Label(clocks, textvariable=self.elapsed_var).pack(side="left", padx=24)
        ttk.Label(clocks, textvariable=self.status_var, foreground="#555").pack(side="left")

        buttons = ttk.Frame(content, padding=(10, 0, 10, 10))
        buttons.pack(fill="x")
        self.start_button = ttk.Button(buttons, text="✓ Сохранить фильм", command=self._start, style="MacSuccess.TButton")
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(buttons, text="Остановить", command=self._stop, state="disabled", style="MacPageGhost.TButton")
        self.stop_button.pack(side="left", padx=8)
        ttk.Button(buttons, text="Открыть папку результата", command=self._open_output_folder).pack(side="right")
        credits = ttk.Frame(content, padding=(14, 0, 14, 10))
        credits.pack(fill="x")
        ttk.Label(credits, text="Разработчик: Тяпочкин Максим Юрьевич", foreground="#6e6e73").pack(side="left")
        telegram = ttk.Label(credits, text="@TM_BIM", foreground="#007aff", cursor="hand2")
        telegram.pack(side="left", padx=16)
        telegram.bind("<Button-1>", lambda _event: webbrowser.open("https://t.me/TM_BIM"))
        email = ttk.Label(credits, text="GooNNzzz@ya.ru", foreground="#007aff", cursor="hand2")
        email.pack(side="left")
        email.bind("<Button-1>", lambda _event: webbrowser.open("mailto:GooNNzzz@ya.ru"))
        self._refresh_project_view()

    def _update_scroll_region(self) -> None:
        self.update_idletasks()
        bounds = self.shell_canvas.bbox("all")
        if bounds:
            self.shell_canvas.configure(scrollregion=bounds)
        if not self._scrollbar_update_pending:
            self._scrollbar_update_pending = True
            self.after_idle(self._toggle_scrollbars)

    def _center_preview_text(self, event: tk.Event) -> None:
        self.preview_canvas.coords("preview_text", event.width / 2, event.height / 2)

    def _resize_preview(self, event: tk.Event) -> None:
        self._center_preview_text(event)
        self._redraw_preview_images()

    def _resize_media_thumbnail(self, event: tk.Event) -> None:
        self.media_thumb_canvas.coords("media_thumb_text", event.width / 2, event.height / 2)
        self._redraw_preview_images()

    def _redraw_preview_images(self) -> None:
        source = self.preview_source_image
        if source is None:
            return
        preview_width = max(40, self.preview_canvas.winfo_width() - 16)
        preview_height = max(40, self.preview_canvas.winfo_height() - 16)
        preview_image = ImageOps.contain(source, (preview_width, preview_height), Image.Resampling.LANCZOS)
        self._preview_photo = ImageTk.PhotoImage(preview_image, master=self)
        self.preview_canvas.delete("preview_photo")
        self.preview_canvas.create_image(self.preview_canvas.winfo_width() / 2, self.preview_canvas.winfo_height() / 2,
                                         image=self._preview_photo, tags="preview_photo")
        self.preview_canvas.tag_lower("preview_photo")
        self.preview_canvas.itemconfigure("preview_text", state="hidden")

        media_width = max(40, self.media_thumb_canvas.winfo_width() - 10)
        media_height = max(40, self.media_thumb_canvas.winfo_height() - 10)
        media_image = ImageOps.contain(source, (media_width, media_height), Image.Resampling.LANCZOS)
        self._media_photo = ImageTk.PhotoImage(media_image, master=self)
        self.media_thumb_canvas.delete("media_photo")
        self.media_thumb_canvas.create_image(self.media_thumb_canvas.winfo_width() / 2,
                                             self.media_thumb_canvas.winfo_height() / 2,
                                             image=self._media_photo, tags="media_photo")
        self.media_thumb_canvas.itemconfigure("media_thumb_text", state="hidden")

    def _load_video_thumbnail(self, path: Path) -> None:
        self._preview_generation += 1
        generation = self._preview_generation
        self.preview_canvas.itemconfigure("preview_text", state="normal", text=f"{path.name}\n\nЗагружаю кадр…")
        self.media_thumb_canvas.itemconfigure("media_thumb_text", state="normal", text="Загружаю кадр…")

        def worker() -> None:
            ffmpeg = discover_runtime(self.runtime).ffmpeg
            if not ffmpeg:
                return
            command = [
                str(ffmpeg), "-v", "error", "-ss", "2", "-i", str(path), "-frames:v", "1",
                "-vf", "scale=960:-2:force_original_aspect_ratio=decrease", "-f", "image2pipe",
                "-vcodec", "png", "pipe:1",
            ]
            try:
                completed = subprocess.run(command, capture_output=True, shell=False, timeout=30,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
                image = Image.open(io.BytesIO(completed.stdout)).convert("RGB")
                image.load()
            except (OSError, subprocess.SubprocessError, ValueError):
                return

            self._preview_queue.put((generation, image))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_preview_queue(self) -> None:
        try:
            while True:
                generation, image = self._preview_queue.get_nowait()
                if generation == self._preview_generation:
                    self.preview_source_image = image
                    self._redraw_preview_images()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._poll_preview_queue)

    def _toggle_scrollbars(self) -> None:
        self._scrollbar_update_pending = False
        x_first, x_last = self.shell_canvas.xview()
        y_first, y_last = self.shell_canvas.yview()
        if x_first <= 0.001 and x_last >= 0.999:
            self.horizontal_scroll.grid_remove()
        else:
            self.horizontal_scroll.grid()
        if y_first <= 0.001 and y_last >= 0.999:
            self.vertical_scroll.grid_remove()
        else:
            self.vertical_scroll.grid()

    def _resize_scroll_content(self, event: tk.Event) -> None:
        requested = self.shell_canvas.nametowidget(self.shell_canvas.itemcget(self.content_window, "window")).winfo_reqwidth()
        self.shell_canvas.itemconfigure(self.content_window, width=max(event.width, requested))
        self._update_scroll_region()

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self.shell_canvas.winfo_exists():
            self.shell_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _on_shift_mousewheel(self, event: tk.Event) -> None:
        if self.shell_canvas.winfo_exists():
            self.shell_canvas.xview_scroll(-1 if event.delta > 0 else 1, "units")

    def _animate_tab_switch(self, notebook: ttk.Notebook) -> None:
        selected = notebook.select()
        if not selected:
            return
        child = self.nametowidget(selected)
        token = getattr(notebook, "_animation_token", 0) + 1
        notebook._animation_token = token
        style_name = "TabFade" + str(abs(hash(str(child)))) + ".TFrame"
        child.configure(style=style_name)
        if self.dark_mode_var.get():
            start, end = (42, 57, 76), (28, 28, 30)
        else:
            start, end = (232, 242, 255), (242, 242, 247)

        def frame(index: int) -> None:
            if not notebook.winfo_exists() or getattr(notebook, "_animation_token", 0) != token:
                return
            amount = index / 10
            color = "#" + "".join(f"{round(a + (b - a) * amount):02x}" for a, b in zip(start, end))
            ttk.Style().configure(style_name, background=color)
            if index < 10:
                notebook.after(18, lambda: frame(index + 1))

        frame(0)

    def _toggle_dark_mode(self) -> None:
        dark = self.dark_mode_var.get()
        self.runtime.dark_mode = dark
        style = ttk.Style()
        style.theme_use("darkly" if dark else "flatly")
        palette = ({
            "navy": "#242426", "blue": "#64a8ff", "blue_hover": "#8abdff",
            "green": "#30b56a", "green_hover": "#46c47d", "page": "#1c1c1e",
            "panel": "#2c2c2e", "text": "#f5f5f7", "muted": "#a1a1a6",
        } if dark else {
            "navy": "#f5f5f7", "blue": "#007aff", "blue_hover": "#0066d6",
            "green": "#30b56a", "green_hover": "#269759", "page": "#f2f2f7",
            "panel": "#ffffff", "text": "#1d1d1f", "muted": "#6e6e73",
        })
        self.colors = palette
        border = "#45454a" if dark else "#d8d8dc"
        tab_idle = "#323236" if dark else "#e8e8ed"
        tab_active = "#3a3a3f" if dark else "#eeeef2"
        style.configure("TFrame", background=palette["page"])
        style.configure("TLabel", background=palette["page"], foreground=palette["text"])
        style.configure("Header.TFrame", background=palette["navy"])
        style.configure("Header.TLabel", background=palette["navy"], foreground=palette["text"])
        style.configure("SubHeader.TLabel", background=palette["navy"], foreground=palette["muted"])
        style.configure("Panel.TFrame", background=palette["panel"])
        style.configure("Panel.TLabel", background=palette["panel"], foreground=palette["text"])
        style.configure("TLabelframe", background=palette["panel"], bordercolor=border)
        style.configure("TLabelframe.Label", background=palette["panel"], foreground=palette["text"])
        style.configure("Mac.TNotebook", background=palette["page"], borderwidth=0)
        style.configure("Mac.TNotebook.Tab", background=tab_idle, foreground=palette["muted"],
                        padding=(16, 8), font=("Segoe UI", 10, "bold"), borderwidth=0)
        style.map("Mac.TNotebook.Tab", background=[("selected", palette["panel"]), ("active", tab_active)],
                  foreground=[("selected", palette["blue"]), ("active", palette["text"])])
        style.configure("Horizontal.TProgressbar", background=palette["blue"], troughcolor=border, bordercolor=border)

        mode = "dark" if dark else "light"
        if mode not in self._styled_modes:
            self._button_style_prefix = "Dark" if dark else "Light"
            accent = (("#163a5f", "#1d4d7a", "#235d91", "#343438") if dark else
                      ("#e6f1ff", "#d4e8ff", "#c6e0ff", "#f0f0f3"))
            ghost = ((palette["navy"], "#343438", "#3f3f44", "#303034") if dark else
                     (palette["navy"], "#e5e5ea", "#d8d8dc", "#f0f0f3"))
            panel = ((palette["panel"], "#35465a", "#3b526d", "#343438") if dark else
                     (palette["panel"], "#edf5ff", "#dfedff", "#f0f0f3"))
            page_ghost = ((palette["page"], "#343438", "#3f3f44", "#303034") if dark else
                          (palette["page"], "#e5e5ea", "#d8d8dc", "#f0f0f3"))
            self._create_rounded_button_style(style, "MacHeaderAccent.TButton", accent, palette["blue"], palette["navy"])
            self._create_rounded_button_style(style, "MacHeaderGhost.TButton", ghost, palette["text"], palette["navy"])
            self._create_rounded_button_style(style, "MacPageAccent.TButton", accent, palette["blue"], palette["page"])
            self._create_rounded_button_style(style, "MacPageGhost.TButton", page_ghost, palette["text"], palette["page"])
            self._create_rounded_button_style(style, "MacPanelAccent.TButton", accent, palette["blue"], palette["panel"])
            self._create_rounded_button_style(style, "MacPanelGhost.TButton", panel, palette["blue"], palette["panel"])
            self._create_rounded_button_style(
                style, "MacSuccess.TButton",
                (palette["green"], palette["green_hover"], "#1f7f4a", "#4a6655" if dark else "#b9dcc7"),
                "#ffffff", palette["page"],
            )
            self._styled_modes.add(mode)
        self.configure(background=palette["page"])
        self._recolor_legacy_widgets(dark)
        save_settings(self._collect_options(), self.runtime)

    def _recolor_legacy_widgets(self, dark: bool) -> None:
        light_to_dark = {
            "#f5f5f7": "#242426", "#f2f2f7": "#1c1c1e", "#ffffff": "#2c2c2e",
            "#f7f7fa": "#28282b", "#f8fafc": "#28282b", "#c7c7cc": "#111113",
        }
        mapping = light_to_dark if dark else {value: key for key, value in light_to_dark.items()}
        foregrounds = ({"#1d1d1f": "#f5f5f7", "#6e6e73": "#a1a1a6"} if dark else
                       {"#f5f5f7": "#1d1d1f", "#a1a1a6": "#6e6e73"})

        def visit(widget: tk.Widget) -> None:
            if isinstance(widget, (tk.Frame, tk.Label, tk.Canvas, tk.Listbox, tk.Text)):
                try:
                    background = str(widget.cget("background")).lower()
                    if background in mapping:
                        widget.configure(background=mapping[background])
                except tk.TclError:
                    pass
                try:
                    foreground = str(widget.cget("foreground")).lower()
                    if foreground in foregrounds:
                        widget.configure(foreground=foregrounds[foreground])
                except tk.TclError:
                    pass
            for child in widget.winfo_children():
                visit(child)

        visit(self)
        self.shell_canvas.configure(background=self.colors["page"])
        self.preview_canvas.configure(background="#111114")
        self.media_thumb_canvas.configure(background="#111114")
        self.timeline_canvas.configure(background=self.colors["panel"])
        self.media_list.configure(background=self.colors["panel"], foreground=self.colors["text"],
                                  selectbackground=self.colors["blue"])

    def _build_main_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure((0, 1), weight=1)
        ttk.Label(parent, text="Профиль обработки").grid(row=0, column=0, sticky="w")
        profile = ttk.Combobox(parent, textvariable=self.profile_var, values=list(PROFILE_NAMES), state="readonly", width=45)
        profile.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 12))
        profile.bind("<<ComboboxSelected>>", lambda _event: self._apply_selected_profile())
        checks = [
            ("colorize", "Добавить естественный цвет", "color"),
            ("restore_faces", "Восстановить лица", "faces"),
            ("protect_gaze", "Сохранить согласованное направление глаз", "gaze"),
            ("restore_body_skin", "Исправить кожу на всём теле", "skin"),
            ("restore_clothes", "Очистить ткань, рубашки и пиджаки", "clothes"),
            ("remove_noise", "Убрать плёночный шум", "noise"),
            ("remove_scratches", "Убрать царапины и точки", "scratches"),
            ("upscale_4k", "Увеличить до 4K", "4k"),
            ("correct_speed", "Сделать скорость движений естественной", "speed"),
            ("add_music", "Добавить выпускную музыку", "music"),
        ]
        for index, (variable, title, help_key) in enumerate(checks):
            widget = ttk.Checkbutton(parent, text=title, variable=getattr(self, f"{variable}_var"), bootstyle="primary-round-toggle")
            widget.grid(row=2 + index // 2, column=index % 2, sticky="w", padx=(0, 20), pady=5)
            ToolTip(widget, HELP[help_key])
        row = 8
        ttk.Label(parent, text="Своя музыкальная дорожка (необязательно)").grid(row=row, column=0, sticky="w", pady=(14, 3))
        music_frame = ttk.Frame(parent)
        music_frame.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        music_frame.columnconfigure(0, weight=1)
        ttk.Entry(music_frame, textvariable=self.music_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(music_frame, text="Выбрать…", command=self._choose_music).grid(row=0, column=1, padx=(8, 0))

    def _build_detail_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)
        ttk.Label(parent, text="Формат сжатия готового видео").grid(row=0, column=0, sticky="w", padx=(0, 18), pady=8)
        codec = ttk.Combobox(parent, textvariable=self.codec_var, values=list(CODEC_NAMES), state="readonly", width=38)
        codec.grid(row=0, column=1, sticky="w", pady=8)
        ToolTip(codec, "H.264 лучше подходит для старых телевизоров. H.265 экономит место, но требует более нового проигрывателя.")
        controls = [
            ("Точность сохранения лица", self.fidelity_var, 0.75, 1.0, 0.01, "fidelity"),
            ("Сила очистки шума", self.denoise_var, 0.0, 0.4, 0.01, "noise"),
            ("Качество готового файла", self.quality_var, 14, 26, 1, "quality"),
            ("Кадров в пакете цветизации", self.batch_var, 1, 24, 1, "batch"),
            ("Лиц в пакете нейросети", self.face_batch_var, 1, 8, 1, "batch"),
            ("Поиск лиц каждые N кадров", self.detect_var, 1, 6, 1, "faces"),
            ("Восстановление каждые N кадров", self.restore_interval_var, 1, 5, 1, "faces"),
        ]
        for row, (title, variable, low, high, step, help_key) in enumerate(controls, start=1):
            label = ttk.Label(parent, text=title)
            label.grid(row=row, column=0, sticky="w", padx=(0, 18), pady=8)
            spin = ttk.Spinbox(parent, textvariable=variable, from_=low, to=high, increment=step, width=12)
            spin.grid(row=row, column=1, sticky="w", pady=8)
            ToolTip(label, HELP[help_key])
            ToolTip(spin, HELP[help_key])
        keep = ttk.Checkbutton(parent, text="Не удалять промежуточные файлы", variable=self.keep_intermediate_var,
                               bootstyle="warning-round-toggle")
        keep.grid(row=len(controls) + 1, column=0, columnspan=2, sticky="w", pady=(18, 4))
        ToolTip(keep, "Полезно для проверки, но один фильм может занять десятки гигабайт.")
        ttk.Label(parent, text="Совет: для утверждённого варианта оставьте точность лица 0,90 — так нейросеть\n"
                               "дорисует повреждённую сторону, но не изменит направление глаз.",
                  foreground="#555").grid(row=len(controls) + 2, column=0, columnspan=2, sticky="w", pady=10)

    def _build_speed_tab(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="Совместная работа устройств", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        for variable, title, help_key in [
            (self.use_gpu_var, "Видеокарта — нейросети и восстановление", "gpu"),
            (self.use_cpu_var, "Центральный процессор — чтение и подготовка кадров", "cpu"),
            (self.use_nvenc_var, "NVENC — быстрое сохранение готового видео", "nvenc"),
        ]:
            widget = ttk.Checkbutton(parent, text=title, variable=variable, bootstyle="success-round-toggle")
            widget.pack(anchor="w", pady=7)
            ToolTip(widget, HELP[help_key])
        ttk.Separator(parent).pack(fill="x", pady=16)
        ttk.Label(parent, text="Для максимальной скорости включите все три пункта.\n"
                               "Видеокарта считает нейросеть, процессор заранее готовит кадры,\n"
                               "а NVENC одновременно кодирует результат.", foreground="#555").pack(anchor="w")
        ttk.Button(parent, text="Пути к FFmpeg и моделям…", command=self._runtime_settings).pack(anchor="w", pady=22)

    def _build_export_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure((0, 1), weight=1)
        video = ttk.LabelFrame(parent, text="Видео", padding=8, bootstyle="primary")
        sound = ttk.LabelFrame(parent, text="Звук и файл", padding=8, bootstyle="info")
        video.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        sound.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        video.columnconfigure(0, weight=1); sound.columnconfigure(0, weight=1)

        def combo(box: ttk.Frame, row: int, title: str, variable: tk.Variable, values: list | tuple) -> ttk.Combobox:
            ttk.Label(box, text=title).grid(row=row * 2, column=0, sticky="w", pady=(3, 1))
            widget = ttk.Combobox(box, textvariable=variable, values=values, state="readonly")
            widget.grid(row=row * 2 + 1, column=0, sticky="ew", pady=(0, 4))
            return widget

        codec = combo(video, 0, "Кодек", self.codec_var, list(CODEC_NAMES))
        combo(video, 1, "Размер кадра", self.resolution_var, list(RESOLUTION_NAMES))
        combo(video, 2, "Частота кадров", self.fps_var, list(FPS_NAMES))
        combo(video, 3, "Размер файла", self.rate_var, list(RATE_NAMES))
        combo(video, 4, "Скорость кодирования", self.encoder_preset_var, list(PRESET_NAMES))
        ttk.Label(video, text="Качество / битрейт").grid(row=10, column=0, sticky="w", pady=(4, 1))
        numbers = ttk.Frame(video); numbers.grid(row=11, column=0, sticky="ew")
        ttk.Spinbox(numbers, textvariable=self.quality_var, from_=14, to=30, increment=1, width=7).pack(side="left")
        ttk.Label(numbers, text="  или  ").pack(side="left")
        ttk.Spinbox(numbers, textvariable=self.bitrate_var, from_=1, to=200, increment=1, width=8).pack(side="left")
        ttk.Label(numbers, text=" Мбит/с").pack(side="left")

        container = combo(sound, 0, "Тип файла", self.container_var, list(CONTAINER_NAMES))
        combo(sound, 1, "Кодек звука", self.audio_codec_var, list(AUDIO_CODEC_NAMES))
        combo(sound, 2, "Битрейт звука", self.audio_bitrate_var, (128, 192, 256, 320, 512))
        combo(sound, 3, "Частота звука", self.audio_rate_var, (44100, 48000, 96000))
        ttk.Checkbutton(sound, text="Быстрый запуск в интернете", variable=self.faststart_var,
                        bootstyle="primary-round-toggle").grid(row=8, column=0, sticky="w", pady=(12, 5))
        ttk.Checkbutton(sound, text="Сохранить метаданные", variable=self.preserve_metadata_var,
                        bootstyle="primary-round-toggle").grid(row=9, column=0, sticky="w", pady=5)
        ttk.Label(parent, text="Подсказка: MP4 + H.264 + AAC — самый совместимый вариант.\n"
                               "MOV + ProRes подходит для монтажа, MKV + FFV1 — для архива.",
                  foreground="#596a7d").grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 4))
        ttk.Button(parent, text="Выбрать файл результата…", command=self._choose_output, bootstyle="success").grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        container.bind("<<ComboboxSelected>>", lambda _event: self._sync_output_extension())
        codec.bind("<<ComboboxSelected>>", lambda _event: self._match_container_to_codec())

    def _collect_options(self) -> ProcessingOptions:
        return ProcessingOptions(
            profile=PROFILE_NAMES[self.profile_var.get()],
            use_gpu=self.use_gpu_var.get(), use_cpu=self.use_cpu_var.get(), use_nvenc=self.use_nvenc_var.get(),
            colorize=self.colorize_var.get(), restore_faces=self.restore_faces_var.get(),
            face_fidelity=float(self.fidelity_var.get()), protect_gaze=self.protect_gaze_var.get(),
            restore_body_skin=self.restore_body_skin_var.get(), restore_clothes=self.restore_clothes_var.get(),
            remove_noise=self.remove_noise_var.get(), remove_scratches=self.remove_scratches_var.get(),
            upscale_4k=self.upscale_4k_var.get(), correct_speed=self.correct_speed_var.get(),
            add_music=self.add_music_var.get(), music_file=self.music_var.get().strip(),
            batch_size=int(self.batch_var.get()), face_batch=int(self.face_batch_var.get()),
            detect_interval=int(self.detect_var.get()), restore_interval=int(self.restore_interval_var.get()),
            denoise_strength=float(self.denoise_var.get()), codec=CODEC_NAMES[self.codec_var.get()],
            container=CONTAINER_NAMES[self.container_var.get()],
            resolution=RESOLUTION_NAMES[self.resolution_var.get()],
            output_fps=FPS_NAMES[self.fps_var.get()],
            rate_control=RATE_NAMES[self.rate_var.get()],
            video_bitrate_mbps=float(self.bitrate_var.get()),
            encoder_preset=PRESET_NAMES[self.encoder_preset_var.get()],
            audio_codec=AUDIO_CODEC_NAMES[self.audio_codec_var.get()],
            audio_bitrate_kbps=int(self.audio_bitrate_var.get()),
            audio_sample_rate=int(self.audio_rate_var.get()),
            faststart=self.faststart_var.get(), preserve_metadata=self.preserve_metadata_var.get(),
            quality=int(self.quality_var.get()),
            keep_intermediate=self.keep_intermediate_var.get(),
        )

    def _set_options(self, o: ProcessingOptions) -> None:
        for name in ("use_gpu", "use_cpu", "use_nvenc", "colorize", "restore_faces", "protect_gaze",
                     "restore_body_skin", "restore_clothes", "remove_noise", "remove_scratches", "upscale_4k",
                     "correct_speed", "add_music", "keep_intermediate"):
            getattr(self, f"{name}_var").set(getattr(o, name))
        self.fidelity_var.set(o.face_fidelity); self.batch_var.set(o.batch_size)
        self.face_batch_var.set(o.face_batch); self.detect_var.set(o.detect_interval)
        self.restore_interval_var.set(o.restore_interval); self.denoise_var.set(o.denoise_strength)
        self.quality_var.set(o.quality)
        self.codec_var.set(next((name for name, key in CODEC_NAMES.items() if key == o.codec), list(CODEC_NAMES)[0]))
        self.container_var.set(next((name for name, key in CONTAINER_NAMES.items() if key == o.container), list(CONTAINER_NAMES)[0]))
        self.resolution_var.set(next((name for name, key in RESOLUTION_NAMES.items() if key == o.resolution), list(RESOLUTION_NAMES)[0]))
        self.fps_var.set(next((name for name, key in FPS_NAMES.items() if key == o.output_fps), list(FPS_NAMES)[0]))
        self.rate_var.set(next((name for name, key in RATE_NAMES.items() if key == o.rate_control), list(RATE_NAMES)[0]))
        self.bitrate_var.set(o.video_bitrate_mbps)
        self.encoder_preset_var.set(next((name for name, key in PRESET_NAMES.items() if key == o.encoder_preset), list(PRESET_NAMES)[1]))
        self.audio_codec_var.set(next((name for name, key in AUDIO_CODEC_NAMES.items() if key == o.audio_codec), list(AUDIO_CODEC_NAMES)[0]))
        self.audio_bitrate_var.set(o.audio_bitrate_kbps); self.audio_rate_var.set(o.audio_sample_rate)
        self.faststart_var.set(o.faststart); self.preserve_metadata_var.set(o.preserve_metadata)

    def _apply_selected_profile(self) -> None:
        self._set_options(apply_profile(self._collect_options(), PROFILE_NAMES[self.profile_var.get()]))

    def _choose_input(self) -> None:
        path = filedialog.askopenfilename(title="Выберите видео", initialdir=self.runtime.last_input_dir or None,
                                          filetypes=[("Видео", "*.mp4 *.mov *.avi *.mkv *.m4v"), ("Все файлы", "*.*")])
        if path:
            self.input_var.set(path)
            self.preview_source_image = None
            self.preview_canvas.delete("preview_photo")
            self.media_thumb_canvas.delete("media_photo")
            self.preview_canvas.itemconfigure("preview_text", state="normal")
            self.media_thumb_canvas.itemconfigure("media_thumb_text", state="normal")
            self.runtime.last_input_dir = str(Path(path).parent)
            if not self.output_var.get():
                extension = "." + CONTAINER_NAMES[self.container_var.get()]
                default_output_dir = self._default_output_dir()
                self.output_var.set(str((default_output_dir / (Path(path).stem + "_восстановлено_4K" + extension)).resolve()))
            self._refresh_project_view()
            self._load_video_thumbnail(Path(path))

    def _choose_output(self) -> None:
        container = CONTAINER_NAMES[self.container_var.get()]
        filters = {"mp4": [("Видео MP4", "*.mp4")], "mkv": [("Видео MKV", "*.mkv")], "mov": [("Видео MOV", "*.mov")]}[container]
        path = filedialog.asksaveasfilename(title="Куда сохранить", defaultextension="." + container,
                                            initialdir=self._default_output_dir(),
                                            filetypes=filters + [("Все файлы", "*.*")])
        if path:
            self.output_var.set(path); self.runtime.last_output_dir = str(Path(path).parent)

    def _choose_music(self) -> None:
        path = filedialog.askopenfilename(title="Выберите музыку",
                                          filetypes=[("Аудио", "*.wav *.mp3 *.m4a *.flac *.aac"), ("Все файлы", "*.*")])
        if path:
            self.music_var.set(path)
            self._refresh_project_view()

    def _match_container_to_codec(self) -> None:
        codec = CODEC_NAMES[self.codec_var.get()]
        target = "mov" if codec == "prores" else "mkv" if codec == "ffv1" else None
        if target:
            self.container_var.set(next(name for name, key in CONTAINER_NAMES.items() if key == target))
        self._sync_output_extension()

    def _sync_output_extension(self) -> None:
        current = self.output_var.get().strip()
        if current:
            self.output_var.set(str(Path(current).with_suffix("." + CONTAINER_NAMES[self.container_var.get()])))

    def _refresh_project_view(self) -> None:
        self.media_list.delete(0, "end")
        video = Path(self.input_var.get()) if self.input_var.get() else None
        music = Path(self.music_var.get()) if self.music_var.get() else None
        if video:
            self.media_list.insert("end", "🎞  " + video.name)
            self.preview_canvas.itemconfigure("preview_text", text=f"{video.name}\n\nНажмите «Открыть в проигрывателе»")
            self.timeline_canvas.itemconfigure("video_title", text=video.name)
        else:
            self.media_list.insert("end", "Видео ещё не добавлено")
        if music:
            self.media_list.insert("end", "♫  " + music.name)
            self.timeline_canvas.itemconfigure("audio_title", text=music.name)
        else:
            self.timeline_canvas.itemconfigure("audio_title", text="Автоматическая выпускная музыка")

    def _open_source(self) -> None:
        path = Path(self.input_var.get()) if self.input_var.get() else None
        if path and path.is_file():
            os.startfile(str(path))
        else:
            messagebox.showinfo("Видео не выбрано", "Сначала добавьте исходное видео.")

    def _start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        input_file, output_file = Path(self.input_var.get().strip()), Path(self.output_var.get().strip())
        if not str(input_file) or not input_file.is_file():
            messagebox.showerror("Не выбран файл", "Выберите существующее исходное видео.")
            return
        if not str(output_file):
            messagebox.showerror("Не выбран файл", "Укажите, куда сохранить результат.")
            return
        output_file.parent.mkdir(parents=True, exist_ok=True)
        options = self._collect_options()
        save_settings(options, self.runtime)
        paths = discover_runtime(self.runtime)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.current_work_dir = APP_DIR / "jobs" / stamp
        builder = PipelineBuilder(paths, options, input_file, output_file, self.current_work_dir)
        errors = builder.validate()
        if errors:
            messagebox.showerror("Не хватает компонентов", "\n\n".join(errors) + "\n\nНажмите «Проверить систему».")
            return
        self.current_run_id = self.history.start(str(input_file), str(output_file), options.profile, options.to_dict())
        self.started_monotonic = time.monotonic()
        self.start_button.configure(state="disabled"); self.stop_button.configure(state="normal")
        self.status_var.set("Подготовка…"); self.stage_var.set("Проверяю видео и составляю план")
        self.progress_var.set(0); self.percent_var.set("0,0 %")

        def prepare_and_run() -> None:
            try:
                assert paths.ffprobe
                info = probe_video(input_file, paths.ffprobe)
                stages = builder.build(info)
                self.runner = PipelineRunner(stages, self._post_event)
                self.runner.run()
            except Exception as error:
                self._post_event({"type": "failed", "error": str(error), "elapsed": time.monotonic() - self.started_monotonic, "log": ""})

        self.worker = threading.Thread(target=prepare_and_run, daemon=True)
        self.worker.start(); self._tick_timer()

    def _post_event(self, event: dict[str, object]) -> None:
        self.after(0, lambda: self._handle_event(event))

    def _handle_event(self, event: dict[str, object]) -> None:
        kind = event.get("type")
        if kind == "stage":
            self.stage_var.set(f"Этап {int(event['index']) + 1} из {event['count']}: {event['name']}")
            self.status_var.set("Выполняется")
        elif kind == "progress":
            percent = float(event.get("fraction", 0)) * 100
            self.progress_var.set(percent); self.percent_var.set(f"{percent:.1f} %".replace(".", ","))
            self.eta_var.set("Осталось: " + format_seconds(float(event.get("eta", 0))))
        elif kind in ("finished", "failed", "cancelled"):
            status = {"finished": "Завершено", "failed": "Ошибка", "cancelled": "Остановлено"}[str(kind)]
            error = str(event.get("error", "")); elapsed = float(event.get("elapsed", 0))
            log = str(event.get("log", ""))
            if self.current_run_id:
                self.history.finish(self.current_run_id, status, elapsed, error, log)
            self.start_button.configure(state="normal"); self.stop_button.configure(state="disabled")
            self.status_var.set(status); self.stage_var.set("Обработка завершена" if kind == "finished" else error)
            if kind == "finished":
                self.progress_var.set(100); self.percent_var.set("100,0 %"); self.eta_var.set("Осталось: 00:00:00")
                messagebox.showinfo("Готово", f"Видео сохранено:\n{self.output_var.get()}")
                if self.current_work_dir and not self.keep_intermediate_var.get():
                    shutil.rmtree(self.current_work_dir, ignore_errors=True)
            elif kind == "failed":
                messagebox.showerror("Обработка остановлена из-за ошибки", error)
            self.runner = None

    def _tick_timer(self) -> None:
        if self.worker and self.worker.is_alive():
            self.elapsed_var.set("Прошло: " + format_seconds(time.monotonic() - self.started_monotonic))
            self.after(1000, self._tick_timer)

    def _stop(self) -> None:
        if self.runner and messagebox.askyesno("Остановить?", "Остановить текущую обработку? Уже готовые промежуточные файлы останутся в истории."):
            self.runner.stop(); self.status_var.set("Останавливаю…")

    def _show_diagnostics(self) -> None:
        rows = diagnostics(discover_runtime(self.runtime))
        message = "\n".join(f"{'✓' if ok else '✗'} {name}: {path}" for name, ok, path in rows)
        messagebox.showinfo("Проверка системы", message)

    def _dialog_body(self, window: tk.Toplevel, title: str, subtitle: str, geometry: str) -> ttk.Frame:
        window.title(f"{title} — AI преобразователь")
        window.geometry(geometry)
        window.configure(background=self.colors["page"])
        window.transient(self)
        header = tk.Frame(window, background=self.colors["navy"], height=62)
        header.pack(fill="x")
        header.pack_propagate(False)
        traffic = tk.Canvas(header, width=72, height=28, background=self.colors["navy"], highlightthickness=0)
        traffic.pack(side="left", padx=(15, 7), pady=17)
        for x, color in ((11, "#ff5f57"), (34, "#febc2e"), (57, "#28c840")):
            traffic.create_oval(x - 7, 7, x + 7, 21, fill=color, outline="")
        text = tk.Frame(header, background=self.colors["navy"])
        text.pack(side="left", fill="y", pady=9)
        tk.Label(text, text=title, background=self.colors["navy"], foreground=self.colors["text"],
                 font=("Segoe UI", 13, "bold")).pack(anchor="w")
        tk.Label(text, text=subtitle, background=self.colors["navy"], foreground=self.colors["muted"],
                 font=("Segoe UI", 9)).pack(anchor="w")
        shadow = tk.Frame(window, background="#111113" if self.dark_mode_var.get() else "#c7c7cc")
        shadow.pack(fill="both", expand=True, padx=14, pady=(10, 14))
        body = ttk.Frame(shadow, padding=14, style="Panel.TFrame")
        body.pack(fill="both", expand=True, padx=(0, 6), pady=(0, 6))
        return body

    def _show_about(self) -> None:
        window = tk.Toplevel(self)
        frame = self._dialog_body(window, "О программе", "AI преобразователь", "600x440")
        window.resizable(False, False)
        ttk.Label(frame, text="AI преобразователь", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Локальное восстановление, улучшение и сохранение архивного видео",
                  foreground="#6e6e73", wraplength=450).pack(anchor="w", pady=(5, 22))
        ttk.Label(frame, text="Разработчик", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Тяпочкин Максим Юрьевич").pack(anchor="w", pady=(3, 15))
        links = ttk.Frame(frame)
        links.pack(fill="x")
        ttk.Button(links, text="Telegram: @TM_BIM", style="MacPanelAccent.TButton",
                   command=lambda: webbrowser.open("https://t.me/TM_BIM")).pack(side="left")
        ttk.Button(links, text="GooNNzzz@ya.ru", style="MacPanelGhost.TButton",
                   command=lambda: webbrowser.open("mailto:GooNNzzz@ya.ru")).pack(side="left", padx=8)
        ttk.Label(frame, text="© 2026 Тяпочкин Максим Юрьевич", foreground="#8e8e93").pack(anchor="w", pady=(24, 0))

    def _show_guide(self) -> None:
        existing = getattr(self, "guide_window", None)
        if existing and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return
        steps = [
            ("Добро пожаловать", "AI преобразователь восстанавливает старое видео прямо на вашем компьютере. Файлы не отправляются в интернет.\n\n"
             "Дальше простыми словами описана каждая кнопка. Переключайтесь кнопками «Назад» и «Далее»."),
            ("Верхняя панель", "«Проверить систему» — проверяет наличие FFmpeg, видеокарты, CUDA и нейросетевых моделей.\n"
             "«?» — снова открывает эту инструкцию.\n«О программе» — показывает автора, Telegram и почту.\n"
             "«История» — показывает все прошлые обработки, их настройки, время и ошибки."),
            ("Главная: файлы проекта", "«Добавить видео» — выбирает исходный фильм. Он появится слева и на синей дорожке.\n"
             "«Добавить музыку» — выбирает MP3, WAV, FLAC или другой звуковой файл.\n"
             "«Открыть исходник» и «Открыть в проигрывателе» — запускают выбранное видео в обычном проигрывателе Windows.\n"
             "«Выбрать» около музыкальной дорожки выполняет то же действие, что «Добавить музыку»."),
            ("Исправления изображения", "«Профиль обработки» сразу выставляет готовый набор: быстрый, сбалансированный или максимального качества.\n"
             "Переключатели включают цветизацию, лица, правильное направление глаз, кожу на всём теле, очистку одежды, удаление шума и царапин, 4K, естественную скорость и музыку.\n"
             "Синий переключатель означает, что функция включена."),
            ("Точность нейросетей", "«Точность сохранения лица» определяет, насколько бережно сохранять исходные черты.\n"
             "«Сила очистки шума» убирает зерно; слишком большое значение может замылить детали.\n"
             "«Качество готового файла» управляет сжатием: меньшее число даёт лучшее качество и больший файл.\n"
             "Пакеты кадров и лиц влияют на скорость и память видеокарты. Интервалы определяют, как часто искать и восстанавливать лица.\n"
             "«Не удалять промежуточные файлы» оставляет технические этапы для проверки."),
            ("Ускорение", "«Видеокарта» выполняет нейросети. «Центральный процессор» читает и подготавливает кадры. «NVENC» быстро сохраняет готовое видео.\n"
             "Для максимальной скорости оставьте включёнными все три пункта.\n"
             "«Пути к FFmpeg и моделям» открывает технические настройки. Кнопка «Сохранить и проверить» запоминает пути и сразу проверяет их."),
            ("Экспорт видео", "«Тип файла» выбирает MP4, MKV или MOV. «Кодек» выбирает H.264, H.265, ProRes или FFV1.\n"
             "«Размер кадра» задаёт исходное разрешение, HD, Full HD, 2K или 4K. «Частота кадров» задаёт плавность.\n"
             "«Размер файла» выбирает постоянное качество или заданный битрейт. «Скорость кодирования» меняет баланс скорости и точности.\n"
             "Поля качества и битрейта управляют размером файла. «Выбрать файл результата» указывает место сохранения."),
            ("Экспорт звука", "«Кодек звука»: AAC подходит почти везде, FLAC сохраняет звук без потерь, PCM удобен для монтажа.\n"
             "Битрейт влияет на качество и размер звука, частота 48 000 Гц подходит для видео.\n"
             "«Быстрый запуск в интернете» ускоряет начало просмотра MP4/MOV. «Сохранить метаданные» переносит служебные сведения исходника."),
            ("Запуск и таймер", "«Сохранить фильм» запускает обработку. Полоса внизу показывает этап и процент. Рядом постоянно видны прошедшее и оставшееся время.\n"
             "«Остановить» безопасно прерывает текущий запуск после подтверждения.\n"
             "«Открыть папку результата» показывает готовый файл в Проводнике."),
            ("История и помощь", "В окне «История» кнопка «Открыть готовый файл» запускает результат, «Открыть папку» показывает его в Проводнике, «Обновить» перечитывает список.\n\n"
             "Наведите мышь на сложный параметр — появится короткая подсказка. Если инструкция больше не нужна при старте, включите «Больше не показывать». Кнопка «?» всё равно останется доступной."),
        ]
        window = tk.Toplevel(self)
        self.guide_window = window
        window.title("Как пользоваться — AI преобразователь")
        window.geometry("740x560")
        window.minsize(700, 520)
        window.transient(self)
        window.grab_set()
        window.configure(background=self.colors["page"])
        try:
            window.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        step_index = tk.IntVar(value=0)
        self.guide_step_index = step_index
        dont_show = tk.BooleanVar(value=not self.runtime.show_startup_guide)

        shadow = tk.Frame(window, background="#111113" if self.dark_mode_var.get() else "#c7c7cc")
        shadow.pack(fill="both", expand=True, padx=16, pady=16)
        card = ttk.Frame(shadow, padding=28, style="Panel.TFrame")
        card.pack(fill="both", expand=True, padx=(0, 7), pady=(0, 7))
        badge = tk.Canvas(card, width=64, height=64, background=self.colors["panel"], highlightthickness=0)
        badge.pack(anchor="w")
        badge.create_oval(2, 2, 62, 62, fill="#163a5f" if self.dark_mode_var.get() else "#e6f1ff", outline="")
        badge_text = badge.create_text(32, 32, text="1", fill=self.colors["blue"], font=("Segoe UI", 19, "bold"))
        title_var = tk.StringVar()
        content_area = ttk.Frame(card, height=260, style="Panel.TFrame")
        content_area.pack(fill="x", pady=(16, 0))
        content_area.pack_propagate(False)
        title_label = ttk.Label(content_area, textvariable=title_var, font=("Segoe UI", 20, "bold"), style="Panel.TLabel")
        title_label.pack(anchor="w", pady=(0, 8))
        body_text = tk.Text(content_area, height=9, wrap="word", relief="flat", borderwidth=0,
                            background=self.colors["panel"], foreground=self.colors["text"], font=("Segoe UI", 10),
                            spacing1=1, spacing3=4, cursor="arrow", highlightthickness=0)
        body_text.pack(fill="both", expand=True)
        body_text.configure(state="disabled")
        steps_row = ttk.Frame(card, style="Panel.TFrame")
        steps_row.pack(fill="x", pady=(12, 4))
        ttk.Label(steps_row, text="Перейти к шагу:", foreground="#6e6e73", style="Panel.TLabel").pack(side="left")
        dots = tk.Canvas(steps_row, width=330, height=30, background=self.colors["panel"], highlightthickness=0,
                         cursor="hand2")
        self.guide_dots = dots
        dots.pack(side="left", padx=10)
        for item in range(len(steps)):
            x = 15 + item * 31
            dots.create_oval(x - 8, 7, x + 8, 23, fill=self.colors["panel"], outline=self.colors["muted"], width=2,
                             tags=(f"dot_{item}", f"click_{item}", "guide_dot"))
            dots.create_text(x, 15, text=str(item + 1), fill=self.colors["muted"], font=("Segoe UI", 8, "bold"),
                             tags=(f"number_{item}", f"click_{item}", "guide_dot"))
            dots.tag_bind(f"click_{item}", "<Button-1>", lambda _event, target=item: animate_to(target))
        footer = ttk.Frame(card, style="Panel.TFrame")
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        ttk.Checkbutton(footer, text="Больше не показывать при запуске", variable=dont_show,
                        bootstyle="primary-round-toggle").pack(side="left")
        navigation = ttk.Frame(footer, style="Panel.TFrame")
        navigation.pack(side="right")
        back = ttk.Button(navigation, text="← Назад", width=12, style="MacPanelGhost.TButton")
        self.guide_back = back
        back.pack(side="left", padx=(0, 10))
        forward = ttk.Button(navigation, text="Далее →", width=15, style="MacPanelAccent.TButton")
        self.guide_forward = forward
        forward.pack(side="left")

        def save_preference() -> None:
            self.runtime.show_startup_guide = not dont_show.get()
            save_settings(self._collect_options(), self.runtime)

        def close() -> None:
            save_preference()
            window.grab_release()
            window.destroy()
            self.guide_window = None

        def render() -> None:
            index = step_index.get()
            title_var.set(steps[index][0])
            body_text.configure(state="normal")
            body_text.delete("1.0", "end")
            body_text.insert("1.0", steps[index][1])
            body_text.configure(state="disabled")
            badge.itemconfigure(badge_text, text=str(index + 1))
            for item in range(len(steps)):
                selected = item == index
                dots.itemconfigure(f"dot_{item}", fill=self.colors["blue"] if selected else self.colors["panel"],
                                   outline=self.colors["blue"] if selected else self.colors["muted"])
                dots.itemconfigure(f"number_{item}", fill="#ffffff" if selected else self.colors["muted"])
            back.configure(state="normal" if index else "disabled")
            forward.configure(text="Начать работу" if index == len(steps) - 1 else "Далее →", state="normal")

        animation_running = {"value": False}

        def blend(start: tuple[int, int, int], end: tuple[int, int, int], amount: float) -> str:
            values = [round(a + (b - a) * amount) for a, b in zip(start, end)]
            return "#" + "".join(f"{value:02x}" for value in values)

        def animate_to(target: int) -> None:
            if animation_running["value"] or target == step_index.get():
                return
            animation_running["value"] = True
            back.configure(state="disabled")
            forward.configure(state="disabled")

            def frame(number: int) -> None:
                if not window.winfo_exists():
                    return
                base = (245, 245, 247) if self.dark_mode_var.get() else (29, 29, 31)
                faded = (44, 44, 46) if self.dark_mode_var.get() else (255, 255, 255)
                if number <= 6:
                    color = blend(base, faded, number / 6)
                else:
                    if number == 7:
                        step_index.set(target)
                        render()
                    color = blend(faded, base, (number - 7) / 6)
                title_label.configure(foreground=color)
                body_text.configure(foreground=color)
                if number < 13:
                    window.after(18, lambda: frame(number + 1))
                else:
                    title_label.configure(foreground=self.colors["text"])
                    body_text.configure(foreground=self.colors["text"])
                    animation_running["value"] = False
                    render()

            frame(0)

        def previous() -> None:
            if step_index.get() > 0:
                animate_to(step_index.get() - 1)

        def next_step() -> None:
            if step_index.get() == len(steps) - 1:
                close()
            else:
                animate_to(step_index.get() + 1)

        back.configure(command=previous)
        forward.configure(command=next_step)
        window.protocol("WM_DELETE_WINDOW", close)
        render()
        window.update_idletasks()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - window.winfo_width()) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - window.winfo_height()) // 2)
        window.geometry(f"+{x}+{y}")
        for index in range(1, 11):
            window.after(index * 18, lambda value=index: window.winfo_exists() and window.attributes("-alpha", value / 10))

    def _runtime_settings(self) -> None:
        window = tk.Toplevel(self)
        frame = self._dialog_body(window, "Компоненты обработки", "FFmpeg, Python, CUDA и модели", "850x600")
        frame.columnconfigure(1, weight=1)
        labels = {
            "ffmpeg": "FFmpeg.exe", "ffprobe": "FFprobe.exe", "python": "Python.exe",
            "cuda_deps": "Папка модулей CUDA", "color_repo": "Папка цветизации",
            "color_model": "Модель цветизации", "codeformer_repo": "Папка CodeFormer",
            "codeformer_model": "Модель CodeFormer",
        }
        variables: dict[str, tk.StringVar] = {}
        for row, (key, title) in enumerate(labels.items()):
            variables[key] = tk.StringVar(value=getattr(self.runtime, key))
            ttk.Label(frame, text=title).grid(row=row, column=0, sticky="w", pady=7, padx=(0, 10))
            ttk.Entry(frame, textvariable=variables[key]).grid(row=row, column=1, sticky="ew", pady=7)
        ttk.Label(frame, text="Пустые поля заполняются автоматически. В офлайн-пакете пути уже настроены.",
                  foreground="#555").grid(row=len(labels), column=0, columnspan=2, sticky="w", pady=14)
        def save() -> None:
            for key, variable in variables.items(): setattr(self.runtime, key, variable.get().strip())
            save_settings(self._collect_options(), self.runtime); window.destroy(); self._show_diagnostics()
        ttk.Button(frame, text="Сохранить и проверить", command=save, style="MacPanelAccent.TButton").grid(
            row=len(labels) + 1, column=1, sticky="e", pady=(8, 0))

    def _show_history(self) -> None:
        window = tk.Toplevel(self)
        top = self._dialog_body(window, "История обработок", "Все запуски, параметры и полный журнал", "1180x720")
        columns = ("date", "input", "profile", "status", "duration")
        tree = ttk.Treeview(top, columns=columns, show="headings", height=13, bootstyle="primary")
        headings = {"date": "Дата", "input": "Исходный файл", "profile": "Профиль", "status": "Статус", "duration": "Время"}
        for column, title in headings.items(): tree.heading(column, text=title)
        tree.column("date", width=145); tree.column("input", width=430); tree.column("profile", width=110)
        tree.column("status", width=110); tree.column("duration", width=90)
        tree.pack(fill="x")
        details = tk.Text(top, height=16, wrap="word", state="disabled", relief="flat",
                          background="#f7f7fa", foreground="#1d1d1f", padx=12, pady=10,
                          highlightthickness=1, highlightbackground="#dedee3")
        details.pack(fill="both", expand=True, pady=10)
        rows = self.history.list()
        by_id = {str(row["id"]): row for row in rows}
        for row in rows:
            tree.insert("", "end", iid=str(row["id"]), values=(row["started_at"].replace("T", " "), row["input_file"],
                        row["profile"], row["status"], format_seconds(row["duration_seconds"] or 0)))
        def selected() -> dict | None:
            item = tree.selection(); return by_id.get(item[0]) if item else None
        def show_details(_event=None) -> None:
            row = selected()
            if not row: return
            try: parameters = json.dumps(json.loads(row["parameters"]), ensure_ascii=False, indent=2)
            except (ValueError, TypeError): parameters = row["parameters"]
            text = (f"Начало: {row['started_at']}\nКонец: {row['finished_at'] or '—'}\nСтатус: {row['status']}\n"
                    f"Исходник: {row['input_file']}\nРезультат: {row['output_file']}\nДлительность работы: "
                    f"{format_seconds(row['duration_seconds'] or 0)}\nОшибка: {row['error'] or 'нет'}\n\n"
                    f"Параметры:\n{parameters}\n\nПолный журнал:\n{row['log'] or 'журнал пуст'}")
            details.configure(state="normal"); details.delete("1.0", "end"); details.insert("1.0", text); details.configure(state="disabled")
        tree.bind("<<TreeviewSelect>>", show_details)
        buttons = ttk.Frame(top, style="Panel.TFrame"); buttons.pack(fill="x", pady=(4, 0))
        def open_target(folder: bool) -> None:
            row = selected()
            if not row: return
            target = Path(row["output_file"]); target = target.parent if folder else target
            if target.exists(): os.startfile(str(target))
            else: messagebox.showwarning("Файл не найден", str(target), parent=window)
        ttk.Button(buttons, text="Открыть готовый файл", command=lambda: open_target(False),
                   style="MacPanelAccent.TButton").pack(side="left")
        ttk.Button(buttons, text="Открыть папку", command=lambda: open_target(True),
                   style="MacPanelGhost.TButton").pack(side="left", padx=8)
        ttk.Button(buttons, text="Обновить", command=lambda: (window.destroy(), self._show_history()),
                   style="MacPanelGhost.TButton").pack(side="right")

    def _open_output_folder(self) -> None:
        output = Path(self.output_var.get()) if self.output_var.get() else None
        folder = output.parent if output else None
        if folder and folder.exists(): os.startfile(str(folder))
        else: messagebox.showinfo("Папка не выбрана", "Сначала укажите путь готового файла.")

    def _close(self) -> None:
        if self.runner and not messagebox.askyesno("Закрыть приложение?", "Обработка ещё идёт. Остановить её и закрыть приложение?"):
            return
        if self.runner: self.runner.stop()
        save_settings(self._collect_options(), self.runtime)
        self.destroy()


def run() -> None:
    VideoRestorerApp().mainloop()

