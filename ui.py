"""Child-friendly widgets for the H.E.A.R. display.

Sizes are written for an 800x480 screen and multiplied by ``SCALE`` (set by
``fix_scaling``), so the same layout fills a 1024x600 7" panel.

Bright, high-contrast and calm: a header with the app state and battery,
the sentence with its keywords coloured like their picture cards, and a
stage that shows a breathing microphone, a level meter while listening,
bouncing dots while thinking, and one rounded card per icon with its word
underneath. Nothing here talks to the microphone or the speech engines.
"""

import math
import re
import time
import tkinter as tk
import tkinter.font as tkfont

import emoji_render
from emoji_lookup import icon_info

# --- Theme ---
BG = "#FFF8EC"            # warm paper
HEADER_BG = "#2F4B7C"     # friendly navy
HEADER_FG = "#FFFFFF"
TEXT_FG = "#1E2A3B"
MUTED_FG = "#6B7280"
CARD_SHADOW = "#EADFCB"
BUTTON_BG = "#2F4B7C"
BUTTON_ACTIVE = "#E4572E"

STATE_STYLES = {           # pill text, pill colour, ring/dot colour
    "loading":   ("Getting ready", "#8D99AE", "#8D99AE"),
    "ready":     ("Ready", "#2A9D8F", "#7CC6BC"),
    "listening": ("Listening", "#E4572E", "#F29479"),
    "thinking":  ("Thinking", "#F4A259", "#F4A259"),
    "result":    ("Ready", "#2A9D8F", "#7CC6BC"),
    "message":   ("Try again", "#8E7DBE", "#B8ABDD"),
    "error":     ("Needs help", "#9B2226", "#C9787B"),
    "shutdown":  ("Turning off", "#6B7280", "#9CA3AF"),
}

# Pastel card fill and strong border/text colour per icons.json category.
CATEGORY_COLORS = {
    "feelings":                  ("#FFE3EC", "#D63F75"),
    "needs":                     ("#E1F0FF", "#1E6FD9"),
    "health and body":           ("#FFE4E1", "#D93A2B"),
    "food":                      ("#FFF0DB", "#E07A00"),
    "people":                    ("#F1E6FA", "#8A3FBF"),
    "people and places":         ("#ECE7FA", "#5B3FBF"),
    "places and travel":         ("#DDF5F7", "#00808C"),
    "responses":                 ("#E3F5E5", "#2E8B3A"),
    "questions":                 ("#FFF7CC", "#B58500"),
    "hearing and communication": ("#DDF1FC", "#0A79B5"),
    "things and activities":     ("#EEF6DF", "#5F8F1E"),
    "classroom":                 ("#FFF3D1", "#C27C00"),
    "play":                      ("#FFE3F1", "#C7177A"),
    "things and animals":        ("#F2EAE4", "#7A5238"),
    "time and weather":          ("#E5E8FA", "#3346B0"),
    "safety":                    ("#FFE1E1", "#B71C1C"),
    "colours":                   ("#F4F4F4", "#545454"),
}
DEFAULT_CARD = ("#FFFFFF", "#5C7A99")

# Fonts made for beginning readers come first; the rest are common fallbacks.
PREFERRED_FONTS = ("Andika", "Comic Neue", "Nunito", "Atkinson Hyperlegible",
                   "DejaVu Sans", "Segoe UI", "Arial")


BASE_SIZE = (800, 480)
SCALE = 1.0


def px(value):
    """A size from the 800x480 design, in pixels on this screen."""
    return round(value * SCALE)


def layout_scale(width, height):
    return min(width / BASE_SIZE[0], height / BASE_SIZE[1])


def fix_scaling(root, scale=1.0):
    """Size fonts and drawings for this screen whatever DPI it reports.

    Small HDMI LCDs and HiDPI laptops report a large DPI, which would make
    point-sized text overflow, so fonts are pinned to 96 DPI times ``scale``.
    """
    global SCALE
    SCALE = scale
    root.tk.call("tk", "scaling", 96 / 72 * scale)


def pick_font(root):
    available = set(tkfont.families(root))
    for family in PREFERRED_FONTS:
        if family in available:
            return family
    return "TkDefaultFont"


def card_colors(char):
    _label, category = icon_info(char)
    return CATEGORY_COLORS.get(category, DEFAULT_CARD)


def rounded_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
    r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    points = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
              x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
    return canvas.create_polygon(points, smooth=True, **kwargs)


class Header(tk.Frame):
    """App name on the left, state pill in the middle, battery on the right."""

    def __init__(self, master, font_family):
        super().__init__(master, bg=HEADER_BG, height=px(54))
        self.pack_propagate(False)
        left = tk.Frame(self, bg=HEADER_BG)
        left.pack(side="left", padx=(px(12), 0))
        logo = emoji_render.get_emoji_image("\U0001F9BB", px(34), master=self)  # ear with hearing aid
        if logo is not None:
            icon = tk.Label(left, image=logo, bg=HEADER_BG)
            icon.image = logo
            icon.pack(side="left")
        tk.Label(left, text="H.E.A.R.", font=(font_family, 20, "bold"),
                 fg=HEADER_FG, bg=HEADER_BG).pack(side="left", padx=(px(6), 0))

        self.battery = BatteryIndicator(self, font_family)
        self.battery.pack(side="right", padx=(0, px(12)))

        self.pill = tk.Label(self, text="", font=(font_family, 15, "bold"),
                             fg=HEADER_FG, padx=px(16), pady=px(3))
        self.pill.place(relx=0.5, rely=0.5, anchor="center")

    def set_state(self, state):
        text, colour, _ring = STATE_STYLES[state]
        self.pill.config(text=f"\u25CF  {text}", bg=colour)


class BatteryIndicator(tk.Canvas):
    """Battery outline, coloured fill, percent and a bolt while charging."""

    LOW = 20

    def __init__(self, master, font_family):
        super().__init__(master, width=px(136), height=px(36), bg=HEADER_BG, highlightthickness=0)
        self.font = (font_family, 14, "bold")
        self.percent = None
        self.charging = None
        self.visible_fill = True
        self.draw()

    def set(self, percent, charging):
        self.percent, self.charging = percent, charging
        self.draw()

    def _outline(self, colour):
        self.create_rectangle(px(8), px(9), px(50), px(27), outline=colour, width=max(2, px(2)))
        self.create_rectangle(px(50), px(14), px(54), px(22), outline=colour, fill=colour)

    def draw(self):
        self.delete("all")
        if self.percent is None:
            self._outline("#C8D3E6")
            self.create_text(px(84), px(18), text="--%", font=self.font, fill="#C8D3E6")
            return
        percent = self.percent
        colour = "#43C463" if percent > 50 else "#FFC233" if percent > self.LOW else "#FF5A4E"
        self._outline(HEADER_FG)
        if self.visible_fill:
            width = max(2, round(px(38) * percent / 100))
            self.create_rectangle(px(11), px(12), px(11) + width, px(24), outline="", fill=colour)
        if self.charging:
            bolt = (31, 10, 23, 19, 29, 19, 26, 26, 35, 16, 29, 16)
            self.create_polygon(*(px(v) for v in bolt), fill=HEADER_FG, outline=HEADER_BG)
        self.create_text(px(96), px(18), text=f"{percent:.1f}%", font=self.font, fill=HEADER_FG)

    def tick(self, now):
        """Blink the fill when low and not charging."""
        low = self.percent is not None and self.percent <= self.LOW and not self.charging
        visible = (not low) or int(now * 2) % 2 == 0
        if visible != self.visible_fill:
            self.visible_fill = visible
            self.draw()


class Transcript(tk.Frame):
    """The spoken sentence, large, with matched words coloured like their cards."""

    def __init__(self, master, font_family, height=118):
        super().__init__(master, bg=BG, height=px(height))
        self.pack_propagate(False)
        self.font_family = font_family
        self.text = tk.Text(
            self, bg=BG, fg=TEXT_FG, bd=0, highlightthickness=0, wrap="word",
            cursor="arrow", takefocus=0, insertwidth=0, padx=px(16), pady=px(10),
            font=(font_family, 28, "bold"),
        )
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("center", justify="center")
        self.text.tag_configure("muted", foreground=MUTED_FG)
        self.text.bind("<Button-1>", lambda _e: "break")
        self.text.config(state="disabled")

    def _size_for(self, text):
        length = len(text)
        return 30 if length <= 34 else 26 if length <= 64 else 22 if length <= 110 else 18

    def show(self, text, matches=(), highlight=True, muted=False):
        size = self._size_for(text)
        body = self.text
        body.config(state="normal")
        body.delete("1.0", "end")
        body.config(font=(self.font_family, size, "bold"))
        body.insert("1.0", text)
        body.tag_add("center", "1.0", "end")
        if muted:
            body.tag_add("muted", "1.0", "end")
        elif highlight:
            for start, end, char in self._spans(text, matches):
                _fill, strong = card_colors(char)
                tag = f"kw{strong}"
                body.tag_configure(tag, foreground=strong, underline=True)
                body.tag_add(tag, f"1.0+{start}c", f"1.0+{end}c")
        body.config(state="disabled")

    @staticmethod
    def _spans(text, matches):
        """Character ranges of each matched phrase, in order, as (start, end, emoji)."""
        words = []  # (normalized word, start, end of the original token)
        for token in re.finditer(r"[A-Za-z0-9][A-Za-z0-9'.\-]*", text):
            for part in re.findall(r"[a-z0-9]+", token.group().lower()):
                words.append((part, token.start(), token.end()))
        spans, position = [], 0
        for phrase, char in matches:
            target = phrase.split()
            for j in range(position, len(words) - len(target) + 1):
                if [w for w, _s, _e in words[j:j + len(target)]] == target:
                    spans.append((words[j][1], words[j + len(target) - 1][2], char))
                    position = j + len(target)
                    break
            else:
                # Stems and fuzzy matches differ from the spoken word; match the first word only.
                for j in range(position, len(words)):
                    if words[j][0].startswith(target[0][:4]):
                        spans.append((words[j][1], words[j][2], char))
                        position = j + 1
                        break
        return spans


class Stage(tk.Canvas):
    """Middle of the screen: microphone, thinking dots, messages or picture cards."""

    MAX_CARDS = 12

    def __init__(self, master, font_family, width=800, height=262):
        super().__init__(master, bg=BG, highlightthickness=0, width=px(width), height=px(height))
        self.font_family = font_family
        self.mode = None
        self.state_colour = STATE_STYLES["ready"][2]
        self.rings = []
        self.dots = []
        self.slide_left = 0
        self.level = 0.0
        self.started = time.monotonic()

    def size(self):
        width = self.winfo_width() if self.winfo_width() > 10 else int(self["width"])
        height = self.winfo_height() if self.winfo_height() > 10 else int(self["height"])
        return width, height

    def _reset(self, mode, colour=None):
        self.delete("all")
        self.mode = mode
        self.rings, self.dots = [], []
        self.slide_left = 0
        self.started = time.monotonic()
        if colour:
            self.state_colour = colour

    # ----------------------------------------------------------- picture modes
    def clear(self):
        self._reset("empty")

    def show_microphone(self, state):
        """Idle or listening: a microphone with breathing rings."""
        self._reset(state, STATE_STYLES[state][2])
        width, height = self.size()
        cx, cy = width / 2, height / 2
        for _ in range(2):
            self.rings.append(self.create_oval(cx, cy, cx, cy, outline=self.state_colour, width=px(4)))
        r = px(82)
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#FFFFFF", outline="")
        self._image(cx, cy, "\U0001F3A4", px(118), fallback="MIC")

    def show_thinking(self):
        self._reset("thinking", STATE_STYLES["thinking"][2])
        width, height = self.size()
        cx, cy = width / 2, height / 2 - px(18)
        self._image(cx, cy, "\U0001F914", px(112), fallback="...")  # thinking face
        dot = px(10)
        for i in range(3):
            x = cx + (i - 1) * px(36)
            y = cy + px(84)
            self.dots.append((self.create_oval(x - dot, y - dot, x + dot, y + dot,
                                               fill=self.state_colour, outline=""), x, y))

    def show_picture(self, char, mode="message"):
        self._reset(mode, STATE_STYLES.get(mode, STATE_STYLES["message"])[2])
        width, height = self.size()
        cx, cy = width / 2, height / 2
        r = px(80)
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#FFFFFF",
                         outline=self.state_colour, width=px(4))
        self._image(cx, cy, char, px(112), fallback="!")

    def _image(self, x, y, char, size, fallback):
        image = emoji_render.get_emoji_image(char, size, master=self)
        if image is not None:
            self.create_image(x, y, image=image)
            self._keep = getattr(self, "_keep", [])[-40:] + [image]
        else:
            self.create_text(x, y, text=fallback, font=(self.font_family, 34, "bold"), fill=MUTED_FG)

    # ------------------------------------------------------------------- cards
    def show_cards(self, matches, animate=True):
        """One rounded card per icon, in sentence order; newest kept when crowded."""
        self._reset("cards")
        matches = list(matches)[-self.MAX_CARDS:]
        count = len(matches)
        width, height = self.size()
        if count <= 4:
            per_row, card_w, card_h, image_size, label_size = count, 156, 196, 116, 18
        elif count <= 5:
            per_row, card_w, card_h, image_size, label_size = 5, 142, 186, 104, 16
        else:
            per_row = math.ceil(count / 2)
            card_w, card_h, image_size, label_size = 118, 114, 66, 13
        card_w, card_h, image_size = px(card_w), px(card_h), px(image_size)
        rows = math.ceil(count / per_row)
        gap = px(12 if rows == 1 else 8)
        offset = px(18) if animate else 0
        total_h = rows * card_h + (rows - 1) * gap
        top = (height - total_h) / 2 + offset

        for index, (phrase, char) in enumerate(matches):
            row, col = divmod(index, per_row)
            in_row = min(per_row, count - row * per_row)
            row_w = in_row * card_w + (in_row - 1) * gap
            x1 = (width - row_w) / 2 + col * (card_w + gap)
            y1 = top + row * (card_h + gap)
            self._card(x1, y1, card_w, card_h, phrase, char, image_size, label_size)
        if animate:
            self.slide_left = offset

    def _card(self, x1, y1, w, h, phrase, char, image_size, label_size):
        fill, strong = card_colors(char)
        label, _category = icon_info(char)
        label = label or phrase
        radius = px(22)
        rounded_rect(self, x1 + px(3), y1 + px(5), x1 + w + px(3), y1 + h + px(5), radius,
                     fill=CARD_SHADOW, outline="", tags="cards")
        rounded_rect(self, x1, y1, x1 + w, y1 + h, radius, fill=fill, outline=strong,
                     width=px(3), tags="cards")
        label_h = px(label_size * 2 + 6)
        image_cy = y1 + (h - label_h) / 2 + px(4)
        image = emoji_render.get_emoji_image(char, image_size, master=self)
        if image is not None:
            self.create_image(x1 + w / 2, image_cy, image=image, tags="cards")
            self._keep = getattr(self, "_keep", [])[-40:] + [image]
            self.create_text(x1 + w / 2, y1 + h - label_h / 2 - px(4), text=label, width=w - px(12),
                             justify="center", font=(self.font_family, label_size, "bold"),
                             fill=strong, tags="cards")
        else:  # no picture for this emoji: the word fills the card
            self.create_text(x1 + w / 2, y1 + h / 2, text=label, width=w - px(12), justify="center",
                             font=(self.font_family, label_size + 4, "bold"), fill=strong, tags="cards")

    # --------------------------------------------------------------- animation
    def tick(self, now, level=0.0):
        elapsed = now - self.started
        width, height = self.size()
        cx, cy = width / 2, height / 2
        if self.rings:
            speed = 1.6 if self.mode == "listening" else 0.6
            for i, ring in enumerate(self.rings):
                phase = (elapsed * speed + i * 0.5) % 1.0
                boost = 30 * level if self.mode == "listening" else 0
                radius = px(84 + phase * (40 + boost))
                self.coords(ring, cx - radius, cy - radius, cx + radius, cy + radius)
                self.itemconfig(ring, width=max(1, round(5 * SCALE * (1 - phase))))
        dot = px(10)
        for i, (item, x, y) in enumerate(self.dots):
            lift = max(0.0, math.sin(elapsed * 6 - i * 0.9)) * px(14)
            self.coords(item, x - dot, y - dot - lift, x + dot, y + dot - lift)
        if self.slide_left > 0:
            step = min(px(6), self.slide_left)
            self.move("cards", 0, -step)
            self.slide_left -= step


class LevelMeter(tk.Canvas):
    """A row of bars that jump with the microphone volume while listening."""

    BARS = 9

    def __init__(self, master, height=30):
        self.step = px(12)
        super().__init__(master, width=self.BARS * self.step, height=px(height), bg=BG,
                         highlightthickness=0)
        self.level = 0.0
        self.shown = 0.0
        self.active = False
        self.bars = [self.create_rectangle(0, 0, 0, 0, fill=STATE_STYLES["listening"][1], outline="")
                     for _ in range(self.BARS)]
        self.tick(0.0)

    def set_level(self, level):
        self.level = max(0.0, min(1.0, level))

    def set_active(self, active):
        self.active = active
        if not active:
            self.level = 0.0

    def tick(self, now):
        target = self.level if self.active else 0.0
        self.shown += (target - self.shown) * 0.5
        height = int(self["height"])
        for i, bar in enumerate(self.bars):
            shape = 0.55 + 0.45 * math.sin(i / (self.BARS - 1) * math.pi)
            wobble = 0.75 + 0.25 * math.sin(now * 11 + i * 1.7)
            bar_h = px(4) + (height - px(6)) * self.shown * shape * wobble if self.active else 0
            x = i * self.step + px(2)
            self.coords(bar, x, height - bar_h, x + px(8), height)
