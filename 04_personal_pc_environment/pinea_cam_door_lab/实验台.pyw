import queue
import threading
import tkinter as tk

from cabinet import ACK, CONTROL, QUERY, STATUS, Model, PineaCam, VirtualBoard, interpret_local
from voice import Microphone, capture, transcribe_bytes


BG = "#F4F4EE"
PAPER = "#FFFEFA"
INK = "#17352D"
MUTED = "#48675A"
GREEN = "#17684D"
LINE = "#B9CAC0"
OPEN = "#E6AC42"
FONT = "Microsoft YaHei UI"


def label(parent, text="", size=10, bold=False, **kwargs):
    defaults = dict(anchor="w", justify="left", bg=parent["bg"], fg=INK)
    return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"), **(defaults | kwargs))


def button(parent, title, command, primary=False):
    return tk.Button(parent, text=title, command=command, font=(FONT, 10), cursor="hand2", bd=0,
                     relief="flat", padx=11, pady=5, bg=GREEN if primary else "#E1EBE2",
                     fg="white" if primary else INK, activebackground="#C2DAC7")


class App:
    def __init__(self, root):
        self.root = root
        self.board = VirtualBoard()
        self.cam = PineaCam(self.board.receive)
        self.mic = Microphone()
        self.model = None
        self.job = None
        self.timer = None
        self.q = queue.Queue()
        self.last_box = None
        root.title("松果 CAM · 柜门实验台")
        root.configure(bg=BG)
        root.geometry("900x640")
        root.minsize(790, 560)
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=22, pady=(14, 4))
        label(header, "柜门实验台", 20, True).pack(side="left")
        self.mode = button(header, "离线模式  ·  模型设置", self.configure)
        self.mode.pack(side="right")
        label(root, "笔记本模拟松果 CAM、ESP32 和四扇门的门磁。", fg=MUTED).pack(fill="x", padx=22)
        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=12)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=4, uniform="x")
        body.columnconfigure(1, weight=6, uniform="x")
        left = tk.Frame(body, bg=PAPER, padx=10, pady=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 11))
        right = tk.Frame(body, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        label(left, "模拟柜门", 14, True).pack(fill="x")
        self.canvas = tk.Canvas(left, bg=PAPER, highlightthickness=0, width=240, height=180)
        self.canvas.pack(fill="both", expand=True, pady=5)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.counter = label(left, size=11, fg=MUTED)
        self.counter.pack(fill="x", pady=3)
        self.reset_btn = button(left, "重新开始（四扇门关上）", self.reset)
        self.reset_btn.pack(anchor="w", pady=(4, 0))
        label(right, "对柜子说一句话", 14, True).pack(fill="x")
        self.text = tk.StringVar(value="3号门开着吗？")
        self.entry = tk.Entry(right, font=(FONT, 12), textvariable=self.text, relief="solid", bd=1)
        self.entry.pack(fill="x", ipady=4, pady=(5, 6))
        self.entry.bind("<Return>", lambda _: self.submit())
        tools = tk.Frame(right, bg=BG)
        tools.pack(fill="x")
        self.record_btn = button(tools, "开始录音", self.record)
        self.record_btn.pack(side="left", padx=(0, 7))
        self.run_btn = button(tools, "执行这句话", self.submit, True)
        self.run_btn.pack(side="left")
        self.hint = label(right, "也可以直接点下面的例句。", size=9, fg=MUTED, wraplength=425)
        self.hint.pack(fill="x", pady=(4, 7))
        ex = tk.Frame(right, bg=BG)
        ex.pack(fill="x")
        self.examples = []
        for phrase in ["3号门开着吗？", "把3号门打开"]:
            b = button(ex, phrase, lambda s=phrase: self.example(s))
            b.pack(side="left", padx=(0, 6))
            self.examples.append(b)
        label(right, "柜子的回答", 13, True).pack(fill="x", pady=(12, 2))
        self.reply = label(right, "四扇门都关着。先问问 3 号门。", size=13, bold=True,
                           bg="#DDECE0", padx=10, pady=9, wraplength=410)
        self.reply.pack(fill="x")
        label(right, "最近一次串口收发", 11, True).pack(fill="x", pady=(12, 3))
        self.frames = tk.Label(right, text="等待第一句话", anchor="nw", justify="left",
                               font=("Consolas", 10), bg=PAPER, fg=INK, padx=7, pady=5)
        self.frames.pack(fill="x")
        self.draw()
        self.controls()
        self.poll_id = root.after(80, self.poll)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def draw(self):
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 12 or h < 12:
            return
        for i, opened in enumerate(self.board.doors):
            col, row = i % 2, i // 2
            x, y = col*w/2+6, row*h/2+5
            r, b = (col+1)*w/2-6, (row+1)*h/2-5
            c.create_rectangle(x,y,r,b,fill="#324E40" if opened else "#E7EEE7",
                               outline=GREEN if self.last_box==i+1 else LINE, width=3 if self.last_box==i+1 else 1)
            if opened:
                c.create_polygon(x+2,y+2,x+(r-x)*.28,y+12,x+(r-x)*.28,b-12,x+2,b-2,
                                 fill=OPEN,outline="#B7842E")
            else:
                c.create_line(r-13,(y+b)/2-5,r-13,(y+b)/2+5,fill=MUTED,width=3)
            px = (x+r)/2+(5 if opened else 0)
            c.create_text(px,(y+b)/2-10,text=f"{i+1} 号",font=(FONT,14,"bold"),fill="white" if opened else INK)
            c.create_text(px,(y+b)/2+15,text="门已打开" if opened else "门已关",font=(FONT,10),fill="white" if opened else MUTED)
        self.counter.config(text=f"门位置变化次数：{self.board.moves}")

    def controls(self):
        free = not self.job and not self.mic.active
        for widget in [self.entry,self.run_btn,self.mode,self.reset_btn,*self.examples]:
            widget.config(state="normal" if free else "disabled")
        self.record_btn.config(state="disabled" if self.job else "normal",
                               text="结束并听写" if self.mic.active else "开始录音")

    def reset(self):
        self.board = VirtualBoard()
        self.cam = PineaCam(self.board.receive)
        self.last_box = None
        self.text.set("3号门开着吗？")
        self.reply.config(text="已复位，四扇门都关着。")
        self.frames.config(text="等待第一句话")
        self.draw()

    def example(self, phrase):
        if self.job or self.mic.active:
            return
        self.text.set(phrase)
        self.submit()

    def submit(self):
        if self.job or self.mic.active:
            return
        sentence = self.text.get().strip()
        if not sentence:
            self.hint.config(text="请先录一句话，或在输入框打字。")
            return
        if self.model:
            self.start_job("理解", self.model.interpret, sentence)
        else:
            self.apply(*interpret_local(sentence))

    def apply(self, action, box):
        if action == "clarify":
            self.reply.config(text="没听准是哪扇门，或你是想查询还是控制。请核对文字。")
            self.frames.config(text="本次未发串口帧")
            return
        before = self.board.doors[box-1]
        door, trace = self.cam.run(action, box)
        state = {0:"关着",1:"开着",255:"状态未知"}[door]
        if action == "query":
            self.reply.config(text=f"{box} 号门{state}。这次只查询，柜门没动。")
        else:
            moved = "模拟门磁已确认" if before != bool(door) else "位置未改变"
            self.reply.config(text=f"{box} 号门目前{state}。{moved}。")
        names = {QUERY:"查询",STATUS:"状态",CONTROL:"控制",ACK:"受理"}
        self.frames.config(text="\n".join(f"{direction} {names[p[2]]}   {p.hex(' ').upper()}" for direction,p in trace))
        self.last_box = box
        self.draw()

    def record(self):
        if self.job:
            return
        if self.mic.active:
            if self.timer:
                self.root.after_cancel(self.timer)
                self.timer = None
            try:
                data = capture(self.mic)
            except (OSError, ValueError) as err:
                self.hint.config(text=f"录音未完成：{err}")
            else:
                self.start_job("听写",transcribe_bytes,data)
        else:
            try:
                self.mic.start()
            except OSError:
                self.hint.config(text="无法打开麦克风。请检查 Windows 麦克风权限，或直接输入。")
            else:
                self.text.set("")
                self.hint.config(text="正在录音，说完点“结束并听写”（最长 20 秒）。")
                self.timer = self.root.after(20000, self.record)
        self.controls()

    def start_job(self, kind, fn, arg):
        self.job = kind
        self.controls()
        self.hint.config(text="正在本机听写…" if kind=="听写" else "正在请模型理解这句话…")
        def worker():
            try:
                self.q.put((kind,fn(arg),None))
            except Exception as e:
                msg = str(e) if kind=="理解" and isinstance(e,ValueError) else "处理未完成。请重试或改用文字和离线例句。"
                self.q.put((kind,None,msg))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        try:
            kind,value,error = self.q.get_nowait()
        except queue.Empty:
            pass
        else:
            self.job=None
            self.controls()
            if error:
                self.hint.config(text=error)
                self.frames.config(text="本次未发串口帧")
            elif kind=="听写":
                self.text.set(value)
                self.hint.config(text="请核对格号和原话，可改字。点“执行这句话”后才发送。" if value else "没有听清。请重录或打字。")
            else:
                self.hint.config(text="模型已返回。")
                self.apply(*value)
        self.poll_id = self.root.after(80,self.poll)

    def configure(self):
        d = tk.Toplevel(self.root)
        d.title("语义模型设置")
        d.configure(bg=BG, padx=16, pady=14)
        d.transient(self.root)
        d.grab_set()
        label(d,"离线模式可直接测试查询与开关门。",12,True).pack(fill="x")
        label(d,"启用接口后，每次执行只把输入框文字发给提供方，密钥仅本次使用。",wraplength=380).pack(fill="x",pady=5)
        fields=[]
        for title,val,mask in [
            ("兼容 Chat Completions 的 HTTPS 地址",self.model.base if self.model else "",""),
            ("模型名",self.model.name if self.model else "",""),
            ("密钥",self.model.key if self.model else "","*")]:
            label(d,title).pack(fill="x")
            e=tk.Entry(d,width=48,show=mask)
            e.pack(fill="x",ipady=3,pady=(0,6))
            e.insert(0,val)
            fields.append(e)
        msg=label(d,fg="#99321F")
        msg.pack(fill="x")
        def choose(online):
            if online:
                try:
                    self.model=Model(*(e.get().strip() for e in fields))
                except ValueError as err:
                    msg.config(text=str(err))
                    return
            else:
                self.model=None
            self.mode.config(text=("模型接口" if self.model else "离线模式")+"  ·  模型设置")
            d.destroy()
        row=tk.Frame(d,bg=BG);row.pack(fill="x")
        button(row,"使用模型接口",lambda:choose(True),True).pack(side="left")
        button(row,"使用离线模式",lambda:choose(False)).pack(side="right")

    def close(self):
        if self.timer:
            self.root.after_cancel(self.timer)
        self.root.after_cancel(self.poll_id)
        try:
            self.mic.close()
        finally:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
