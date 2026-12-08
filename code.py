"""Mini-moteur de fission multimodale (TP6 IHM) - bus Ivy.

Medias de sortie :
  1. fenetre tkinter (texte courant, mis en forme selon les attributs)
  2. voix : agent ppilot5 (SSML, prosodie variable)
  3. plage braille : agent Processing Braille_display

Modes CARE :
  - concurrent : les 3 medias recoivent la meme information, y compris les
    attributs typo-dimensionnels (gras, titre...) rendus par chaque media
    (equivalence d'effet).
  - synergique : les attributs sont portes par la voix seule (annonce orale
    "titre de niveau 1 : ..."); ecran et braille ne montrent que le contenu
    brut (complementarite).

Commandes acceptees aussi sur le bus :
  Fission Command=play|pause|restart     Fission Mode=concurrent|synergique
"""
import os
import queue
import subprocess
import sys
import tkinter as tk
import unicodedata
from html import escape
from html.parser import HTMLParser
from tkinter import filedialog, ttk

from ivy.std_api import IvyBindMsg, IvyInit, IvySendMsg, IvyStart, IvyStop

BUS = os.environ.get("IVY_BUS", "127.255.255.255:2010")
HERE = os.path.dirname(os.path.abspath(__file__))
PPILOT = os.path.join(HERE, "ppilot5_3.3", "ppilot5.exe")
BRAILLE_CELLS = 9  # Braille_display tronque a 9 caracteres
BRAILLE_STEP_MS = 1500

BLOCK_TAGS = {"h1", "h2", "h3", "p", "li", "ul", "ol"}
STYLE_TAGS = {"b": "bold", "strong": "bold", "i": "italic", "em": "italic",
              "u": "underline"}



# ----------------------------------------------------------------- parsing
class Block:
    def __init__(self, kind):
        self.kind = kind          # h1 h2 h3 li p
        self.runs = []            # [(texte, {styles})]

    @property
    def text(self):
        return "".join(t for t, _ in self.runs).strip()


class DocParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.cur = None
        self.styles = []

    def close_block(self):
        if self.cur and self.cur.text:
            self.blocks.append(self.cur)
        self.cur = None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "li", "p"):
            self.close_block()
            self.cur = Block(tag)
        elif tag in BLOCK_TAGS:
            self.close_block()
        elif tag in STYLE_TAGS:
            self.styles.append(STYLE_TAGS[tag])

    def handle_endtag(self, tag):
        if tag in BLOCK_TAGS:
            self.close_block()
        elif tag in STYLE_TAGS and STYLE_TAGS[tag] in self.styles:
            self.styles.remove(STYLE_TAGS[tag])

    def handle_data(self, data):
        words = data.split()
        if not words:
            return
        text = " ".join(words)
        if data[:1].isspace():
            text = " " + text
        if data[-1:].isspace():
            text += " "
        if self.cur is None:
            self.cur = Block("p")
            text = text.lstrip()
        self.cur.runs.append((text, set(self.styles)))


def load_blocks(path):
    raw = open(path, "rb").read()
    try:
        html = raw.decode("utf-8")
    except UnicodeDecodeError:
        html = raw.decode("cp1252", errors="replace")
    parser = DocParser()
    parser.feed(html)
    parser.close_block()
    return parser.blocks

# ------------------------------------------------------------------ voix
LABELS = {"h1": "titre de niveau 1", "h2": "titre de niveau 2",
          "h3": "titre de niveau 3", "li": "élément de liste"}


def ssml_prosodic(block):
    """Concurrent : les attributs sont traduits en prosodie."""
    parts = []
    for text, st in block.runs:
        t = escape(text)
        if "bold" in st:
            t = ('<prosody rate="slow" volume="x-loud">'
                 f'<emphasis level="strong">{t}</emphasis></prosody>')
        if "italic" in st:
            t = f'<prosody pitch="+15%">{t}</prosody>'
        if "underline" in st:
            t = f'<emphasis level="moderate">{t}</emphasis>'
        parts.append(t)
    body = "".join(parts).strip()
    if block.kind == "h1":
        return ('<break time="900ms"/><prosody volume="x-loud" rate="slow" '
                f'pitch="+10%">{body}</prosody><break time="700ms"/>')
    if block.kind in ("h2", "h3"):
        return ('<break time="600ms"/><prosody volume="loud" '
                f'pitch="+5%">{body}</prosody><break time="400ms"/>')
    if block.kind == "li":
        return f'<break time="250ms"/>{body}<break time="250ms"/>'
    return body


def ssml_announced(block):
    """Synergique : la voix annonce les attributs."""
    parts = []
    for text, st in block.runs:
        t = escape(text)
        if "bold" in st:
            t = f'<break time="200ms"/>en gras : {t}<break time="200ms"/>'
        elif "italic" in st:
            t = f'<break time="200ms"/>en italique : {t}<break time="200ms"/>'
        elif "underline" in st:
            t = f'<break time="200ms"/>souligné : {t}<break time="200ms"/>'
        parts.append(t)
    body = "".join(parts).strip()
    if block.kind in LABELS:
        return f'{LABELS[block.kind]} : <break time="300ms"/>{body}'
    return body


# ---------------------------------------------------------------- braille
def braille_chunks(text):
    plain = "".join(c for c in unicodedata.normalize("NFKD", text)
                    if not unicodedata.combining(c))
    chunks, cur = [], ""
    for word in plain.split():
        while len(word) > BRAILLE_CELLS:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(word[:BRAILLE_CELLS])
            word = word[BRAILLE_CELLS:]
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= BRAILLE_CELLS:
            cur += " " + word
        else:
            chunks.append(cur)
            cur = word
    if cur:
        chunks.append(cur)
    return chunks or [""]


# ----------------------------------------------------------------- moteur
class App:
    FONTS = {"h1": 30, "h2": 24, "h3": 20}

    def __init__(self, root):
        self.root = root
        root.title("Moteur de fission multimodale")
        self.q = queue.Queue()
        self.blocks = []
        self.idx = 0
        self.playing = False
        self.paused = False
        self.gen = 0               # invalide les timers perimes
        self.chunks = []
        self.chunk_i = 0
        self.braille_job = None
        self.timer_job = None
        self.mode = tk.StringVar(value="concurrent")
        self.use = {k: tk.BooleanVar(value=True)
                    for k in ("ecran", "voix", "braille")}
        self.build_ui()
        self.start_ivy()
        self.ppilot = None
        if os.path.exists(PPILOT) and "--no-ppilot" not in sys.argv:
            self.ppilot = subprocess.Popen(
                [PPILOT, "-b", BUS], cwd=os.path.dirname(PPILOT))
        default = os.path.join(HERE, "Toulouse.html")
        if os.path.exists(default):
            self.open_file(default)
        root.after(50, self.poll)
        root.protocol("WM_DELETE_WINDOW", self.quit)

    def build_ui(self):
        top = ttk.Frame(self.root, padding=6)
        top.pack(fill="x")
        ttk.Button(top, text="Ouvrir HTML…", command=self.choose_file
                   ).pack(side="left")
        for label, val in (("Concurrent", "concurrent"),
                           ("Synergique", "synergique")):
            ttk.Radiobutton(top, text=label, value=val, variable=self.mode,
                            command=self.on_mode).pack(side="left", padx=4)
        for k, v in self.use.items():
            ttk.Checkbutton(top, text=k, variable=v).pack(side="left")

        self.text = tk.Text(self.root, width=60, height=12, wrap="word",
                            font=("Georgia", 16), padx=16, pady=16,
                            state="disabled", cursor="arrow")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("bold", font=("Georgia", 16, "bold"),
                                foreground="#c00000")
        self.text.tag_configure("italic", font=("Georgia", 16, "italic"))
        self.text.tag_configure("underline", underline=True)
        for k, s in self.FONTS.items():
            self.text.tag_configure(k, font=("Georgia", s, "bold"),
                                    foreground="#1a3c8c", justify="center")
        self.text.tag_configure("li", lmargin1=24, lmargin2=40)

        bar = ttk.Frame(self.root, padding=6)
        bar.pack(fill="x")
        ttk.Button(bar, text="⏮ Début", command=self.restart).pack(side="left")
        ttk.Button(bar, text="▶ Play", command=self.play).pack(side="left")
        ttk.Button(bar, text="⏸ Pause", command=self.pause).pack(side="left")
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="right")

    def choose_file(self):
        p = filedialog.askopenfilename(filetypes=[("HTML", "*.html *.htm")])
        if p:
            self.open_file(p)

    def open_file(self, path):
        self.blocks = load_blocks(path)
        self.restart()

    def on_mode(self):
        if self.blocks:
            self.show(restart_media=self.playing)

    # ---- Ivy (les callbacks tournent dans le thread Ivy : on passe par q)
    def start_ivy(self):
        IvyInit("Fission_engine", "Fission_engine ready", 0,
                lambda *a: None, lambda *a: None)
        IvyStart(BUS)
        IvyBindMsg(lambda a, v: self.q.put(("answer", v)),
                   r"^ppilot5 Answer=(.*)")
        IvyBindMsg(lambda a, v: self.q.put(("cmd", v)),
                   r"^Fission Command=(.*)")
        IvyBindMsg(lambda a, v: self.q.put(("mode", v)),
                   r"^Fission Mode=(.*)")

    def send(self, msg):
        try:
            IvySendMsg(msg)
        except Exception as e:
            print("Ivy:", e)

    def poll(self):
        while True:
            try:
                kind, v = self.q.get_nowait()
            except queue.Empty:
                break
            v = v.strip()
            if kind == "answer" and v == "Finished":
                if self.playing and self.use["voix"].get():
                    self.next_block()
            elif kind == "cmd":
                {"play": self.play, "pause": self.pause,
                 "restart": self.restart}.get(v, lambda: None)()
            elif kind == "mode" and v in ("concurrent", "synergique"):
                self.mode.set(v)
                self.on_mode()
        self.root.after(50, self.poll)

    # ---- lecture
    def play(self):
        if not self.blocks or self.playing:
            return
        self.playing = True
        if self.paused:
            self.paused = False
            if self.use["voix"].get():
                self.send("ppilot5 Command=Resume")
            else:
                self.schedule_timer()
            self.schedule_braille()
        else:
            if self.idx >= len(self.blocks) - 1 and self.finished:
                self.idx = 0
            self.show(restart_media=True)

    finished = False

    def pause(self):
        if not self.playing:
            return
        self.playing = False
        self.paused = True
        self.gen += 1
        self.send("ppilot5 Command=Pause")
        self.cancel_jobs()

    def restart(self):
        self.gen += 1
        self.playing = False
        self.paused = False
        self.finished = False
        self.idx = 0
        self.send("ppilot5 Command=Stop")
        self.cancel_jobs()
        self.send("Braille_display Text=")
        if self.blocks:
            self.show(restart_media=False)

    def next_block(self):
        if self.idx + 1 >= len(self.blocks):
            self.playing = False
            self.finished = True
            self.gen += 1
            self.cancel_jobs()
            self.status.config(text="Fin")
            return
        self.idx += 1
        self.show(restart_media=True)

    def cancel_jobs(self):
        for j in ("braille_job", "timer_job"):
            if getattr(self, j):
                self.root.after_cancel(getattr(self, j))
                setattr(self, j, None)

    # ---- diffusion d'un bloc sur les medias
    def show(self, restart_media):
        block = self.blocks[self.idx]
        concurrent = self.mode.get() == "concurrent"
        self.gen += 1
        self.cancel_jobs()
        self.status.config(
            text=f"{self.idx + 1}/{len(self.blocks)} - {self.mode.get()}")
        self.render_screen(block, styled=concurrent)
        if not restart_media:
            return

        if self.use["voix"].get():
            ssml = ssml_prosodic(block) if concurrent else ssml_announced(block)
            self.send("ppilot5 Command=Stop")
            self.send("ppilot5 SaySSML=" + ssml)
        else:
            self.schedule_timer()

        self.chunks = (braille_chunks(block.text)
                       if self.use["braille"].get() else [])
        self.chunk_i = 0
        self.schedule_braille(first=True)

    def render_screen(self, block, styled):
        t = self.text
        t.config(state="normal")
        t.delete("1.0", "end")
        if not self.use["ecran"].get():
            t.insert("end", "(écran désactivé)")
        else:
            base = (block.kind,) if styled else ()
            for text, st in block.runs:
                t.insert("end", text, base + (tuple(st) if styled else ()))
        t.config(state="disabled")

    def schedule_braille(self, first=False):
        if not self.chunks:
            return
        gen = self.gen
        if not first:
            self.chunk_i = (self.chunk_i + 1) % len(self.chunks)
        self.send("Braille_display Text=" + self.chunks[self.chunk_i])
        if len(self.chunks) > 1:
            self.braille_job = self.root.after(
                BRAILLE_STEP_MS,
                lambda: gen == self.gen and self.schedule_braille())

    def schedule_timer(self):
        """Sans voix, avance a vitesse de lecture fixe."""
        gen = self.gen
        ms = max(1500, 70 * len(self.blocks[self.idx].text))
        self.timer_job = self.root.after(
            ms, lambda: gen == self.gen and self.playing and self.next_block())

    def quit(self):
        self.send("ppilot5 Command=Stop")
        if self.ppilot:
            self.send("ppilot5 Command=Quit")
        try:
            IvyStop()
        except Exception:
            pass
        self.root.destroy()


if __name__ == "__main__":

    root = tk.Tk()
    App(root)
    root.mainloop()
