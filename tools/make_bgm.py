# にほんごクイズ BGM 生成（オリジナル曲を数式で合成してループ素材を作る）
import numpy as np, subprocess, sys
from scipy.signal import fftconvolve, lfilter, butter

SR = 44100
rng = np.random.default_rng(7)

def mtof(m): return 440.0 * 2 ** ((m - 69) / 12)
NOTE = {n: i for i, n in enumerate("C C# D D# E F F# G G# A A# B".split())}
def m(name, octv): return 12 * (octv + 1) + NOTE[name]

def env_adsr(n, a, d, s, r, sus_len):
    a, d, r = int(a * SR), int(d * SR), int(r * SR)
    sl = max(0, int(sus_len * SR) - a - d)
    e = np.concatenate([np.linspace(0, 1, max(a, 1)), np.linspace(1, s, max(d, 1)), np.full(sl, s), np.linspace(s, 0, max(r, 1))])
    return e[:n] if len(e) >= n else np.pad(e, (0, n - len(e)))

def lp(x, fc, order=2):
    b, a = butter(order, min(fc, SR / 2 - 100) / (SR / 2)); return lfilter(b, a, x)
def hp(x, fc, order=2):
    b, a = butter(order, fc / (SR / 2), "high"); return lfilter(b, a, x)
def bp(x, lo, hi):
    b, a = butter(2, [lo / (SR / 2), hi / (SR / 2)], "band"); return lfilter(b, a, x)

# --- 楽器 ---
def ep(f, dur, vel=1.0):  # FM エレピ
    n = int((dur + 1.2) * SR); t = np.arange(n) / SR
    idx = 2.2 * np.exp(-t * 6) + 0.3
    mod = np.sin(2 * np.pi * f * t) * idx
    tine = 0.25 * np.sin(2 * np.pi * f * 14 * t) * np.exp(-t * 30)
    y = (np.sin(2 * np.pi * f * t + mod) + tine) * env_adsr(n, .004, .6, .45, .35, dur)
    return y * vel * np.exp(-t * 0.8)

def pluck(f, dur, vel=1.0, bright=0.5, decay=0.996):  # Karplus-Strong（弦をはじく音）
    P = max(2, int(SR / f)); n = int((dur + 0.8) * SR)
    y = np.zeros(n + P + 1)
    burst = rng.uniform(-1, 1, P); burst = lp(burst, 1500 + 7000 * bright, 1)
    y[:P] = burst
    pos = P
    while pos < n:
        e = min(pos + P, n)
        prev = y[pos - P:e - P]; prev1 = y[pos - P - 1:e - P - 1] if pos - P - 1 >= 0 else np.concatenate([[0], y[pos - P:e - P - 1]])
        y[pos:e] = decay * 0.5 * (prev + prev1)
        pos = e
    y = y[:n]
    t = np.arange(n) / SR
    rel = np.ones(n); cut = int(dur * SR)
    if cut < n: rel[cut:] = np.exp(-np.arange(n - cut) / (0.08 * SR))
    return y * rel * vel

def saw(f, n, harm=None):
    t = np.arange(n) / SR; y = np.zeros(n)
    H = harm or int(min(40, (SR / 2) / f))
    for k in range(1, H + 1): y += np.sin(2 * np.pi * f * k * t) / k
    return y * 0.6

def bass(f, dur, vel=1.0, cutoff=700):
    n = int((dur + 0.1) * SR)
    y = saw(f, n, 24) + 0.6 * np.sin(2 * np.pi * f * np.arange(n) / SR)
    y = lp(y, cutoff, 2)
    return y * env_adsr(n, .005, .15, .7, .06, dur) * vel

def brass(f, dur, vel=1.0):
    n = int((dur + 0.25) * SR); t = np.arange(n) / SR
    y = sum(saw(f * d, n, 30) for d in (1, 1.004, 0.996)) / 3
    vib = 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t * 3, 0, 1)
    y = lp(y, 2600, 2)
    return y * env_adsr(n, .03, .2, .8, .18, dur) * vel

def pad(freqs, dur, vel=1.0):
    n = int((dur + 0.6) * SR); y = np.zeros(n)
    for f in freqs:
        for d in (0.997, 1.0, 1.003): y += saw(f * d, n, 18)
    y = lp(y / (3 * len(freqs)), 1400, 2)
    return y * env_adsr(n, .35, .3, .8, .5, dur) * vel

def kick(vel=1.0):
    n = int(0.45 * SR); t = np.arange(n) / SR
    f = 45 + 110 * np.exp(-t * 28)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 7)
    y += 0.3 * rng.uniform(-1, 1, n) * np.exp(-t * 300)
    return np.tanh(y * 1.6) * vel

def snare(vel=1.0):
    n = int(0.3 * SR); t = np.arange(n) / SR
    y = bp(rng.uniform(-1, 1, n), 1200, 8000) * np.exp(-t * 18) * 0.9
    y += np.sin(2 * np.pi * 190 * t) * np.exp(-t * 25) * 0.6
    return y * vel

def clap(vel=1.0):
    n = int(0.3 * SR); t = np.arange(n) / SR; y = np.zeros(n)
    nz = bp(rng.uniform(-1, 1, n), 900, 5000)
    for o in (0, .008, .017):
        k = int(o * SR); e = np.zeros(n); e[k:] = np.exp(-(t[:n - k]) * (60 if o < .017 else 14)); y += nz * e
    return y * 0.7 * vel

def hat(vel=1.0, open_=False):
    n = int((0.35 if open_ else 0.06) * SR); t = np.arange(n) / SR
    y = hp(rng.uniform(-1, 1, n), 7000, 2) * np.exp(-t * (9 if open_ else 70))
    return y * vel * 0.5

def wood(vel=1.0, f=1800):
    n = int(0.08 * SR); t = np.arange(n) / SR
    return (np.sin(2 * np.pi * f * t) + 0.4 * np.sin(2 * np.pi * f * 2.7 * t)) * np.exp(-t * 60) * vel * 0.5

def crash(vel=1.0):
    n = int(2.0 * SR); t = np.arange(n) / SR
    return hp(rng.uniform(-1, 1, n), 4000, 2) * np.exp(-t * 2.2) * vel * 0.35

# --- 譜面を置いていく ---
class Track:
    def __init__(s, bpm, bars, swing=0.0):
        s.bpm, s.bars, s.swing = bpm, bars, swing
        s.beat = 60 / bpm; s.L = int(round(bars * 4 * s.beat * SR))
        s.bus = {k: np.zeros(s.L * 2 + 4 * SR) for k in ("drum", "bass", "music", "pad", "lead")}
        s.pan = {}
    def t(s, bar, beat):
        b = beat
        frac = b % 1
        if s.swing and abs(frac - 0.5) < 1e-6: b = int(b) + 0.5 + s.swing
        return (bar * 4 + b) * s.beat
    def put(s, bus, sig, bar, beat, rep=2):
        for r in range(rep):
            st = int((s.t(bar, beat) + r * s.bars * 4 * s.beat) * SR)
            e = min(st + len(sig), len(s.bus[bus]))
            s.bus[bus][st:e] += sig[:e - st]

def stereo_rev(x, size=1.8, wet=0.25, seed=1):
    r = np.random.default_rng(seed); n = int(size * SR); t = np.arange(n) / SR
    out = []
    for ch in range(2):
        ir = r.uniform(-1, 1, n) * np.exp(-t * (6.9 / size)); ir = lp(ir, 6000, 1); ir /= np.sqrt(np.sum(ir ** 2))
        out.append(fftconvolve(x, ir)[:len(x)] * wet)
    return np.stack(out, 1)

def mixdown(T, name, gains, rev, duck=0.0, master=0.9):
    L = T.L
    mix = np.zeros((len(T.bus["drum"]), 2))
    for k, g in gains.items():
        x = T.bus[k] * g
        if duck and k in ("pad", "music"):  # キックに合わせて少し沈める
            env = np.ones(len(x)); kick_len = int(0.18 * SR)
            for bar in range(T.bars * 2):
                for b in range(4):
                    st = int(T.t(bar % T.bars, b) * SR) + (bar // T.bars) * T.bars * int(round(4 * T.beat * SR))
                    seg = np.linspace(1 - duck, 1, kick_len)
                    env[st:st + kick_len] = np.minimum(env[st:st + kick_len], seg[:len(env[st:st + kick_len])])
            x = x * env
        p = T.pan.get(k, 0.0)
        mix[:, 0] += x * (1 - max(0, p)); mix[:, 1] += x * (1 + min(0, p))
        if rev.get(k): mix += stereo_rev(x, wet=rev[k], seed=hash(k) % 100)
    # 2周目を1周分切り出す → 1周目の残響が頭に乗った完全なループ
    seg = mix[L:2 * L]
    seg = np.tanh(seg / np.max(np.abs(seg)) * 1.3) / np.tanh(1.3) * master
    pre, post = int(0.15 * SR), int(0.35 * SR)
    out = np.concatenate([seg[-pre:], seg, seg[:post]])
    wav = f"/home/claude/bgm/{name}.wav"
    from scipy.io import wavfile
    wavfile.write(wav, SR, (out * 32767).astype(np.int16))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-codec:a", "libmp3lame", "-b:a", "112k", f"/home/claude/bgm/{name}.mp3"], check=True)
    print(name, "loop sec", L / SR, "start", pre / SR)
    return L / SR, pre / SR

def chord_notes(root, kind, octv=4):
    iv = {"maj7": [0, 4, 7, 11], "m7": [0, 3, 7, 10], "7": [0, 4, 7, 10], "maj": [0, 4, 7], "min": [0, 3, 7], "sus": [0, 5, 7, 10], "9": [0, 4, 10, 14]}[kind]
    r = m(root, octv); return [r + i for i in iv]

info = {}

# ===== 1) ロビー：のんびりファンキー（F, 108bpm, 16小節） =====
T = Track(108, 16, swing=0.06)
prog = [("F","maj7"),("A","m7"),("A#","maj7"),("C","sus"),("F","maj7"),("D","m7"),("G","m7"),("C","9"),
        ("D","m7"),("A","m7"),("A#","maj7"),("A","m7"),("G","m7"),("A","m7"),("A#","maj7"),("C","9")]
for bar,(r,k) in enumerate(prog):
    notes = chord_notes(r, k, 4 if NOTE[r] < 5 else 3)
    for beat, dur, v in ((0, .9, .55), (1.5, .35, .45), (2.5, .35, .4), (3.5, .45, .45)):
        sig = sum(ep(mtof(n), dur, v) for n in notes) / len(notes); T.put("music", sig, bar, beat)
    R = m(r, 2)
    for beat, nn, d in ((0, R, .6), (1.5, R + 12, .25), (2, R + 7, .45), (3, R, .3), (3.5, R + 10 if k != "maj7" else R + 11, .3)):
        T.put("bass", bass(mtof(nn), d * T.beat, .9, 650), bar, beat)
    for beat in (0, 2.75):
        T.put("drum", kick(.95), bar, beat)
    T.put("drum", kick(.6), bar, 2)
    for beat in (1, 3): T.put("drum", snare(.75), bar, beat)
    T.put("drum", snare(.18), bar, 3.75)
    for i in range(8):
        T.put("drum", hat(.5 if i % 2 == 0 else .3, open_=(i == 7 and bar % 2 == 1)), bar, i / 2)
# メロディ（後半だけ。はじく音で人の演奏っぽく）
mel = [(8,0,"C",5,1),(8,1,"D",5,.5),(8,1.5,"F",5,1.5),(8,3,"A",5,1),(9,0.5,"G",5,.5),(9,1,"E",5,1),(9,2,"C",5,2),
       (10,0,"D",5,.5),(10,0.5,"F",5,.5),(10,1,"A",5,1),(10,2,"C",6,1),(10,3,"A",5,1),(11,0,"G",5,3),
       (12,0,"A#",4,.5),(12,.5,"D",5,.5),(12,1,"F",5,1),(12,2.5,"G",5,1.5),(13,0,"E",5,1),(13,1,"C",5,1),(13,2,"A",4,2),
       (14,0,"D",5,1),(14,1,"F",5,1),(14,2,"A",5,.5),(14,2.5,"G",5,.5),(14,3,"F",5,1),(15,0,"E",5,1),(15,1,"G",5,1),(15,2,"C",6,2)]
for bar, beat, n, o, d in mel:
    T.put("lead", pluck(mtof(m(n, o)), d * T.beat, .8, .55, .9975), bar, beat)
T.pan = {"lead": 0.25, "music": -0.15}
info["lobby"] = mixdown(T, "lobby", {"drum": .55, "bass": .55, "music": .5, "lead": .45}, {"music": .2, "lead": .3, "drum": .06}, duck=.25)

# ===== 2) 問題中：ドキドキする早いループ（A minor, 140bpm, 8小節） =====
T = Track(140, 8)
prog = [("A","min"),("F","maj"),("C","maj"),("G","maj"),("A","min"),("F","maj"),("D","min"),("E","maj")]
for bar,(r,k) in enumerate(prog):
    base = chord_notes(r, k, 4 if NOTE[r] <= 4 else 3)
    arp = [base[0], base[1], base[2], base[0] + 12, base[2], base[1], base[0] + 12, base[1] + 12]
    for i in range(16):
        n = arp[i % 8]
        T.put("lead", pluck(mtof(n), 0.18, .55 if i % 4 else .8, .7, .993), bar, i / 4)
    R = m(r, 2)
    for i in range(8):
        T.put("bass", bass(mtof(R + (12 if i % 4 == 3 else 0)), .22, .85 if i % 2 == 0 else .6, 500 + 300 * (i % 2)), bar, i / 2)
    T.put("pad", pad([mtof(x) for x in base], 4 * T.beat, .35), bar, 0)
    for b in range(4):
        T.put("drum", kick(1.0), bar, b)
        T.put("drum", wood(.45 if b % 2 else .6, 2100 if b == 0 else 1700), bar, b + 0.5)
    for b in (1, 3): T.put("drum", clap(.7), bar, b)
    for i in range(16): T.put("drum", hat(.45 if i % 2 else .22), bar, i / 4)
    if bar == 7:
        for i in range(4): T.put("drum", snare(.35 + .12 * i), bar, 3 + i / 4)
T.pan = {"lead": -0.2, "pad": 0.15}
info["question"] = mixdown(T, "question", {"drum": .55, "bass": .55, "lead": .4, "pad": .35}, {"lead": .22, "pad": .3, "drum": .05}, duck=.35)

# ===== 3) 結果発表：明るい勝利ループ（C major, 124bpm, 8小節） =====
T = Track(124, 8)
prog = [("C","maj"),("G","maj"),("A","min"),("F","maj"),("C","maj"),("G","maj"),("F","maj"),("G","maj")]
for bar,(r,k) in enumerate(prog):
    base = chord_notes(r, k, 4 if NOTE[r] <= 4 else 3)
    T.put("pad", pad([mtof(x) for x in base] + [mtof(base[0] - 12)], 4 * T.beat, .4), bar, 0)
    for i in range(8):
        T.put("music", pluck(mtof(base[i % 3] + 12), .2, .5, .8, .994), bar, i / 2 + .25 * (i % 2))
    R = m(r, 2)
    for beat, d in ((0, .4), (.75, .2), (1.5, .4), (2.5, .4), (3.25, .2), (3.5, .4)):
        T.put("bass", bass(mtof(R), d * T.beat, .85, 800), bar, beat)
    for b in range(4): T.put("drum", kick(1.0), bar, b)
    for b in (1, 3): T.put("drum", snare(.8), bar, b)
    for i in range(8): T.put("drum", hat(.45 if i % 2 else .3, open_=(i % 2 == 1 and bar % 4 == 3)), bar, i / 2)
    if bar == 0: T.put("drum", crash(.9), bar, 0)
    if bar == 7:
        for i in range(8): T.put("drum", snare(.3 + .08 * i), bar, 2 + i / 4)
fan = [(0,0,"E",5,1),(0,1,"G",5,1),(0,2,"C",6,2),(1,0,"B",5,1),(1,1,"A",5,.5),(1,1.5,"G",5,2.5),
       (2,0,"A",5,1),(2,1,"C",6,1),(2,2,"E",6,1.5),(2,3.5,"D",6,.5),(3,0,"C",6,4),
       (4,0,"E",5,.5),(4,.5,"G",5,.5),(4,1,"C",6,1),(4,2,"D",6,1),(4,3,"E",6,1),(5,0,"D",6,1.5),(5,1.5,"B",5,.5),(5,2,"G",5,2),
       (6,0,"A",5,1),(6,1,"C",6,1),(6,2,"F",6,2),(7,0,"E",6,1),(7,1,"D",6,1),(7,2,"G",5,2)]
for bar, beat, n, o, d in fan:
    T.put("lead", brass(mtof(m(n, o)), d * T.beat * .95, .55), bar, beat)
T.pan = {"music": 0.3, "lead": -0.1}
info["result"] = mixdown(T, "result", {"drum": .5, "bass": .5, "lead": .45, "music": .35, "pad": .3}, {"lead": .25, "music": .25, "pad": .3, "drum": .06}, duck=.3)

import json; print(json.dumps(info))
