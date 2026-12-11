#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
seu-lecture-notes — 把东南大学课堂回放变成能复习的东西

一条链跑完：登录 → 抓课次 → 下载录像 → 抽音频 → 语音转写
→ 提取"老师口头说的考点" → 生成考点版/细节版/题册（后两者由模型写）。

    python3 seu.py doctor                     # 检查环境
    python3 seu.py login                      # 打开浏览器登录一次
    python3 seu.py courses                    # 这学期上了哪些课
    python3 seu.py lectures 机械原理           # 抓某门课的所有课次
    python3 seu.py run 机械原理 --shards 2 --threads 5
    python3 seu.py hotwords 机械原理           # 用课件 OCR 生成热词表
    python3 seu.py digest 机械原理             # 提取考点句
    python3 seu.py status --write             # 看到哪了 / 写状态文件
    python3 seu.py render 考点版.md --pdf      # md → docx + pdf

数据放在 ~/SEU课堂/<课程名>/ 下。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave

VERSION = "1.0.0"

BASE = "https://cvs.seu.edu.cn/jy-application-resourcemanage"
APP = "https://cvs.seu.edu.cn/jy-application-resourcemanage-ui/"
REFERER = APP
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")

ROOT = os.path.expanduser(os.environ.get("SEU_ROOT", "~/SEU课堂"))
COOKIE_FILE = os.path.join(ROOT, ".cookies.txt")
PROFILE_DIR = os.path.join(ROOT, ".chrome-profile")


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + str(msg), flush=True)


def die(msg, code=1):
    print("\n错误：" + msg, file=sys.stderr)
    sys.exit(code)


def ensure_dir(p):
    os.makedirs(p, exist_ok=True)
    return p


def slug(name):
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "未命名课程"


# --------------------------------------------------------------------------
# 平台接口
# --------------------------------------------------------------------------
class AuthError(Exception):
    pass


def load_cookie():
    if not os.path.exists(COOKIE_FILE):
        die("还没有登录。先运行：python3 seu.py login")
    ck = open(COOKIE_FILE, encoding="utf-8").read().strip()
    if not ck:
        die("cookie 文件是空的，重新运行：python3 seu.py login")
    return ck


def api(path, cookie=None, timeout=40):
    cookie = cookie or load_cookie()
    url = path if path.startswith("http") else BASE + path
    req = urllib.request.Request(url, headers={
        "Cookie": cookie,
        "Accept": "application/json, text/plain, */*",
        "User-Agent": UA,
        "Referer": REFERER,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise AuthError("登录已过期（HTTP %d）" % e.code)
        raise
    try:
        j = json.loads(body)
    except Exception:
        raise RuntimeError("接口返回的不是 JSON：%s" % body[:200])
    if j.get("code") not in (None, 0, "0", 200, "200"):
        msg = str(j.get("message") or "")
        if "未登录" in msg or "过期" in msg:
            raise AuthError(msg)
        raise RuntimeError("接口报错：%s" % msg)
    return j


API_CURRICULUM = ("/v1/myself/curriculum?acteId={acte}"
                  "&courBeginTime={begin}%2000%3A00%3A00"
                  "&courEndTime={end}%2000%3A00%3A00"
                  "&page.pageIndex=1&page.pageSize=1000")


def term_range(acte):
    now = time.localtime()
    if acte == 36:
        return "%d-02-01" % (now.tm_year - 1), "%d-09-01" % now.tm_year
    return "%d-08-01" % now.tm_year, "%d-02-01" % (now.tm_year + 1)


def get_curriculum(acte=37):
    b, e = term_range(acte)
    j = api(API_CURRICULUM.format(acte=acte, begin=b, end=e))
    return (j.get("data") or {}).get("records") or []


def get_lectures(tecl_id):
    j = api("/v1/subject_vod_list_new?page.pageIndex=1&page.pageSize=1000&teclIds=%s" % tecl_id)
    recs = (j.get("data") or {}).get("records") or []
    recs.sort(key=lambda r: str(r.get("courBeginTime") or ""))
    return recs


def get_vod(course_id):
    return api("/v1/course_vod_urls_new?courseId=%s" % course_id)


def get_ppt(course_id):
    return api("/v1/course/ai/ppt?courseId=%s" % course_id)


def pick_best_view(vod_json):
    views = ((vod_json or {}).get("data") or {}).get("courseVodViewList") or []
    views = [v for v in views if v.get("url")]
    if not views:
        return None
    return max(views, key=lambda v: (v.get("vodTime") or 0, -(v.get("viewNum") or 9)))


# --------------------------------------------------------------------------
# 登录（Chrome + CDP）
# --------------------------------------------------------------------------
def chrome_binary():
    cands = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    for c in cands:
        if os.path.exists(c):
            return c
    for name in ("google-chrome", "chromium", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def cdp_targets(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json" % port, timeout=3) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def cdp_connect(port):
    import websocket
    targets = cdp_targets(port) or []
    page = None
    for t in targets:
        if t.get("type") == "page":
            page = t
            if "cvs.seu.edu.cn" in (t.get("url") or ""):
                break
    if not page:
        return None
    return websocket.create_connection(page["webSocketDebuggerUrl"], timeout=20)


def cdp_send(ws, method, params=None, ident=[0]):
    ident[0] += 1
    mid = ident[0]
    ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == mid:
            return msg.get("result") or msg.get("error")


def cmd_login(args):
    chrome = chrome_binary()
    if not chrome:
        die("找不到 Chrome/Edge。先装一个，或用 cookie 命令手动给 cookie。")

    port = args.port
    ensure_dir(ROOT)
    if cdp_targets(port) is None:
        log("启动浏览器（独立配置目录，不影响平时的 Chrome）…")
        subprocess.Popen([
            chrome, "--remote-debugging-port=%d" % port,
            "--user-data-dir=%s" % PROFILE_DIR,
            "--no-first-run", "--no-default-browser-check",
            "--new-window", APP,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            time.sleep(1)
            if cdp_targets(port) is not None:
                break
        else:
            die("浏览器没起来，换个 --port 试试。")

    log("在打开的窗口里登录（统一认证）")
    log("登录后一定要点进课程平台首页，看到「首页/课程直播/课程点播/我的课表」才算成功")
    log("我会自动检测，成功后存 cookie，最多等 %d 分钟…" % args.wait)

    ws = None
    deadline = time.time() + args.wait * 60
    last_note = 0
    while time.time() < deadline:
        time.sleep(3)
        if ws is None:
            ws = cdp_connect(port)
            if ws is None:
                continue
        try:
            probe = cdp_send(ws, "Runtime.evaluate", {
                "expression": ("fetch('%s/v1/myself/curriculum?acteId=37&page.pageIndex=1&page.pageSize=1',"
                               "{credentials:'include'}).then(r=>r.status).catch(()=>0)" % BASE),
                "awaitPromise": True, "returnByValue": True,
            })
            status = ((probe or {}).get("result") or {}).get("value")
        except Exception:
            ws = None
            continue
        if status == 200:
            time.sleep(2)
            ck = cdp_send(ws, "Network.getAllCookies", {})
            pairs = [c["name"] + "=" + c["value"] for c in ((ck or {}).get("cookies") or [])
                     if "seu.edu.cn" in (c.get("domain") or "")]
            if not pairs:
                log("接口通了但没拿到 cookie，稍等再试…")
                continue
            with open(COOKIE_FILE, "w", encoding="utf-8") as f:
                f.write("; ".join(pairs))
            os.chmod(COOKIE_FILE, 0o600)
            log("登录成功，cookie 已保存（%d 条）" % len(pairs))
            log("可以直接关掉这个浏览器窗口了")
            return
        elif time.time() - last_note > 30:
            last_note = time.time()
            log("还没检测到登录态（当前返回 %s），继续等…" % status)

    die("等待超时。再跑一次 login，或确认登录后进到了课程平台首页。")


def cmd_cookie(args):
    ensure_dir(ROOT)
    print("把浏览器里 cvs.seu.edu.cn 的 Cookie 整串粘进来，回车结束：")
    ck = sys.stdin.readline().strip()
    if not ck:
        die("没读到内容")
    with open(COOKIE_FILE, "w", encoding="utf-8") as f:
        f.write(ck)
    os.chmod(COOKIE_FILE, 0o600)
    log("已保存，测试一下：")
    cmd_courses(argparse.Namespace(acte=37, json=False))


# --------------------------------------------------------------------------
# 课表 / 课次
# --------------------------------------------------------------------------
def find_course(keyword, acte=37):
    records = get_curriculum(acte)
    if not records:
        die("课表是空的。可能学期不对（试 --acte 36），或登录态没建立。")
    hits = {}
    for r in records:
        name = r.get("subjName") or r.get("teclName") or ""
        if keyword and keyword not in name:
            continue
        hits[(name, r.get("teclId"))] = hits.get((name, r.get("teclId")), 0) + 1
    if not hits:
        print("课表里没有匹配「%s」的课。你这学期有：" % keyword)
        for r in records:
            print("  %s" % (r.get("subjName") or ""))
        die("换个关键词（课表里是课程全名）")
    (name, tid), _ = max(hits.items(), key=lambda kv: kv[1])
    return name, tid


def cmd_courses(args):
    records = get_curriculum(args.acte)
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return
    stat = {}
    for r in records:
        key = (r.get("subjName") or r.get("teclName") or "?", r.get("teclId"))
        s = stat.setdefault(key, {"n": 0, "rooms": set(), "first": "9", "last": ""})
        s["n"] += 1
        if r.get("clroName"):
            s["rooms"].add(r["clroName"])
        t = str(r.get("courBeginTime") or "")
        s["first"] = min(s["first"], t)
        s["last"] = max(s["last"], t)
    print("本学期共 %d 节，%d 门课：\n" % (len(records), len(stat)))
    print("%-34s %-8s %6s  %-12s %s" % ("课程", "teclId", "节数", "首次", "教室"))
    for (name, tid), s in sorted(stat.items(), key=lambda kv: kv[1]["first"]):
        print("%-34s %-8s %6d  %-12s %s" % (
            name[:32], tid, s["n"], s["first"][:10], "/".join(sorted(s["rooms"]))[:20]))


def cmd_lectures(args):
    if str(args.course).isdigit():
        tid = str(args.course)
        name = args.name or ("课程" + tid)
    else:
        name, tid = find_course(args.course, args.acte)
    recs = get_lectures(tid)
    if not recs:
        die("这门课没有回放记录（老师没录，或者还没上传）。")

    d = ensure_dir(os.path.join(ROOT, slug(name)))
    data = ensure_dir(os.path.join(d, "data"))
    json.dump({"teclId": tid, "subjName": name, "data": {"records": recs}},
              open(os.path.join(data, "_list.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("%s（teclId=%s）：%d 节\n" % (name, tid, len(recs)))

    ok = miss = 0
    for i, r in enumerate(recs, 1):
        cid = r["id"]
        try:
            vod = get_vod(cid)
            ppt = get_ppt(cid)
        except AuthError as e:
            die("登录态失效：%s\n重新跑 python3 seu.py login" % e)
        json.dump({"vod": vod, "ppt": ppt},
                  open(os.path.join(data, "%s.json" % cid), "w", encoding="utf-8"), ensure_ascii=False)
        nv = len(((vod or {}).get("data") or {}).get("courseVodViewList") or [])
        nsl = len(((ppt or {}).get("data") or {}).get("docList") or [])
        ok += 1 if nv else 0
        miss += 0 if nv else 1
        print("  %2d/%d  %s  %s  机位=%d 课件=%d" % (
            i, len(recs), str(r.get("courBeginTime"))[:16], cid, nv, nsl), flush=True)
    print("\n有录像 %d 节，无录像 %d 节 → %s" % (ok, miss, data))


# --------------------------------------------------------------------------
# 转写流水线
# --------------------------------------------------------------------------
def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        p = shutil.which("ffmpeg")
        if p:
            return p
        raise RuntimeError("没有 ffmpeg。pip install imageio-ffmpeg 即可（自带二进制）。")


def download(url, dest, timeout=1800):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    got = 0
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        while True:
            buf = r.read(1 << 20)
            if not buf:
                break
            f.write(buf)
            got += len(buf)
    return got



def mean_volume(path, ff):
    """测平均音量（dB）。低于 -45 基本就是麦克风没收到人声。"""
    try:
        r = subprocess.run([ff, "-i", path, "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=120)
        for line in r.stderr.splitlines():
            if "mean_volume" in line:
                return float(line.split("mean_volume:")[1].split("dB")[0])
    except Exception:
        pass
    return None


def wav_to_float(path):
    import numpy as np
    w = wave.open(path)
    n = w.getnframes()
    sr = w.getframerate()
    raw = w.readframes(n)
    w.close()
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data, n / float(sr)


def _watchdog(tag, t0, dur, hard_min=90):
    """解码卡死保护：卡住时打印堆栈并强杀，避免整片无声地卡几个小时。

    课堂录音偶发在 VAD 上病态卡顿（CPU 满载但不出结果）。
    hard_min 分钟后仍未结束 → dump 堆栈 → 直接自杀，让上层转到下一节。
    """
    import threading, traceback, faulthandler

    stop = threading.Event()

    def loop():
        while not stop.wait(60):
            el = time.time() - t0
            log(tag + " 还在转写中…已用 %.0f 分钟（音频 %.0f 分钟）" % (el / 60, dur / 60))
            if el > hard_min * 60:
                log(tag + " 转写卡死超过 %d 分钟，打印堆栈并放弃这一节" % hard_min)
                faulthandler.dump_traceback()
                os._exit(7)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return stop


def cmd_run(args):
    if str(args.course).isdigit():
        tid = str(args.course)
        name = args.name or ("课程" + tid)
    else:
        name, tid = find_course(args.course, args.acte)
    d = os.path.join(ROOT, slug(name))
    data_dir = os.path.join(d, "data")
    list_file = os.path.join(data_dir, "_list.json")
    if not os.path.exists(list_file):
        die("还没抓课次，先跑：python3 seu.py lectures %s" % args.course)
    meta = json.load(open(list_file, encoding="utf-8"))["data"]["records"]
    meta.sort(key=lambda r: str(r.get("courBeginTime") or ""))

    out_dir = ensure_dir(os.path.join(d, "out"))
    work = ensure_dir(os.path.join(d, "work%d" % args.shard))
    hot_file = os.path.join(d, "hot.txt")
    hot = open(hot_file, encoding="utf-8").read().strip() if os.path.exists(hot_file) else ""

    os.environ.setdefault("HF_HOME", os.path.join(ROOT, ".hf"))
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

    mine = [m for i, m in enumerate(meta) if i % args.shards == args.shard - 1]
    todo = [m for m in mine if not os.path.exists(os.path.join(out_dir, "%s.json" % m["id"]))]
    log("分片 %d/%d：本片 %d 节，待转 %d 节" % (args.shard, args.shards, len(mine), len(todo)))
    if not todo:
        log("本片已全部完成")
        return

    from faster_whisper import WhisperModel
    log("加载模型 %s（首次会自动下载）…" % args.model)
    model = WhisperModel(args.model, device=args.device, compute_type=args.compute,
                         cpu_threads=args.threads, download_root=os.environ["HF_HOME"])

    prompt = args.prompt or ("以下是东南大学%s课程的课堂录音，涉及专业术语。" % name)
    try:
        ff = ffmpeg_exe()
    except RuntimeError as e:
        die(str(e))

    for n, m in enumerate(todo, 1):
        cid = m["id"]
        tag = "[%d/%d] %s %s" % (n, len(todo), str(m.get("courBeginTime"))[:16], cid)
        mp4 = os.path.join(work, "%s.mp4" % cid)
        wav = os.path.join(work, "%s.wav" % cid)
        # 上一次崩溃留下的 mp4 一律删掉；wav 保留复用（省掉一次 700MB 下载 + 转码）
        if os.path.exists(mp4):
            os.remove(mp4)
        if args.fresh_audio and os.path.exists(wav):
            os.remove(wav)
        ok = False
        try:
            j = json.load(open(os.path.join(data_dir, "%s.json" % cid), encoding="utf-8"))
            v = pick_best_view(j.get("vod"))
            if not v:
                log(tag + " 没有可下载的录像，跳过")
                continue
            if os.path.exists(wav) and os.path.getsize(wav) > 1_000_000:
                log(tag + " 复用上次抽好的音频（%d MB）" % (os.path.getsize(wav) // 1_000_000))
            else:
                size = 0
                for attempt in (1, 2):
                    try:
                        size = download(v["url"], mp4)
                    except Exception as e:
                        log(tag + " 下载出错 %s" % e)
                    if size > 20_000_000:
                        break
                    log(tag + " 下载重试 %d（%d MB）" % (attempt, size // 1_000_000))
                if size < 20_000_000:
                    log(tag + " 下载失败，跳过")
                    continue
                log(tag + " 下载 %d MB，抽音频…" % (size // 1_000_000))
                subprocess.run([ff, "-y", "-loglevel", "error", "-i", mp4, "-vn",
                                "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav],
                               check=True)
                os.remove(mp4)
            if not os.path.exists(wav) or os.path.getsize(wav) < 1_000_000:
                log(tag + " 音频异常，跳过")
                continue
            lvl = mean_volume(wav, ff)
            if lvl is not None and lvl < args.silence_db:
                log(tag + " 几乎没人声（平均 %.1f dB），这节跳过——别浪费转写时间" % lvl)
                continue
            audio, dur = wav_to_float(wav)
            t0 = time.time()
            stop = _watchdog(tag, t0, dur)
            try:
                segs, _ = model.transcribe(
                    audio, language=args.language, beam_size=args.beam, vad_filter=True,
                    vad_parameters=dict(min_silence_duration_ms=args.vad_silence_ms),
                    hotwords=hot, condition_on_previous_text=False, initial_prompt=prompt)
                segs = list(segs)
            finally:
                stop.set()
            el = time.time() - t0
            log(tag + " 解码完成，用时 %.0f 秒（%.1f× 实时）" % (el, dur / max(el, 1)))
            rows = [{"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
                    for s in segs]
            slides = ((j.get("ppt") or {}).get("data") or {}).get("docList") or []
            srows = [{"t": round(x.get("imageSeekTime") or 0, 1),
                      "url": x.get("imageUrl"),
                      "text": (x.get("ocrText") or "").strip()} for x in slides]
            out = {"courseId": cid, "begin": str(m.get("courBeginTime")),
                   "end": str(m.get("courEndTime")), "room": m.get("clroName"),
                   "dur": round(dur, 1), "segments": rows, "slides": srows}
            tmp = os.path.join(out_dir, "%s.json.tmp" % cid)
            json.dump(out, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
            os.replace(tmp, os.path.join(out_dir, "%s.json" % cid))
            with open(os.path.join(out_dir, "%s.txt" % cid), "w", encoding="utf-8") as f:
                for r in rows:
                    f.write("[%7.1f] %s\n" % (r["start"], r["text"]))
            os.remove(wav)
            ok = True
            el = max(1, time.time() - t0)
            log(tag + " 完成 %.0f 分钟，%d 段，用时 %d 秒（%.1f× 实时）" % (
                dur / 60, len(rows), el, dur / el))
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log(tag + " 出错：%r" % (e,))
        finally:
            if not ok:
                for f in (mp4, wav):
                    if os.path.exists(f):
                        try:
                            os.remove(f)
                        except OSError:
                            pass
    log("本片完成")


# --------------------------------------------------------------------------
# 进度状态（接力用）
# --------------------------------------------------------------------------
def scan_state():
    """从磁盘推导每门课的进度，不依赖任何记忆。"""
    rows = []
    if not os.path.isdir(ROOT):
        return rows
    for name in sorted(os.listdir(ROOT)):
        d = os.path.join(ROOT, name)
        lf = os.path.join(d, "data", "_list.json")
        if not os.path.isfile(lf):
            continue
        try:
            meta = json.load(open(lf, encoding="utf-8"))["data"]["records"]
        except Exception:
            continue
        out = os.path.join(d, "out")
        done = 0
        latest = 0.0
        segs = 0
        for m in meta:
            p = os.path.join(out, "%s.json" % m["id"])
            if not os.path.exists(p):
                continue
            done += 1
            latest = max(latest, os.path.getmtime(p))
            try:
                segs += len(json.load(open(p, encoding="utf-8")).get("segments") or [])
            except Exception:
                pass
        rows.append({
            "course": name,
            "total": len(meta),
            "done": done,
            "left": len(meta) - done,
            "segs": segs,
            "latest": time.strftime("%Y-%m-%d %H:%M", time.localtime(latest)) if latest else "-",
            "hotwords": os.path.exists(os.path.join(d, "hot.txt")),
        })
    return rows


def cmd_status(args):
    rows = scan_state()
    if not rows:
        print("还没有抓过任何课程。先跑：python3 seu.py login && python3 seu.py lectures <课程>")
        return
    print("数据目录：%s\n" % ROOT)
    print("%-26s %6s %6s %6s %8s  %s" % ("课程", "录像", "已转写", "待转", "句子数", "最近更新"))
    print("-" * 76)
    for r in rows:
        mark = "✅" if r["left"] == 0 else ""
        print("%-26s %6d %6d %6d %8d  %s %s" % (
            r["course"], r["total"], r["done"], r["left"], r["segs"], r["latest"], mark))
    todo = [r for r in rows if r["left"]]
    if todo:
        print("\n接着跑（已完成的节会跳过）：")
        for r in todo:
            print("  python3 seu.py run %s --shards 2 --threads 5" % r["course"])
    else:
        print("\n全部课程都已转写完成。")

    if args.write:
        path = os.path.join(ROOT, "STATE.md")
        lines = ["# 课堂录播处理状态", "",
                 "> 本文件由 `python3 seu.py status --write` 自动生成，不要手改。",
                 "> 状态完全从磁盘推导：`data/` 有课次、`out/` 有转写即算完成。", "",
                 "生成时间：%s" % time.strftime("%Y-%m-%d %H:%M"), "",
                 "| 课程 | 录像节数 | 已转写 | 待转写 | 句子数 | 最近更新 |",
                 "|---|---|---|---|---|---|"]
        for r in rows:
            lines.append("| %s | %d | %d | %d | %d | %s |" % (
                r["course"], r["total"], r["done"], r["left"], r["segs"], r["latest"]))
        lines += ["", "## 期末续跑的规矩", "",
                  "1. 先跑 `status`，只补 `待转写` 不为 0 的课，已转写的一节都不会重跑。",
                  "2. 新录像不会丢：重新 `lectures` 会补进新节次，已有转写按 `id` 保留。",
                  "3. 交付物**只改不建**：考点总表/讲义/题册三个固定文件，新内容并入原文，"
                  "不新建 `v2`、`最终版`、`补充` 之类的文件。",
                  "4. 无声课记一笔在课程目录的 `NOTES.md` 里，别反复重试。"]
        open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print("\n状态已写入 %s" % path)


# --------------------------------------------------------------------------
# 热词表
# --------------------------------------------------------------------------
def cmd_hotwords(args):
    name, tid = find_course(args.course, args.acte)
    d = os.path.join(ROOT, slug(name))
    data_dir = os.path.join(d, "data")
    if not os.path.isdir(data_dir):
        die("先跑 lectures")
    from collections import Counter
    cnt = Counter()
    for fn in os.listdir(data_dir):
        if not fn.endswith(".json") or fn == "_list.json":
            continue
        j = json.load(open(os.path.join(data_dir, fn), encoding="utf-8"))
        for x in ((j.get("ppt") or {}).get("data") or {}).get("docList") or []:
            for term in re.findall(r"[\u4e00-\u9fa5]{2,8}", x.get("ocrText") or ""):
                cnt[term] += 1
    words = [w for w, c in cnt.most_common(400) if c >= 3]
    out = os.path.join(d, "hot.txt")
    open(out, "w", encoding="utf-8").write("，".join(words[:300]))
    log("热词表已写入 %s（%d 个候选词）" % (out, min(len(words), 300)))
    print("、".join(words[:40]) + " …")


# --------------------------------------------------------------------------
# 考点提取
# --------------------------------------------------------------------------
SIG = (r"(考试|期末|期中|考点|重点|必考|不考|要考|考不考|会考|例题|这道题|注意|易错|"
       r"记住|背|掌握|了解|理解|作业|大题|计算题|证明|画图|简答|选择|填空|判断|分数|"
       r"评分|占.{0,3}分)")
STRONG = (r"(不考|必考|要考|会考|考核|期末考试|期中考试|大题|第一题|题型|分值|开卷|闭卷|"
          r"原题|押题|重点|考点)")


def cmd_digest(args):
    name, tid = find_course(args.course, args.acte)
    d = os.path.join(ROOT, slug(name))
    out_dir = os.path.join(d, "out")
    if not os.path.isdir(out_dir):
        die("还没转写，先跑 run")
    rx = re.compile(STRONG if args.strong else SIG)
    files = sorted(f for f in os.listdir(out_dir) if f.endswith(".json"))
    dig_path = os.path.join(d, "考点线索.txt")
    idx_path = os.path.join(d, "考点线索_索引.txt")
    total = 0
    with open(dig_path, "w", encoding="utf-8") as dig, open(idx_path, "w", encoding="utf-8") as idx:
        for fn in files:
            j = json.load(open(os.path.join(out_dir, fn), encoding="utf-8"))
            segs = j["segments"]
            hits = []
            last = -99
            for i, s in enumerate(segs):
                if not rx.search(s["text"]):
                    continue
                if s["start"] - last <= args.gap:
                    continue
                last = s["start"]
                ctx = " ".join(x["text"] for x in segs[max(0, i - 1):i + 2])
                hits.append((s["start"], ctx))
            if not hits:
                continue
            total += len(hits)
            dig.write("\n\n### %s | %s | %d 分钟 | %d 段 | 课件 %d 张 | 命中 %d\n" % (
                str(j.get("begin"))[:16], fn[:-5], j["dur"] / 60, len(segs),
                len(j["slides"]), len(hits)))
            for t, c in hits[:args.max]:
                dig.write("[%02d:%02d] %s\n" % (int(t // 60), int(t % 60), c))
            idx.write("%s %s dur=%.0fmin segs=%d slides=%d hits=%d\n" % (
                str(j.get("begin"))[:16], fn[:-5], j["dur"] / 60, len(segs),
                len(j["slides"]), len(hits)))
    log("考点线索 %d 条 → %s" % (total, dig_path))
    print(open(idx_path, encoding="utf-8").read())


# --------------------------------------------------------------------------
# md → docx / pdf
# --------------------------------------------------------------------------
def cmd_render(args):
    if not shutil.which("pandoc"):
        die("需要 pandoc：macOS 用 brew install pandoc")
    for src in args.files:
        if not os.path.exists(src):
            log("跳过（不存在）：%s" % src)
            continue
        stem = os.path.splitext(src)[0]
        subprocess.run(["pandoc", src, "-f", "markdown", "-t", "docx",
                        "--toc", "--toc-depth=2", "-o", stem + ".docx"], check=True)
        log("→ %s.docx" % stem)
        if not args.pdf:
            continue
        html = os.path.join(os.path.dirname(os.path.abspath(src)) or ".", ".render.html")
        subprocess.run(["pandoc", src, "-f", "markdown", "-t", "html5", "-s",
                        "--metadata", "charset=utf-8",
                        "--css", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              "templates", "render.css"),
                        "-o", html], check=True)
        chrome = chrome_binary()
        if not chrome:
            log("没有 Chrome，跳过 PDF")
            continue
        subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
                        "--user-data-dir=%s" % os.path.join(ROOT, ".chrome-render"),
                        "--no-pdf-header-footer",
                        "--print-to-pdf=%s" % (stem + ".pdf"),
                        "file://" + os.path.abspath(html)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(html):
            os.remove(html)
        log("→ %s.pdf" % stem)


# --------------------------------------------------------------------------
# 体检
# --------------------------------------------------------------------------
def cmd_doctor(args):
    print("seu-lecture-notes v%s\n" % VERSION)
    rows = []

    def chk(label, fn, hint=""):
        try:
            rows.append((True, label, str(fn() or "OK"), hint))
        except Exception as e:
            rows.append((False, label, str(e)[:70], hint))

    def need(cond, msg):
        if not cond:
            raise RuntimeError(msg)
        return True

    chk("Python", lambda: sys.version.split()[0])
    chk("Chrome/Edge", lambda: chrome_binary() or need(False, "没找到"), "登录与打印 PDF 要用")
    chk("ffmpeg", ffmpeg_exe, "pip install imageio-ffmpeg")
    chk("pandoc", lambda: subprocess.run(["pandoc", "--version"], capture_output=True,
                                         text=True).stdout.splitlines()[0], "brew install pandoc")
    chk("faster-whisper", lambda: need(bool(__import__("faster_whisper")), ""),
        "pip install faster-whisper")
    chk("websocket", lambda: need(bool(__import__("websocket")), ""), "pip install websocket-client")
    chk("numpy", lambda: __import__("numpy").__version__)
    chk("凭据", lambda: ("已保存（%d 字节）" % os.path.getsize(COOKIE_FILE))
        if os.path.exists(COOKIE_FILE) else need(False, "还没登录"))
    chk("数据目录", lambda: ROOT if os.path.isdir(ROOT) else need(False, "登录时自动创建"))

    for good, label, val, hint in rows:
        print(" %s %-14s %s%s" % ("✅" if good else "❌", label, val,
                                  ("   ← " + hint) if (not good and hint) else ""))
    bad = [r for r in rows if not r[0]]
    print()
    if bad:
        print("有 %d 项没准备好，按提示装一下。" % len(bad))
        if any(r[1] == "凭据" for r in bad):
            print("然后运行：python3 seu.py login")
    else:
        print("一切就绪。下一步：python3 seu.py courses")


def main():
    p = argparse.ArgumentParser(prog="seu", description="东南大学课程回放 → 考点/讲义/题册")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="检查环境")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("login", help="打开浏览器登录一次，保存 cookie")
    s.add_argument("--port", type=int, default=9229)
    s.add_argument("--wait", type=int, default=10, help="最多等几分钟（默认 10）")
    s.set_defaults(fn=cmd_login)

    s = sub.add_parser("cookie", help="手动粘贴 cookie")
    s.set_defaults(fn=cmd_cookie)

    s = sub.add_parser("courses", help="列出本学期课表")
    s.add_argument("--acte", type=int, default=37, help="37=当前学期 36=上一学期")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_courses)

    s = sub.add_parser("lectures", help="抓某门课的所有课次（含课件 OCR）")
    s.add_argument("course", help="课程名关键词，或直接给 teclId")
    s.add_argument("--name", help="配合 teclId 用时给课程起个名字")
    s.add_argument("--acte", type=int, default=37)
    s.set_defaults(fn=cmd_lectures)

    s = sub.add_parser("run", help="下载 + 转写（可多进程分片）")
    s.add_argument("course")
    s.add_argument("--name", help="配合 teclId 用时给课程起个名字")
    s.add_argument("--acte", type=int, default=37)
    s.add_argument("--shard", type=int, default=1)
    s.add_argument("--shards", type=int, default=1)
    s.add_argument("--threads", type=int, default=4)
    s.add_argument("--model", default="small", help="small 快 / medium 准 / large-v3 最准但慢")
    s.add_argument("--device", default="cpu", help="cpu 或 cuda")
    s.add_argument("--compute", default="int8", help="int8 / float16 / float32")
    s.add_argument("--language", default="zh")
    s.add_argument("--silence-db", type=float, default=-45.0,
                   help="平均音量低于这个值就当没录到人声，直接跳过（默认 -45）")
    s.add_argument("--prompt", default="")
    s.add_argument("--beam", type=int, default=5,
                   help="beam size；1 最快。课堂录音用 1 通常够（默认 5）")
    s.add_argument("--vad-silence-ms", type=int, default=400,
                   help="VAD 判定停顿的毫秒数；调大（如 2000）可显著加速低密度课堂录音并防卡死（默认 400）")
    s.add_argument("--fresh-audio", action="store_true",
                   help="强制重新下载抽音频（默认复用 work 目录里已抽好的 wav）")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("status", help="看每门课转到哪了（接力用）")
    s.add_argument("--write", action="store_true", help="同时写一份 STATE.md 到数据目录")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("hotwords", help="用课件文字生成专业词表，提升转写准确率")
    s.add_argument("course")
    s.add_argument("--acte", type=int, default=37)
    s.set_defaults(fn=cmd_hotwords)

    s = sub.add_parser("digest", help="提取老师说过的考点句")
    s.add_argument("course")
    s.add_argument("--acte", type=int, default=37)
    s.add_argument("--strong", action="store_true", help="只要强信号（不考/必考/大题/分值…）")
    s.add_argument("--gap", type=int, default=25, help="多少秒内算同一句")
    s.add_argument("--max", type=int, default=40, help="每节最多输出几条")
    s.set_defaults(fn=cmd_digest)

    s = sub.add_parser("render", help="md → docx / pdf")
    s.add_argument("files", nargs="+")
    s.add_argument("--pdf", action="store_true", help="同时生成 PDF")
    s.set_defaults(fn=cmd_render)

    args = p.parse_args()
    try:
        args.fn(args)
    except AuthError as e:
        die("%s\n重新登录：python3 seu.py login" % e)
    except KeyboardInterrupt:
        print("\n已中断（已完成的课次不会重跑）")
        sys.exit(130)


if __name__ == "__main__":
    main()
