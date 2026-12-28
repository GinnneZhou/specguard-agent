"""Small localhost demo; real model code runs in the configured sandbox."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import tempfile
import threading
import uuid

from .cli import ALL_METHODS, make_backend, make_config, make_runner, read_config
from .datasets import load_tasks, prepare_demo
from .engine import solve
from .types import Task

HTML = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SpecGuard · 测试与代码修复</title><style>
*{box-sizing:border-box}body{margin:0;color:#152539;background:#f3f6fa;font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{background:#142c46;color:white;padding:27px 5vw}header small{color:#9ccee3;letter-spacing:2px}header h1{font-size:30px;margin:5px 0}header p{color:#c6d3e1;margin:5px 0}
main{max-width:1300px;margin:24px auto;padding:0 25px}.badge{display:inline-block;padding:6px 12px;border-radius:6px;background:#fff2ce;color:#765719;font-weight:600}
.layout{display:grid;grid-template-columns:340px 1fr;gap:22px;margin-top:18px}.card{background:white;border:1px solid #dce4ed;border-radius:12px;padding:23px;margin-bottom:18px;box-shadow:0 4px 14px #12294305}
h2{font-size:18px;margin:0 0 15px}label{display:block;color:#516079;font-size:13px;margin:14px 0 6px}select,input,textarea,button{font:inherit;width:100%;border:1px solid #cad6e3;border-radius:6px;padding:9px;background:white;color:#152539}textarea{resize:vertical;font-size:13px}button{background:#087e8b;border:0;color:white;cursor:pointer;font-weight:600;margin-top:18px;padding:12px}button:disabled{opacity:.5;cursor:wait}.muted{color:#6c7c90;font-size:12px}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.metric{background:#f4f7fb;border-radius:7px;padding:12px}.metric strong{display:block;font-size:21px}.metric span{font-size:12px;color:#5f7083}pre{white-space:pre-wrap;word-break:break-word;background:#13283e;color:#e4eef9;padding:15px;border-radius:8px;font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,monospace}.columns{display:grid;grid-template-columns:1fr 1fr;gap:14px}.tag{font-size:11px;border-radius:4px;background:#d8f0ea;color:#16674e;padding:3px 7px}.reject{background:#fce7e4;color:#984136}.test{border-top:1px solid #e5ebf1;padding:12px 0}.test code{font-size:12px;word-break:break-all}.step{display:inline-block;margin:0 7px 8px 0;padding:7px 10px;border-radius:5px;background:#edf2f7;font-size:12px}#message{margin-top:12px;color:#677b91}#error{color:#a83535}.hidden{display:none}footer{font-size:12px;color:#738197;margin:10px 0 25px}@media(max-width:850px){.layout,.columns{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(2,1fr)}}
</style><header><small>SOFTWARE ENGINEERING · COURSE PROJECT 05</small><h1>SpecGuard</h1><p>从需求到代码，再用可解释的测试反馈完成修复。</p></header>
<main><div id="badge" class="badge">正在读取运行模式…</div><div class="layout"><section><div class="card"><h2>运行一个案例</h2>
<label>演示案例</label><select id="example"><option value="demo/add">01 · 加法函数</option><option value="demo/palindrome">02 · 回文判断</option><option value="custom">自定义 Python 需求（真实模型）</option></select>
<label>需求说明</label><textarea id="prompt" rows="5"></textarea><label>函数名称</label><input id="entry" value="add"><label>公开测试（每行一条）</label><textarea id="tests" rows="3"></textarea>
<label>方法</label><select id="method"><option value="gated">规格审查 + 测试反馈修复</option><option value="gated_v2">去重与逐条规格审查（v2）</option><option value="unfiltered">不审查生成测试</option><option value="feedback">仅公开测试反馈</option><option value="oneshot">一次生成</option></select>
<button id="run">生成并运行</button><div id="message">结果将保存在本地运行目录。</div><div id="error"></div>
</div><div class="card"><h2>怎么看这个演示</h2><p class="muted">公开测试通过只代表满足这些测试，不等于解决了所有输入。最终正确率须在独立的隐藏测试上评估。</p><p class="muted">测试审查只看需求与测试，不看当前候选代码。接受的测试仍可能有错。</p></div></section>
<section><div id="empty" class="card"><h2>完整过程可追溯</h2><p>选择案例运行后，可以查看初始代码、测试接受或拒绝的理由、修复步骤与最终代码。</p><p class="muted">离线回放使用预设响应，只用于验证系统流程，不代表真实模型性能。</p></div><div id="result" class="hidden">
<div class="card"><h2>运行概览</h2><div class="metrics"><div class="metric"><strong id="pub">-</strong><span>公开测试通过</span></div><div class="metric"><strong id="gen">-</strong><span>接受生成测试</span></div><div class="metric"><strong id="calls">-</strong><span>模型调用次数</span></div><div class="metric"><strong id="duration">-</strong><span>端到端时间</span></div></div><p id="status" class="muted"></p><div id="steps"></div></div>
<div class="card"><h2>代码生成与修复</h2><div class="columns"><div><label>初始代码</label><pre id="initial"></pre></div><div><label>最终选择的代码</label><pre id="final"></pre></div></div></div>
<div class="card"><h2>生成测试的审查记录</h2><div id="testlist"></div></div></div></section></div><footer>SpecGuard · 需求理解 / 代码生成 / 自动测试 / 错误修复</footer></main>
<script>
const $=s=>document.getElementById(s);let tasks=[],mode='replay';
function populate(){const task=tasks.find(t=>t.task_id===$('example').value);if(task){$('prompt').value=task.prompt;$('entry').value=task.entry_point;$('tests').value=task.public_tests.join('\n')}else{$('prompt').value='';$('entry').value='solve';$('tests').value=''}const locked=mode==='replay';for(const id of ['prompt','entry','tests'])$(id).disabled=locked;}
fetch('/api/info').then(r=>r.json()).then(d=>{tasks=d.tasks;mode=d.backend;$('badge').textContent=mode==='replay'?'离线回放 · 预设响应 · 非真实模型实验':'真实模型 · '+d.model;$('example').options[2].disabled=mode==='replay';populate()});$('example').onchange=populate;
$('run').onclick=async()=>{$('run').disabled=true;$('error').textContent='';$('message').textContent='正在运行，请稍候…';try{const res=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:$('example').value,prompt:$('prompt').value,entry_point:$('entry').value,public_tests:$('tests').value.split('\n').filter(Boolean),method:$('method').value})});const r=await res.json();if(!res.ok)throw Error(r.error||'运行失败');$('empty').classList.add('hidden');$('result').classList.remove('hidden');$('pub').textContent=r.public_passed+'/'+r.public_total;$('gen').textContent=r.generated_tests.filter(t=>t.accepted).length+'/'+r.generated_tests.length;$('calls').textContent=r.usage.calls;$('duration').textContent=r.duration_s.toFixed(2)+' s';$('status').textContent='状态：'+r.status+' · 结束原因：'+r.stop_reason+(r.is_mock?' · token 为回放模拟计数':'');$('initial').textContent=r.initial_code;$('final').textContent=r.final_code;$('steps').replaceChildren();for(const c of r.candidates){const e=document.createElement('span');e.className='step';e.textContent='候选 '+c.index+' · 公开 '+c.public_passed+'/'+c.public_results.length+' · 生成 '+c.generated_passed+'/'+c.generated_results.length+(c.selected?' · 已选':'');$('steps').append(e)}$('testlist').replaceChildren();for(const t of r.generated_tests){const e=document.createElement('div');e.className='test';const tag=document.createElement('span');tag.className='tag'+(t.accepted?'':' reject');tag.textContent=t.accepted?'接受':'拒绝';const code=document.createElement('code');code.textContent=' '+t.code;const reason=document.createElement('div');reason.className='muted';reason.textContent=t.reason==='public_expected_conflict'?'同一函数调用的期望值与公开样例冲突，未送交模型评审。':t.reason==='repeated_public_example'?'与公开样例相同，跳过重复测试。':(t.review&&t.review.reason)||t.reason;e.append(tag,code,reason);$('testlist').append(e)}if(!r.generated_tests.length)$('testlist').textContent='此方法未生成额外测试。';$('message').textContent='运行完成；轨迹已保存。'}catch(e){$('error').textContent=e.message;$('message').textContent='运行失败。'}finally{$('run').disabled=false}};
</script></html>'''


def serve(args):
    settings = read_config(args.config)
    backend = make_backend(settings, args.backend)
    runner = make_runner(settings, backend.is_mock)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        prepare_demo(temp)
        tasks = load_tasks(Path(temp) / "tasks.jsonl")
    fixtures = {task.task_id: task for task in tasks}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data, content_type="application/json; charset=utf-8"):
            encoded = (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):
            if self.path == "/":
                self.reply(200, HTML, "text/html; charset=utf-8")
            elif self.path == "/api/info":
                self.reply(200, {"backend": args.backend, "model": backend.model,
                                 "tasks": [task.to_dict() for task in tasks]})
            else:
                self.reply(404, {"error": "Not found"})

        def do_POST(self):
            if self.path != "/api/run":
                return self.reply(404, {"error": "Not found"})
            # Reject cross-origin browser posts; server binds only to loopback.
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://127.0.0.1:" + str(args.port), "http://localhost:" + str(args.port)}:
                return self.reply(403, {"error": "Origin not allowed"})
            if not lock.acquire(blocking=False):
                return self.reply(409, {"error": "已有案例正在运行"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768:
                    raise ValueError("Request size must be between 1 and 32768 bytes")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                if data.get("method") not in ALL_METHODS:
                    raise ValueError("Unknown method")
                if data.get("task_id") in fixtures:
                    # Ignore client-supplied code/tests for replay: only own trusted fixtures execute locally.
                    task = fixtures[data["task_id"]]
                elif backend.is_mock:
                    raise ValueError("离线回放仅支持内置案例")
                else:
                    if not isinstance(data.get("entry_point"), str) or not re.fullmatch(r"[A-Za-z_]\w*", data["entry_point"]):
                        raise ValueError("Invalid function name")
                    tests = data.get("public_tests", [])
                    if not isinstance(tests, list) or len(tests) > 8 or any(not isinstance(t, str) for t in tests):
                        raise ValueError("At most eight public test strings are allowed")
                    prompt = data.get("prompt")
                    if not isinstance(prompt, str) or not prompt.strip():
                        raise ValueError("A requirement is required")
                    task = Task("custom/" + uuid.uuid4().hex[:12], prompt, data["entry_point"], tests)
                result = solve(task, make_config(settings, data["method"]), backend, runner)
                name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8] + ".json"
                (output / name).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
                self.reply(200, result)
            except (OSError, ValueError, RuntimeError) as exc:
                self.reply(400, {"error": str(exc)})
            finally:
                lock.release()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("SpecGuard " + args.backend + " demo: http://127.0.0.1:" + str(args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
