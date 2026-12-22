"""Окна: оверлей выделения, всплывающее окно результата, окно частых ошибок."""
import os
import re
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from capture import work_area_at

C = {
    "bg": "#1b1d23", "panel": "#252830", "sel": "#343a48",
    "fg": "#e6e6e6", "muted": "#8b90a0", "acc": "#7aa2f7",
    "err": "#f7768e", "ok": "#9ece6a", "warn": "#e0af68",
}
KEY_COLOR = "#ff00fe"  # "дырка" в оверлее — полностью прозрачна

FAMILY = "Segoe UI"
FS = 11


def font(delta=0, bold=False):
    return (FAMILY, FS + delta, "bold" if bold else "normal")


def apply_theme(root, cfg, scale):
    global FAMILY, FS
    FAMILY = cfg.get("font_family", FAMILY)
    FS = int(cfg.get("font_size", FS))
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure(".", background=C["bg"], foreground=C["fg"], fieldbackground=C["panel"],
                 bordercolor=C["panel"], lightcolor=C["panel"], darkcolor=C["panel"], font=font())
    st.configure("Treeview", background=C["bg"], fieldbackground=C["bg"], foreground=C["fg"],
                 rowheight=int(26 * scale), font=font())
    st.map("Treeview", background=[("selected", C["sel"])], foreground=[("selected", C["fg"])])
    st.configure("Treeview.Heading", background=C["panel"], foreground=C["acc"], relief="flat",
                 font=font(bold=True))
    st.map("Treeview.Heading", background=[("active", C["sel"])])
    st.configure("TNotebook", background=C["bg"], borderwidth=0)
    st.configure("TNotebook.Tab", background=C["panel"], foreground=C["muted"], padding=(14, 6))
    st.map("TNotebook.Tab", background=[("selected", C["sel"])], foreground=[("selected", C["fg"])])
    st.configure("TCombobox", fieldbackground=C["panel"], background=C["panel"],
                 foreground=C["fg"], arrowcolor=C["fg"])
    st.map("TCombobox", fieldbackground=[("readonly", C["panel"])],
           foreground=[("readonly", C["fg"])], selectbackground=[("readonly", C["panel"])])
    st.configure("Vertical.TScrollbar", background=C["panel"], troughcolor=C["bg"],
                 arrowcolor=C["muted"], bordercolor=C["bg"])
    root.option_add("*TCombobox*Listbox.background", C["panel"])
    root.option_add("*TCombobox*Listbox.foreground", C["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["sel"])


def flat_button(parent, text, cmd, fg=None):
    return tk.Button(parent, text=text, command=cmd, bg=C["panel"], fg=fg or C["fg"],
                     activebackground=C["sel"], activeforeground=C["fg"], relief="flat", bd=0,
                     padx=10, pady=4, cursor="hand2", font=font(-1), highlightthickness=0)


def _set_attr(win, name, value):
    try:
        win.attributes(name, value)
    except tk.TclError:
        pass


# ======================================================================== оверлей
class SelectionOverlay:
    """Затемняет все мониторы, выделенная область остаётся прозрачной."""

    def __init__(self, root):
        w = self.win = tk.Toplevel(root)
        w.withdraw()
        w.overrideredirect(True)
        w.configure(bg="black")
        _set_attr(w, "-topmost", True)
        _set_attr(w, "-alpha", 0.45)
        _set_attr(w, "-transparentcolor", KEY_COLOR)
        self.cv = tk.Canvas(w, bg="black", highlightthickness=0, bd=0, cursor="crosshair")
        self.cv.pack(fill="both", expand=True)
        self.rect = self.cv.create_rectangle(0, 0, 0, 0, fill=KEY_COLOR, outline=C["acc"], width=2)
        self.ox = self.oy = self.x0 = self.y0 = 0

    def show(self, vx, vy, vw, vh, x, y):
        self.ox, self.oy, self.x0, self.y0 = vx, vy, x, y
        self.win.geometry(f"{vw}x{vh}+{vx}+{vy}")
        self.cv.coords(self.rect, x - vx, y - vy, x - vx, y - vy)
        self.win.deiconify()
        self.win.lift()
        _set_attr(self.win, "-topmost", True)

    def update(self, x, y):
        self.cv.coords(self.rect, self.x0 - self.ox, self.y0 - self.oy, x - self.ox, y - self.oy)

    def hide(self):
        self.win.withdraw()


# ======================================================================== окно результата
def _blend(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def wrap_lines(text, f, width):
    """Сколько строк займёт text шрифтом f при переносе по словам в width px (как в Tk)."""
    width = max(20, width)
    total = 0
    for para in text.split("\n"):
        lines, cur = 1, 0
        for word in re.findall(r"\S+\s*", para):
            ww, wfull = f.measure(word.rstrip()), f.measure(word)
            if cur and cur + ww > width:
                lines, cur = lines + 1, 0
            if ww > width:  # слово длиннее строки — Tk рвёт его по буквам
                lines += ww // width
                cur = ww % width
            else:
                cur += wfull
        total += lines
    return total


class ResultPopup:
    """Боковая панель перевода (по умолчанию — справа сверху, тянется за полоску сверху).

    Видно перевод; оригинал и ошибки — ниже, прокруткой. Если всё короткое и
    помещается в минимальный размер — видно сразу всё.
    Закрывается кликом в любом месте вне окна или Esc.
    """
    PADX, PADY, GRIP, MARGIN = 14, 10, 9, 16

    def __init__(self, app, sel_rect):
        self.app = app
        self.sel_rect = sel_rect
        self.recorded = False
        self.result = None
        self.alive = True
        self.placed = False
        self._wheel_acc = 0
        self._drag = None
        s = app.scale
        self.padx, self.pady = round(self.PADX * s), round(self.PADY * s)
        self.sb_w = max(8, round(10 * s))           # зона захвата скроллбара
        self.sb_thin, self.sb_wide = max(3, round(4 * s)), max(4, round(6 * s))  # толщина ползунка
        self.sb_m = max(2, round(3 * s))
        self.sb_min = round(24 * s)                 # минимальная длина ползунка
        self._sb_drag = None
        self._sb_view = (0.0, 1.0)
        self.grip_h = max(6, round(self.GRIP * s))
        self.margin = round(self.MARGIN * s)
        self.W = int(app.cfg.get("popup_width", 440) * s)
        self.min_h = int(app.cfg.get("popup_min_height", 130) * s)
        self.f_tr = tkfont.Font(font=font(1))
        self.f_src = tkfont.Font(font=font(-2))
        self.f_dict = tkfont.Font(font=font(-2))
        self.f_gap = tkfont.Font(font=(FAMILY, max(4, FS - 6)))
        self.f_muted = tkfont.Font(font=font(0))

        w = self.win = tk.Toplevel(app.root)
        w.withdraw()
        w.overrideredirect(True)
        w.configure(bg=C["panel"])
        _set_attr(w, "-topmost", True)
        w.bind("<Escape>", lambda e: self.close())

        # полоска для перетаскивания
        self.grip = tk.Frame(w, bg=C["panel"], height=self.grip_h, cursor="fleur")
        self.grip.pack(fill="x", side="top")
        self.grip.pack_propagate(False)
        handle = tk.Frame(self.grip, bg=C["sel"], width=round(34 * s), height=max(2, round(2 * s)),
                          cursor="fleur")
        handle.place(relx=0.5, rely=0.5, anchor="center")
        for wid in (self.grip, handle):
            wid.bind("<ButtonPress-1>", self._drag_start)
            wid.bind("<B1-Motion>", self._drag_move)
            wid.bind("<ButtonRelease-1>", self._drag_end)

        self.text = tk.Text(w, wrap="word", bg=C["bg"], fg=C["fg"], relief="flat", bd=0,
                            padx=self.padx, pady=self.pady, font=font(1), width=1, height=1,
                            selectbackground=C["sel"], inactiveselectbackground=C["sel"],
                            highlightthickness=0, cursor="arrow")
        self.text.pack(fill="both", expand=True, padx=1, pady=(0, 1))
        self.text.configure(yscrollcommand=self._on_scroll)

        # тонкий белый скроллбар: тянуть ползунок, клик по дорожке = страница
        self.sb = tk.Canvas(w, width=self.sb_w, bg=C["bg"], highlightthickness=0, bd=0, cursor="arrow")
        self.sb.bind("<ButtonPress-1>", self._sb_press)
        self.sb.bind("<B1-Motion>", self._sb_motion)
        self.sb.bind("<ButtonRelease-1>", self._sb_release)
        self.sb.bind("<Enter>", lambda e: self._sb_draw(hover=True))
        self.sb.bind("<Leave>", lambda e: self._sb_draw(hover=self._sb_drag is not None))

        for wid in (w, self.text, self.sb):
            wid.bind("<MouseWheel>", self._on_wheel)

        dim = "#767b8b"
        t = self.text
        t.tag_configure("tr", font=font(1), foreground="#f2f3f5")
        t.tag_configure("top_muted", font=font(0), foreground=C["muted"])
        t.tag_configure("top_warn", font=font(0), foreground=C["warn"])
        t.tag_configure("gap", font=(FAMILY, max(4, FS - 6)))
        t.tag_configure("src", font=font(-2), foreground=dim)
        t.tag_configure("dict", font=font(-2), foreground=dim)
        t.tag_configure("errmark", foreground=_blend(C["err"], C["bg"], 0.25), underline=True)
        t.tag_configure("h", font=font(-2, True), foreground=C["muted"], spacing1=8, spacing3=2)
        t.tag_configure("wrong", font=font(-1, True), foreground=C["err"], overstrike=True)
        t.tag_configure("right", font=font(-1, True), foreground=C["ok"])
        t.tag_configure("expl", font=font(-1), foreground=C["fg"], lmargin1=16, lmargin2=16)
        t.tag_configure("orig", font=font(-2), foreground=C["muted"], lmargin1=16, lmargin2=16)
        t.tag_configure("muted", font=font(-2), foreground=C["muted"])
        t.tag_configure("ok", font=font(-2), foreground=C["ok"], spacing1=6)
        t.tag_configure("warn", font=font(-2), foreground=C["warn"], spacing1=4)
        t.tag_configure("push")  # отодвигает "хвост" ниже видимой области (создан последним = главный)

        self.show_loading()

    # ---------------------------------------------------------------- состояния
    def show_loading(self):
        self._begin()
        self.text.insert("end", "…", "top_muted")
        self._mark("b1")
        self._finish(top=("…", self.f_muted), src=None)

    def show_result(self, res):
        self.result = res
        t = self.text
        self._begin()
        warnings = list(res.warnings)

        # --- граница 1: перевод
        if res.translation:
            top, tag, f = res.translation, "tr", self.f_tr
        elif not res.source:
            top, tag, f = "Текст не найден", "top_muted", self.f_muted
        else:
            top = "⚠ " + (warnings.pop(0) if warnings else "Перевод не удался")
            tag, f = "top_warn", self.f_muted
        t.insert("end", top, tag)
        word_info = self._word_info(res)
        if word_info:
            t.insert("end", "\n", "gap")
            t.insert("end", word_info, "dict")
        self._mark("b1")

        # --- граница 2: оригинал
        if res.source:
            t.insert("end", "\n", "gap")
            start = t.index("end-1c")
            t.insert("end", res.source, "src")
            for m in res.mistakes:
                if m.offset is not None and m.offset >= 0 and m.length > 0:
                    t.tag_add("errmark", f"{start}+{m.offset}c", f"{start}+{m.offset + m.length}c")
            self._mark("b2")

            # --- хвост: ошибки
            if res.checked and res.mistakes:
                t.insert("end", f"Ошибки: {len(res.mistakes)}\n", "h")
                for i, m in enumerate(res.mistakes, 1):
                    t.insert("end", f"{i}. ", "muted")
                    t.insert("end", m.wrong or "?", "wrong")
                    t.insert("end", " → ", "muted")
                    t.insert("end", m.correct or "(перефразировать)", "right")
                    if m.alternatives:
                        t.insert("end", "  или: " + ", ".join(m.alternatives), "muted")
                    if m.category:
                        t.insert("end", f"  [{m.category}]", "muted")
                    t.insert("end", "\n")
                    if m.explanation:
                        t.insert("end", m.explanation + "\n", "expl")
                    if m.explanation_orig and m.explanation_orig != m.explanation:
                        t.insert("end", m.explanation_orig + "\n", "orig")
            elif res.checked:
                t.insert("end", "✓ Ошибок не найдено\n", "ok")
        for wtxt in warnings:
            t.insert("end", "⚠ " + wtxt + "\n", "warn")
        self._finish(top=(top, f), src=res.source or None, extra=word_info or None)

    @staticmethod
    def _word_info(res):
        """Две приглушённые строки под переводом одного слова: синонимы и значение."""
        lines = []
        if res.synonyms:
            lines.append("синонимы: " + " · ".join(res.synonyms))
        if res.meaning:
            lines.append("значение: " + res.meaning)
        return "\n".join(lines)

    def contains(self, x, y):
        w = self.win
        try:
            x0, y0 = w.winfo_rootx(), w.winfo_rooty()
            return x0 <= x < x0 + w.winfo_width() and y0 <= y < y0 + w.winfo_height()
        except tk.TclError:
            return False

    def close(self):
        if self.alive:
            self.alive = False
            self.win.destroy()

    # ---------------------------------------------------------------- перетаскивание
    def _drag_start(self, e):
        self._drag = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())

    def _drag_move(self, e):
        if self._drag:
            self.win.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _drag_end(self, e):
        if self._drag:
            self._drag = None
            x, y = self._clamp(self.win.winfo_x(), self.win.winfo_y(), self.W, self.win.winfo_height())
            self.win.geometry(f"+{x}+{y}")
            self.app.save_popup_pos(x, y)

    # ---------------------------------------------------------------- прокрутка
    def _on_wheel(self, e):
        self._wheel_acc += e.delta  # тачпад шлёт мелкие дельты — копим до "щелчка"
        steps = int(self._wheel_acc / 120)
        if steps:
            self._wheel_acc -= steps * 120
            self.text.yview_scroll(-steps, "units")
        return "break"

    def _on_scroll(self, first, last):
        first, last = float(first), float(last)
        self._sb_view = (first, last)
        if last - first >= 0.999:
            self.sb.place_forget()
            return
        h = self.win.winfo_height() - self.grip_h - 2 * self.sb_m
        self.sb.place(x=self.win.winfo_width() - self.sb_w - self.sb_m + 2,
                      y=self.grip_h + self.sb_m, height=max(10, h))
        self._sb_draw(hover=self._sb_drag is not None)

    def _sb_geom(self):
        """-> (y0, y1) ползунка в координатах дорожки"""
        h = max(10, int(self.sb.winfo_height() or 10))
        first, last = self._sb_view
        size = max(self.sb_min, (last - first) * h)
        free = max(0.0, h - size)
        span = max(1e-6, 1.0 - (last - first))
        y0 = free * min(1.0, first / span)
        return y0, y0 + size

    def _sb_draw(self, hover=False):
        c = self.sb
        c.delete("all")
        y0, y1 = self._sb_geom()
        wdt = self.sb_wide if hover else self.sb_thin
        x1 = self.sb_w - 2
        x0 = x1 - wdt
        col = "#ffffff" if hover else "#d7d9de"
        r = wdt / 2
        c.create_rectangle(x0, y0 + r, x1, y1 - r, fill=col, outline="")
        c.create_oval(x0, y0, x1, y0 + wdt, fill=col, outline="")
        c.create_oval(x0, y1 - wdt, x1, y1, fill=col, outline="")

    def _sb_press(self, e):
        y0, y1 = self._sb_geom()
        if y0 <= e.y <= y1:
            self._sb_drag = (e.y, self._sb_view[0])
            self._sb_draw(hover=True)
        else:  # клик по дорожке — листаем на страницу в ту сторону
            self.text.yview_scroll(-1 if e.y < y0 else 1, "pages")

    def _sb_motion(self, e):
        if self._sb_drag is None:
            return
        y_start, first_start = self._sb_drag
        y0, y1 = self._sb_geom()
        free = max(1.0, self.sb.winfo_height() - (y1 - y0))
        span = 1.0 - (self._sb_view[1] - self._sb_view[0])
        self.text.yview_moveto(first_start + (e.y - y_start) / free * span)

    def _sb_release(self, e):
        self._sb_drag = None
        inside = 0 <= e.x < self.sb.winfo_width() and 0 <= e.y < self.sb.winfo_height()
        self._sb_draw(hover=inside)

    # ---------------------------------------------------------------- размер/позиция
    def _begin(self):
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        for mk in ("b1", "b2"):
            if mk in self.text.mark_names():
                self.text.mark_unset(mk)

    def _mark(self, name):
        self.text.insert("end", "\n")
        self.text.mark_set(name, "end-1c")
        self.text.mark_gravity(name, "left")

    def _chrome(self):
        return self.grip_h + 1 + 2 * self.pady  # всё, кроме самого текста

    def _decide(self, c1, c2, c3, max_inner):
        """c1/c2/c3 — высота текста до конца перевода / оригинала / всего.
        -> (видимая высота текста, (метка, отступ) или None)"""
        mi = max(1, self.min_h - self._chrome())
        if c3 <= mi:
            return mi, None                              # всё короткое — видно сразу всё
        if c2 is not None and c2 <= mi:
            return mi, ("b2", mi - c2)                   # перевод + оригинал, ошибки — ниже
        if c1 < mi:
            return mi, ("b1", mi - c1)                   # только перевод (минимальный размер)
        return min(c1, max_inner), ("b1", 0)             # только перевод — ровно по нему

    def _apply(self, inner, push):
        t = self.text
        t.tag_remove("push", "1.0", "end")
        if push and push[0] in t.mark_names():
            t.tag_configure("push", spacing1=max(push[1], 8))
            t.tag_add("push", push[0], f"{push[0]}+1c")
        return inner + self._chrome()

    def _work_area(self, x, y):
        return work_area_at(x + self.W // 2, y + self.grip_h)

    def _clamp(self, x, y, W, H):
        wl, wt, wr, wb = self._work_area(x, y)
        return int(min(max(x, wl), wr - W)), int(min(max(y, wt), wb - H))

    def _finish(self, top, src, extra=None):
        """Оценка размеров расчётом (быстро, без мигания) + уточнение по Tk через 80 мс."""
        self.text.config(state="disabled")
        self.text.yview_moveto(0)
        w = self.win

        if self.placed:
            x, y = w.winfo_x(), w.winfo_y()
        elif self.app.popup_pos:
            x, y = self.app.popup_pos
        else:  # по умолчанию: справа сверху на мониторе, где выделяли
            l, tp, r, b = self.sel_rect
            wl, wt, wr, wb = work_area_at((l + r) // 2, (tp + b) // 2)
            x, y = wr - self.W - self.margin, wt + self.margin
        wa = self._work_area(x, y)
        self.max_inner = int((wa[3] - wa[1]) * 0.7) - self._chrome()

        width = self.W - 2 - 2 * self.padx
        text, f = top
        c1 = wrap_lines(text, f, width) * f.metrics("linespace")
        if extra:
            c1 += (self.f_gap.metrics("linespace")
                   + wrap_lines(extra, self.f_dict, width) * self.f_dict.metrics("linespace"))
        c2 = None
        if src:
            c2 = (c1 + self.f_gap.metrics("linespace")
                  + wrap_lines(src, self.f_src, width) * self.f_src.metrics("linespace"))
        has_tail = self.text.compare("b2" if src else "b1", "<", "end-1c")
        c3 = (c2 if c2 is not None else c1) + (10 ** 6 if has_tail else 0)

        H = self._apply(*self._decide(c1, c2, c3, self.max_inner))
        x, y = self._clamp(x, y, self.W, H)
        w.geometry(f"{self.W}x{H}+{x}+{y}")
        if not self.placed:
            w.deiconify()
            self.placed = True
        w.lift()
        try:
            w.focus_force()
        except tk.TclError:
            pass
        w.after(80, self._refit)

    def _ypix(self, a, b):
        r_ = self.text.count(a, b, "update", "ypixels")
        return int(r_[0] if isinstance(r_, (tuple, list)) else (r_ or 0))

    def _refit(self):
        """Окно уже показано и имеет настоящую ширину — меряем точно средствами Tk."""
        if not self.alive:
            return
        t, w = self.text, self.win
        try:
            if abs(t.winfo_width() - (self.W - 2)) > 4:  # ширина ещё не применилась
                w.after(80, self._refit)
                return
            t.tag_remove("push", "1.0", "end")
            c1 = self._ypix("1.0", "b1")
            c2 = self._ypix("1.0", "b2") if "b2" in t.mark_names() else None
            c3 = self._ypix("1.0", "end")
        except (tk.TclError, ValueError):
            return
        H = self._apply(*self._decide(c1, c2, c3, self.max_inner))
        x, y = self._clamp(w.winfo_x(), w.winfo_y(), self.W, H)
        w.geometry(f"{self.W}x{H}+{x}+{y}")
        t.yview_moveto(0)
        self._on_scroll(*t.yview())


# ======================================================================== частые ошибки
class MistakesWindow:
    LANGS = {"Все языки": None, "Английский": "en", "Русский": "ru"}

    def __init__(self, app):
        self.app = app
        self.db = app.db
        self.rows = {}
        s = app.scale
        w = self.win = tk.Toplevel(app.root)
        w.title("SmartTranslator — частые ошибки")
        w.configure(bg=C["bg"])
        w.geometry(f"{int(1050 * s)}x{int(640 * s)}")
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.alive = True

        top = tk.Frame(w, bg=C["bg"])
        top.pack(fill="x", padx=10, pady=8)
        self.stats = tk.Label(top, text="", bg=C["bg"], fg=C["muted"], font=font(-1))
        self.stats.pack(side="left")
        flat_button(top, "Очистить базу", self.clear, fg=C["err"]).pack(side="right", padx=3)
        flat_button(top, "Удалить строку", self.delete_selected).pack(side="right", padx=3)
        flat_button(top, "Экспорт CSV", self.export).pack(side="right", padx=3)
        flat_button(top, "Обновить", self.refresh).pack(side="right", padx=3)
        self.lang_var = tk.StringVar(value="Все языки")
        cb = ttk.Combobox(top, textvariable=self.lang_var, values=list(self.LANGS), state="readonly",
                          width=12)
        cb.pack(side="right", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=10)

        # --- вкладка 1: ошибки
        f1 = tk.Frame(nb, bg=C["bg"])
        nb.add(f1, text="Частые ошибки")
        cols = ("count", "wrong", "correct", "category", "lang", "last")
        heads = ("Раз", "Ошибка", "Правильно", "Категория", "Язык", "Последний раз")
        widths = (50, 220, 220, 170, 60, 150)
        self.tree = ttk.Treeview(f1, columns=cols, show="headings", selectmode="browse")
        for c, h, wd in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=int(wd * s), anchor="center" if c in ("count", "lang") else "w")
        sb = ttk.Scrollbar(f1, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # --- вкладка 2: по типам
        f2 = tk.Frame(nb, bg=C["bg"])
        nb.add(f2, text="По типам")
        self.tree2 = ttk.Treeview(f2, columns=("cat", "lang", "total", "uniq"), show="headings")
        for c, h, wd in (("cat", "Тип ошибки", 360), ("lang", "Язык", 80),
                         ("total", "Всего раз", 120), ("uniq", "Разных ошибок", 140)):
            self.tree2.heading(c, text=h)
            self.tree2.column(c, width=int(wd * s), anchor="w" if c == "cat" else "center")
        self.tree2.pack(fill="both", expand=True)

        # --- подробности
        self.details = tk.Text(w, height=6, wrap="word", bg=C["panel"], fg=C["fg"], relief="flat",
                               bd=0, padx=12, pady=8, font=font(), highlightthickness=0)
        self.details.pack(fill="x", padx=10, pady=10)
        self.details.tag_configure("h", font=font(0, True), foreground=C["acc"])
        self.details.tag_configure("muted", foreground=C["muted"])
        self._show_details(None)
        self.refresh()

    def _lang(self):
        return self.LANGS.get(self.lang_var.get())

    def refresh(self):
        lang = self._lang()
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for r in self.db.top(lang=lang):
            iid = str(r["id"])
            self.rows[iid] = r
            self.tree.insert("", "end", iid=iid, values=(
                r["count"], r["wrong"], r["correct"] or "—", r["category"] or r["rule_id"],
                r["lang"].upper(), (r["last_seen"] or "").replace("T", " ")))
        self.tree2.delete(*self.tree2.get_children())
        for r in self.db.by_category(lang=lang):
            self.tree2.insert("", "end", values=(r["category"], r["lang"].upper(), r["total"], r["uniq"]))
        st = self.db.stats()
        self.stats.config(text=f"Проверок: {st['checks']}   ·   ошибок найдено: {st['total']}"
                               f"   ·   разных: {st['unique']}")

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        self._show_details(self.rows.get(sel[0]) if sel else None)

    def _show_details(self, r):
        d = self.details
        d.config(state="normal")
        d.delete("1.0", "end")
        if not r:
            d.insert("end", "Выбери строку, чтобы увидеть объяснение и контекст.", "muted")
        else:
            d.insert("end", f"{r['wrong']}  →  {r['correct'] or '(перефразировать)'}\n", "h")
            d.insert("end", (r["explanation"] or "") + "\n")
            if r["context"]:
                d.insert("end", "Контекст: " + r["context"] + "\n", "muted")
            d.insert("end", f"Правило: {r['rule_id']}   ·   впервые: "
                            f"{(r['first_seen'] or '').replace('T', ' ')}", "muted")
        d.config(state="disabled")

    def export(self):
        path = filedialog.asksaveasfilename(parent=self.win, defaultextension=".csv",
                                            initialdir=self.app.app_dir, initialfile="mistakes.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            self.db.export_csv(path)
            try:
                os.startfile(path)
            except Exception:
                pass

    def delete_selected(self):
        sel = self.tree.selection()
        if sel:
            self.db.delete(int(sel[0]))
            self.refresh()
            self._show_details(None)

    def clear(self):
        if messagebox.askyesno("Очистить базу", "Удалить все сохранённые ошибки и историю?",
                               parent=self.win):
            self.db.clear()
            self.refresh()
            self._show_details(None)

    def show(self):
        self.refresh()
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def close(self):
        self.alive = False
        self.win.destroy()
