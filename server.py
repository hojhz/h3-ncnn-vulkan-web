# -*- coding: utf-8 -*-
"""
h3-webui —— h3-ncnn-vulkan 的本地网页控制台
零依赖：只用 Python 标准库。启动：python server.py
"""
import os
import re
import sys
import io
import json
import time
import uuid
import base64
import threading
import traceback
import subprocess
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

BASE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE, "outputs")
UPLOAD_DIR = os.path.join(BASE, "uploads")
CONFIG_PATH = os.path.join(BASE, "config.json")
PROJECTS_PATH = os.path.join(BASE, "projects.json")
for d in (OUTPUT_DIR, UPLOAD_DIR):
    os.makedirs(d, exist_ok=True)

DEFAULT_CONFIG = {
    "exe": "D:/h3-ncnn-vulkan/h3-ncnn-vulkan.exe",
    "models": "D:/h3-ncnn-vulkan/models/h3",
    "output": OUTPUT_DIR,
    "port": 8751,
    "ram_budget": 0,
    "vram_budget": 0,
    # 抽帧用的 python（系统 python 没 av，借 ComfyUI 的 venv）
    "frame_python": "D:/Comfy-Desktop/ComfyUI-Installs/hojhz/ComfyUI/.venv/Scripts/python.exe",
}

_lock = threading.RLock()
_jobs = {}

# ---------- 导演台：项目 / 分镜 持久化 ----------
_batch_q = []
_batch_active = [False]
_batch_current = {"job": None}


def new_id():
    return uuid.uuid4().hex[:10]


def load_projects():
    if os.path.exists(PROJECTS_PATH):
        try:
            with open(PROJECTS_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
                if isinstance(d, dict) and isinstance(d.get("projects"), list):
                    d.setdefault("active", "")
                    return d
        except Exception:
            pass
    return {"projects": [], "active": ""}


def save_projects(d):
    with open(PROJECTS_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def find_project(d, pid):
    for pr in d["projects"]:
        if pr["id"] == pid:
            return pr
    return None


def find_shot(pr, sid):
    for s in (pr or {}).get("shots", []):
        if s["id"] == sid:
            return s
    return None


def active_project(d):
    pr = find_project(d, d.get("active"))
    return pr or (d["projects"][0] if d["projects"] else None)


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def safe_name(name):
    """只保留文件名，防目录穿越"""
    name = os.path.basename(unquote(name or ""))
    return name if name and name not in (".", "..") else ""


def build_command(p, cfg):
    exe = cfg.get("exe") or ""
    if not exe or not os.path.isfile(exe):
        raise RuntimeError("找不到 h3-ncnn-vulkan.exe，请在「设置」里填正确路径")

    out_name = p.get("output_name") or ("h3_%s" % time.strftime("%Y%m%d_%H%M%S"))
    out_name = re.sub(r'[\\/:*?"<>|]', "_", out_name)
    ext = ".mkv" if p.get("lossless") else ".webm"
    if not out_name.lower().endswith((".webm", ".mkv")):
        out_name += ext
    out_path = os.path.join(cfg.get("output") or OUTPUT_DIR, out_name)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    cmd = [exe]
    mode = p.get("mode", "t2va")
    cmd += ["-t", mode]

    prompt = (p.get("prompt") or "").strip()
    if not prompt:
        raise RuntimeError("提示词不能为空")
    cmd += ["-p", prompt]

    w = int(p.get("width") or 832)
    h = int(p.get("height") or 480)
    for v, label in ((w, "宽"), (h, "高")):
        if v < 32 or v > 4096 or v % 32 != 0:
            raise RuntimeError("%s必须是 32~4096 之间 32 的倍数（当前 %s）" % (label, v))
    cmd += ["-s", "%d,%d" % (w, h)]

    frames = [int(x) for x in (p.get("frames") or "124").split(",") if x.strip()]
    if not frames or any(f < 22 or f > 345 for f in frames):
        raise RuntimeError("帧数需在 22~345 之间，多段用英文逗号分隔")
    for f in frames:
        cmd += ["-f", str(f)]

    cmd += ["-l", str(int(p.get("steps") or 50))]
    cmd += ["-r", str(int(p.get("seed") or 42))]

    models = (p.get("models") or "").strip() or cfg.get("models")
    if models:
        cmd += ["-m", models]

    gpu = p.get("gpu")
    if gpu not in (None, "", "auto"):
        cmd += ["-g", str(int(gpu))]

    rough = int(p.get("rough_mode") or 0)
    if rough:
        cmd += ["--rough-mode", str(rough)]

    pv = int(p.get("vram_budget") or 0)
    pr = int(p.get("ram_budget") or 0)
    if pv:
        cmd += ["--vram-budget", str(pv)]
    if pr:
        cmd += ["--ram-budget", str(pr)]

    for lora in p.get("loras") or []:
        path = lora.get("path") or ""
        if path and os.path.isfile(path):
            cmd += ["--lora", path]
            if lora.get("scale") not in (None, "", 1):
                cmd += ["--lora-scale", str(lora.get("scale"))]

    if mode in ("fl2va", "ref2va"):
        for img in p.get("images") or []:
            img = img or ""
            if img and os.path.isfile(img):
                cmd += ["-i", img]
    if mode == "ref2va":
        rv = p.get("reference_video") or ""
        ra = p.get("reference_audio") or ""
        if rv and os.path.isfile(rv):
            cmd += ["--reference-video", rv]
            if p.get("reference_video_short_edge"):
                cmd += ["--reference-video-short-edge", str(int(p["reference_video_short_edge"]))]
        if ra and os.path.isfile(ra):
            cmd += ["--reference-audio", ra]
        if p.get("reference_short_edge"):
            cmd += ["--reference-short-edge", str(int(p["reference_short_edge"]))]

    cmd += ["-o", out_path]
    return cmd, out_path


def decode_out(raw):
    """exe 在中文 Windows 下输出 GBK；先试 utf-8，失败回退 gbk。"""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("gbk")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


def parse_progress(log):
    """从 h3 日志里解析进度。
    DiT 阶段有 `DiT 3/16 50.89 s` → 精确进度 cur/total；
    之前的阶段（conditioning / modulation bank / DiT load …）只有阶段名，给个粗略阶段序号。"""
    stage, cur, total, last_line = "", 0, 0, ""
    for ln in log:
        last_line = ln
        m = re.search(r"^DiT\s+(\d+)/(\d+)\s+([\d.]+)\s*s", ln)
        if m:
            cur, total = int(m.group(1)), int(m.group(2))
            stage = "DiT 采样"
            continue
        m = re.search(r"^video VAE\s+(\d+)/(\d+)", ln)
        if m:
            stage, cur, total = "VAE 解码", int(m.group(1)), int(m.group(2))
            continue
        if re.match(r"^VAE and media output", ln):
            stage, cur, total = "封装输出", 1, 1
        elif re.match(r"^DiT total", ln):
            stage = "DiT 采样完成"
        elif re.match(r"^loading ", ln):
            stage = "加载 " + ln.split("/", 1)[-1].strip()
        elif re.match(r"^conditioning\b", ln):
            stage = "文本编码"
        elif re.match(r"^modulation bank\b", ln):
            stage = "调制库"
        elif re.match(r"^packed rows", ln):
            stage = "准备采样"
        elif re.match(r"^(prompt|output-path|model|gpu-id|workflow|steps|seed|rough-mode|canvas)\b", ln):
            stage = stage or "初始化"
    # 总阶段权重（粗略）：初始化→文本编码→调制库→加载DiT→采样→VAE→封装
    return {"stage": stage or "启动中", "cur": cur, "total": total, "last": last_line[-80:]}


def job_reader(proc, job):
    def pump(stream):
        """逐行把子进程输出搬进 job['log']。stdout/stderr 各一个线程，
        不再串行读（串行读时 stderr 填满管道会把子进程卡死，日志也要到退出才涌出）。"""
        try:
            for raw in stream:
                if raw:
                    job["log"].append(decode_out(raw).rstrip("\r\n"))
        except Exception:
            pass

    t_out = threading.Thread(target=pump, args=(proc.stdout,), daemon=True)
    t_err = threading.Thread(target=pump, args=(proc.stderr,), daemon=True)
    t_out.start(); t_err.start()
    rc = proc.wait()
    t_out.join(timeout=5); t_err.join(timeout=5)
    job["returncode"] = rc
    job["status"] = "done" if rc == 0 else "error"
    if rc != 0:
        job["log"].append("[进程退出，代码 %d]" % rc)
    job["finished"] = time.time()


def start_job(p, cfg):
    cmd, out_path = build_command(p, cfg)
    jid = uuid.uuid4().hex[:12]
    env = dict(os.environ)
    if cfg.get("weight_tmpdir"):
        env["H3_WEIGHT_TMPDIR"] = cfg["weight_tmpdir"]
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=1,  # 行缓冲：有换行就送到，进度行能实时读到
        env=env,
        creationflags=creation,
        cwd=os.path.dirname(cfg.get("exe") or BASE) or BASE,
    )
    job = {
        "id": jid,
        "status": "running",
        "cmd": cmd,
        "output": out_path,
        "log": [],
        "proc": proc,
        "started": time.time(),
        "finished": None,
        "returncode": None,
    }
    with _lock:
        _jobs[jid] = job
    threading.Thread(target=job_reader, args=(proc, job), daemon=True).start()
    return job


# ---------- 导演台：串行批量队列 ----------
def extract_frame(video, out_png, first=False):
    """用 ComfyUI venv 的 av 抽首/尾帧。成功返回 out_png，失败返回 None（不阻塞主流程）。"""
    cfg = load_config()
    py = (cfg.get("frame_python") or "").strip()
    if not py or not os.path.isfile(py) or not os.path.isfile(video):
        print("[extract_frame] 跳过: py=%r exists=%s video=%r exists=%s" % (
            py, os.path.isfile(py or ""), video, os.path.isfile(video or "")), flush=True)
        return None
    try:
        cmd = [py, os.path.join(BASE, "extract_frame.py"), video, out_png] + (["--first"] if first else [])
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        if r.returncode == 0 and os.path.isfile(out_png):
            return out_png
        print("[extract_frame] 失败 rc=%s stderr=%s" % (r.returncode, r.stderr.decode("utf-8", "replace")[:400]), flush=True)
    except Exception:
        traceback.print_exc()
    return None


def fresh_pid_shot(pid, sid):
    """按项目/分镜 id 从磁盘重新读一份最新快照（给继承逻辑兜底用）。"""
    d = load_projects()
    return d, find_shot(find_project(d, pid), sid)


def batch_worker():
    """从队列取分镜逐个渲染；h3 吃满显存/内存，全程串行。"""
    while True:
        with _lock:
            if not _batch_q:
                _batch_active[0] = False
                item = None
            else:
                _batch_active[0] = True
                item = _batch_q.pop(0)
        if item is None:
            time.sleep(0.5)  # 不在锁里睡，避免饿死 HTTP 线程
            continue
        shot, params = item["shot"], item["params"]
        pid, sid = item["pid"], shot["id"]

        def fresh():
            """从磁盘读最新快照并定位到本镜；所有状态写入都走这里再整体落盘。
            否则 save_projects(load_projects()) 会用磁盘上的旧 queued 覆盖内存里的新状态。"""
            d = load_projects()
            return d, find_shot(find_project(d, pid), sid)

        def persist(st, **extra):
            d, s = fresh()
            if s is not None:
                s.update({"status": st, **extra})
            save_projects(d)

        try:
            persist("running", started=time.time())
            # 继承上一镜尾帧：本镜 fl2va 且开了继承，且没传自己的首图
            if (params.get("mode") == "fl2va" and params.get("inherit_last", True)
                    and not params.get("images")):
                prev = item.get("prev_shot")  # 时间线上紧邻的上一镜（dict 引用，可能已被渲染过）
                prev_lf = (prev or {}).get("last_frame")
                if not prev_lf and prev:  # 入队时的引用可能没拿到新写入的尾帧，再从磁盘读一次
                    _, ps = fresh_pid_shot(pid, prev.get("id"))
                    prev_lf = (ps or {}).get("last_frame")
                if prev_lf and os.path.isfile(prev_lf):
                    params["images"] = [prev_lf]
                    print("[inherit] %s ← %s" % (sid, prev_lf), flush=True)
                else:
                    print("[inherit] %s 跳过：上一镜无尾帧（prev=%s）" % (sid, (prev or {}).get("id")), flush=True)
            job = start_job(params, load_config())
            _batch_current["job"] = job
            # 等这个任务跑完（轮询进程状态）
            while job["status"] == "running":
                time.sleep(1)
            # 出错时把 h3 的关键报错行（最后几行非进度行）写进分镜，卡片上直接能看到原因
            err = None
            if job["status"] != "done":
                tail = [ln for ln in job.get("log", [])[-12:] if not re.match(r"^(DiT \d+/\d+|video VAE \d+/\d+)", ln)]
                err = "\n".join(tail[-4:]) or ("进程退出，代码 %s" % job.get("returncode"))
            persist(job["status"], job_id=job["id"], output=job["output"], finished=time.time(),
                    **({"error": err} if err else {}))
            # 渲染成功 → 抽尾帧，供下一镜当首帧
            if job["status"] == "done" and job.get("output"):
                lf = os.path.join(UPLOAD_DIR, "last_" + sid + ".png")
                got = extract_frame(job["output"], lf)
                if got:
                    d, s = fresh()
                    if s is not None:
                        s["last_frame"] = got
                    shot["last_frame"] = got  # 同步到入队时的旧引用，让队列里后面的镜头能直接读到
                    save_projects(d)
        except Exception as e:
            traceback.print_exc()
            persist("error", error=str(e), finished=time.time())
        finally:
            _batch_current["job"] = None
            with _lock:
                if not _batch_q:
                    _batch_active[0] = False


threading.Thread(target=batch_worker, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    server_version = "h3-webui/1.0"

    def log_message(self, fmt, *args):
        pass  # 日志走前端，不刷控制台

    # ---------- 基础响应 ----------
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def _file(self, path, download=False, ctype_override=None):
        if not os.path.isfile(path):
            return self._send(404, {"error": "文件不存在"})
        ctype = ctype_override or mimetypes.guess_type(path)[0] or "application/octet-stream"
        size = os.path.getsize(path)
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        code = 200
        if rng:
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            if m:
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
                end = min(end, size - 1)
                code = 206
        length = max(0, end - start + 1)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": ("attachment" if download else "inline")
            + '; filename*=UTF-8\'\'%s' % unquote(os.path.basename(path)),
        }
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-cache")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                remain = length
                while remain > 0:
                    chunk = f.read(min(65536, remain))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remain -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- 路由 ----------
    def do_GET(self):
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        cfg = load_config()

        if path in ("/", "/index.html"):
            return self._file(os.path.join(BASE, "index.html"))
        if path == "/app.js":
            return self._file(os.path.join(BASE, "app.js"), ctype_override="application/javascript; charset=utf-8")
        if path == "/style.css":
            return self._file(os.path.join(BASE, "style.css"), ctype_override="text/css; charset=utf-8")
        if path == "/director":
            return self._file(os.path.join(BASE, "director.html"))
        if path == "/director.js":
            return self._file(os.path.join(BASE, "director.js"), ctype_override="application/javascript; charset=utf-8")
        if path == "/director.css":
            return self._file(os.path.join(BASE, "director.css"), ctype_override="text/css; charset=utf-8")

        if path == "/api/config":
            return self._send(200, cfg)

        if path == "/api/projects":
            return self._send(200, load_projects())

        if path == "/api/queue":
            with _lock:
                q = [{
                    "shot_id": it["shot"]["id"],
                    "name": it["shot"].get("name", ""),
                    "params": it["params"].get("output_name", ""),
                } for it in _batch_q]
            cur = _batch_current["job"]
            return self._send(200, {
                "queued": q,
                "running": ({
                    "id": cur["id"], "status": cur["status"],
                    "output": cur["output"],
                    "lines": len(cur["log"]),
                    "progress": parse_progress(cur["log"]),
                } if cur else None),
                "active": _batch_active[0],
            })

        if path == "/api/jobs":
            with _lock:
                items = []
                for j in sorted(_jobs.values(), key=lambda x: x["started"], reverse=True):
                    items.append({
                        "id": j["id"], "status": j["status"],
                        "output": j["output"],
                        "started": j["started"], "finished": j["finished"],
                        "lines": len(j["log"]),
                    })
            return self._send(200, items)

        if path == "/api/log":
            jid = (q.get("id") or [""])[0]
            off = int((q.get("offset") or ["0"])[0])
            with _lock:
                j = _jobs.get(jid)
                if not j:
                    return self._send(404, {"error": "任务不存在"})
                lines = j["log"][off:]
                return self._send(200, {
                    "lines": lines, "offset": off + len(lines),
                    "status": j["status"], "returncode": j["returncode"],
                })

        if path == "/api/outputs":
            files = []
            for name in os.listdir(cfg.get("output") or OUTPUT_DIR):
                fp = os.path.join(cfg.get("output") or OUTPUT_DIR, name)
                if os.path.isfile(fp) and name.lower().endswith((".webm", ".mkv")):
                    files.append({
                        "name": name, "size": os.path.getsize(fp),
                        "mtime": os.path.getmtime(fp),
                    })
            files.sort(key=lambda x: x["mtime"], reverse=True)
            return self._send(200, files)

        if path == "/api/media":
            name = safe_name((q.get("name") or [""])[0])
            fp = os.path.join(cfg.get("output") or OUTPUT_DIR, name)
            return self._file(fp)

        if path == "/api/upload":
            name = safe_name((q.get("name") or [""])[0])
            fp = os.path.join(UPLOAD_DIR, name)
            return self._file(fp)

        if path == "/api/download":
            name = safe_name((q.get("name") or [""])[0])
            fp = os.path.join(cfg.get("output") or OUTPUT_DIR, name)
            return self._file(fp, download=True)

        return self._send(404, {"error": "unknown path " + path})

    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        cfg = load_config()

        try:
            body = self._json_body()
        except Exception as e:
            return self._send(400, {"error": "JSON 解析失败: %s" % e})

        if path == "/api/config":
            for k in ("exe", "models", "output", "weight_tmpdir"):
                if k in body:
                    cfg[k] = str(body[k])
            for k in ("port", "ram_budget", "vram_budget"):
                if k in body:
                    cfg[k] = int(body[k])
            save_config(cfg)
            return self._send(200, cfg)

        if path == "/api/estimate":
            try:
                cmd, _ = build_command(body, cfg)
            except Exception as e:
                return self._send(400, {"error": str(e)})
            cmd.insert(1, "--estimate-memory")
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=60)
                return self._send(200, {"out": decode_out(r.stdout) + decode_out(r.stderr),
                                        "code": r.returncode})
            except Exception as e:
                return self._send(500, {"error": str(e)})

        if path == "/api/generate":
            try:
                job = start_job(body, cfg)
                return self._send(200, {"id": job["id"], "cmd": job["cmd"]})
            except Exception as e:
                return self._send(400, {"error": str(e)})

        if path == "/api/stop":
            jid = body.get("id", "")
            with _lock:
                j = _jobs.get(jid)
            if not j:
                return self._send(404, {"error": "任务不存在"})
            try:
                j["proc"].terminate()
                j["log"].append("[已发送终止信号]")
            except Exception:
                pass
            return self._send(200, {"ok": True})

        if path == "/api/upload":
            name = safe_name(body.get("name"))
            data = body.get("data") or ""
            if not name:
                return self._send(400, {"error": "文件名无效"})
            try:
                raw = base64.b64decode(data.split(",", 1)[-1])
                fp = os.path.join(UPLOAD_DIR, name)
                with open(fp, "wb") as f:
                    f.write(raw)
                return self._send(200, {"path": fp, "size": len(raw)})
            except Exception as e:
                return self._send(500, {"error": str(e)})

        if path == "/api/delete":
            name = safe_name(body.get("name"))
            fp = os.path.join(cfg.get("output") or OUTPUT_DIR, name)
            if os.path.isfile(fp):
                os.remove(fp)
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "文件不存在"})

        # ---------- 导演台 API ----------
        if path == "/api/project/create":
            name = (body.get("name") or "").strip() or "未命名项目"
            d = load_projects()
            pr = {"id": new_id(), "name": name, "shots": [], "created": time.time()}
            d["projects"].append(pr)
            d["active"] = pr["id"]
            save_projects(d)
            return self._send(200, pr)

        if path == "/api/project/activate":
            d = load_projects()
            if find_project(d, body.get("pid")):
                d["active"] = body["pid"]
                save_projects(d)
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "项目不存在"})

        if path == "/api/project/rename":
            d = load_projects()
            pr = find_project(d, body.get("pid"))
            if not pr:
                return self._send(404, {"error": "项目不存在"})
            pr["name"] = (body.get("name") or pr["name"]).strip()
            save_projects(d)
            return self._send(200, {"ok": True})

        if path == "/api/project/delete":
            d = load_projects()
            d["projects"] = [p for p in d["projects"] if p["id"] != body.get("pid")]
            if d["active"] == body.get("pid"):
                d["active"] = d["projects"][0]["id"] if d["projects"] else ""
            save_projects(d)
            return self._send(200, {"ok": True})

        if path == "/api/shot/add":
            d = load_projects()
            pr = find_project(d, body.get("pid"))
            if not pr:
                return self._send(404, {"error": "项目不存在"})
            shot = {
                "id": new_id(),
                "name": (body.get("name") or "新分镜").strip(),
                "prompt": body.get("prompt") or "",
                "params": body.get("params") or {},
                "status": "pending",
                "created": time.time(),
            }
            pr.setdefault("shots", []).append(shot)
            save_projects(d)
            return self._send(200, shot)

        if path == "/api/shot/update":
            d = load_projects()
            pr = find_project(d, body.get("pid"))
            shot = find_shot(pr, body.get("sid"))
            if not shot:
                return self._send(404, {"error": "分镜不存在"})
            for k in ("name", "prompt", "params"):
                if k in body:
                    shot[k] = body[k]
            save_projects(d)
            return self._send(200, shot)

        if path == "/api/shot/delete":
            d = load_projects()
            pr = find_project(d, body.get("pid"))
            if not pr:
                return self._send(404, {"error": "项目不存在"})
            pr["shots"] = [s for s in pr["shots"] if s["id"] != body.get("sid")]
            save_projects(d)
            return self._send(200, {"ok": True})

        if path == "/api/shot/move":
            d = load_projects()
            pr = find_project(d, body.get("pid"))
            if not pr:
                return self._send(404, {"error": "项目不存在"})
            shots = pr["shots"]
            i = next((n for n, s in enumerate(shots) if s["id"] == body.get("sid")), -1)
            j = i + int(body.get("delta", 0))
            if i >= 0 and 0 <= j < len(shots):
                shots[i], shots[j] = shots[j], shots[i]
                save_projects(d)
                return self._send(200, {"ok": True})
            return self._send(200, {"ok": False})

        if path == "/api/batch/render":
            """把当前项目的分镜按顺序入队（只入 pending / 指定列表）。"""
            d = load_projects()
            pr = find_project(d, body.get("pid"))
            if not pr or not pr.get("shots"):
                return self._send(400, {"error": "项目没有分镜"})
            ids = body.get("shot_ids")
            chosen = [s for s in pr["shots"]
                      if (ids is None or s["id"] in ids) and s.get("status") != "done"]
            if not chosen:
                return self._send(400, {"error": "没有可渲染的分镜"})
            cfg = load_config()
            with _lock:
                # 每镜记下时间线上紧邻的上一镜（dict 引用），渲染时再读它的 last_frame，
                # 这样批量入队时后一镜能拿到前一镜刚抽出的尾帧
                shots = pr["shots"]
                for s in chosen:
                    i = next((n for n, x in enumerate(shots) if x is s), -1)
                    prev_shot = shots[i - 1] if i > 0 else None
                    params = dict(s.get("params") or {})
                    params["prompt"] = s["prompt"]
                    params.setdefault("output_name", re.sub(r'[\\\\/:*?"<>|]', "_", s["name"]))
                    _batch_q.append({"shot": s, "params": params, "pid": pr["id"],
                                     "prev_shot": prev_shot})
                _batch_active[0] = True
            for s in chosen:
                s["status"] = "queued"
            save_projects(d)
            return self._send(200, {"queued": len(chosen)})

        if path == "/api/batch/stop":
            with _lock:
                _batch_q.clear()
                cur = _batch_current["job"]
                _batch_active[0] = False
            if cur:
                try:
                    cur["proc"].terminate()
                except Exception:
                    pass
            d = load_projects()
            for pr in d["projects"]:
                for s in pr.get("shots", []):
                    if s.get("status") == "queued":
                        s["status"] = "pending"
            save_projects(d)
            return self._send(200, {"ok": True})

        return self._send(404, {"error": "unknown path " + path})


if __name__ == "__main__":
    cfg = load_config()
    port = int(cfg.get("port") or 8751)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("h3-webui 已启动: http://127.0.0.1:%d" % port)
    print("输出目录: %s" % (cfg.get("output") or OUTPUT_DIR))
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
