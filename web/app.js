"use strict";
const $=q=>document.querySelector(q);
const key=location.hash.slice(1);
const esc=x=>String(x??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const paths={
 lock:"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 15v2",
 unlock:"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0 M12 15v2",
 home:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
 tasks:"M9 5h12M9 12h12M9 19h12M2 5l1 1 2-2M2 12l1 1 2-2M2 19l1 1 2-2",
 queue:"M3 4h18M3 10h12M3 16h7M15 14v7l6-3.5z",
 memory:"M12 6C8 3 5 3 2 4v15c4-1 7-1 10 2 3-3 6-3 10-2V4c-3-1-6-1-10 2v15",
 models:"M4 6h9m4 0h3M4 12h3m4 0h9M4 18h9m4 0h3M13 4h4v4h-4zM7 10h4v4H7zM13 16h4v4h-4z",
 usage:"M4 20V9M10 20V4M16 20v-7M22 20V7",
 discuss:"M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9l-6 4v-4H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM7 9h10M7 13h6",
 math:"M18 7V4H6l7 8-7 8h12v-3",work:"M7 6l-5 6 5 6m10-12 5 6-5 6m-4-15-2 18",
 next:"M9 5l7 7-7 7",refresh:"M20 11a8 8 0 1 0-2 7M20 4v7h-7",
 pause:"M8 5v14M16 5v14",play:"M6 4v16l13-8z",branch:"M6 3v12a3 3 0 1 0 3 3 3 3 0 0 0-3-3m0 0c10 0 12-4 12-6a3 3 0 1 0-3-3 3 3 0 0 0 3 3",
 plus:"M5 12h14M12 5v14",arrow:"M6 18 18 6M7 6h11v11"
};
const icons=(name,n=18)=>`<svg class="icon" width="${n}" height="${n}" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]||paths.tasks}"/></svg>`;
const tile=k=>`<span class="g ${esc(k)}">${icons(k,20)}</span>`;
const pages={home:"项目总览",tasks:"任务记录",queue:"工作队列",memory:"项目记忆",models:"模型路由",usage:"调用统计"};
const roles={discuss:"方案讨论",math:"数学推导",work:"工程执行"};
const kinds={constraint:"硬约束",finding:"研究结论",preference:"偏好",lesson:"失败经验"};
const states={running:"运行中",discussion:"讨论中",approved:"已决策",review:"待核查",done:"已完成",cancelled:"已取消",failed:"失败"};
const verbs={...roles,report:"模型汇报",accept:"验收",decide:"用户决定",cancel:"取消",recover:"恢复"};
const pill=(t,c="")=>`<span class="pill ${esc(c)}">${esc(t)}</span>`;
const badge=s=>pill(states[s]||s,s);
const num=n=>Number(n||0).toLocaleString("zh-CN");
const when=t=>t?.slice(5,16)+" UTC";
function taskTime(t){
 if(t.state!=="running")return when(t.at);
 const seconds=Math.max(0,Math.floor((Date.now()-Date.parse(t.at.replace(" ","T")+"Z"))/1000));
 return "已登记运行 "+Math.floor(seconds/60)+" 分 "+seconds%60+" 秒";
}
const empty=(k,h,p)=>`<div class="empty">${tile(k)}<h3>${esc(h)}</h3><p>${esc(p)}</p></div>`;
const link=(p,t)=>`<button class="link" data-page="${p}">${t} ${icons("next",14)}</button>`;
const head=(title,p,action="")=>`<div class="section heading"><div><h1>${esc(title)}</h1><p>${esc(p)}</p></div>${action}</div>`;
let state=null,page="home",task=null,request=0,locked=false,noticeTimer;
const project=()=>$("#project").value;
function toast(msg){
  clearTimeout(noticeTimer);$("#notice").textContent=msg;$("#notice").hidden=false;
  noticeTimer=setTimeout(()=>$("#notice").hidden=true,5000);
}
const restartHint="点右上角「退出控制台」并确认，再从桌面重新打开 GemPT。只关标签页不会退出后台。";
function oldConsole(s){
 const version=$("#ui-version")?.textContent;
 return !s.project_thread || !s.console_version || !!(version&&version!==s.console_version);
}
async function call(body){
  const res=await fetch("/api",{method:"POST",headers:{"X-GemPT":key,"Content-Type":"application/json"},body:JSON.stringify(body)});
  if(!res.ok){
   const msg=await res.text();
   if(/^unsupported operation$/i.test(msg.trim())){
    const action={snapshot:"读取项目",projects:"读取项目列表",thread_choices:"读取主对话列表",project_thread:"保存主对话设置"}[body.action];
    throw Error("后台不支持"+(action||"此操作")+"。"+restartHint);
   }
   throw Error(res.status===403?"链接已失效，请从本机重新打开控制台":msg);
  }
  return res.json();
}
function nav(){
  $("nav").innerHTML=Object.entries(pages).map(([k,v])=>`<button data-page="${k}" class="${page===k?'active':''}">${icons(k)}${v}${k==="queue"&&state?.queue.length?`<em>${state.queue.length}</em>`:""}</button>`).join("");
  $("#crumb").innerHTML=`GemPT <span>/</span> <b>${pages[page]}</b>`;
}
function routes(){
  return `<div class="modelset">${Object.entries(roles).map(([k,v])=>`<button class="model" data-route="${k}"><div class="modeltop">${tile(k)}<b>${v}</b>${icons("arrow",17)}</div><b class="modelname">${esc(state.models[k])}</b>
    <div class="tags">${pill(state.models[k+"_effort"]||"默认",k)}<small>${state.overrides.includes(k)?"项目指定":k==="work"&&state.meta.access!=="work"?"只读项目 · 禁用":"跟随配置"}</small></div></button>`).join("")}</div>`;
}
function chart(){
  const u=state.usage,max=Math.max(1,...u.trend.map(t=>t.calls));
  return `<section class="card usage"><div class="section"><h2>今日调用</h2>${link("usage","统计")}</div>
  <div class="between"><div class="big">${u.calls}<span> / ${u.limit} 次</span></div><small>还可派发 ${u.remaining} 次</small></div>
  <div class="bars" aria-label="最近七天的调用数">${u.trend.map((t,i)=>{
    const h=t.calls?Math.max(3,Math.round(66*t.calls/max)):0;
    return `<div title="${esc(t.day)} · ${t.calls} 次"><svg viewBox="0 0 24 70" role="img" aria-label="${esc(t.day)} 调用 ${t.calls} 次">
    <rect x="3" y="3" width="18" height="66" rx="5" fill="#ffffff14"/>
    <rect x="3" y="${69-h}" width="18" height="${h}" rx="4" fill="${i===6?'#7ef0cf':'#5db5a1'}"/></svg>
    <small>${i===6?"今天":esc(t.day.slice(5).replace("-","/"))}</small></div>`;
  }).join("")}</div><div class="foot"><small>已记录 Token</small><b>${u.measured?num(u.tokens):"—"}</b></div></section>`;
}
function entries(rows,selected){
  return rows.length?rows.map(t=>`<button data-task="${esc(t.task)}" class="entry ${selected&&state.task===t.task?'selected':''}">
   <div class="grow"><b class="ellipsis">${esc(t.task)}</b><p class="ellipsis">${esc(t.title)}</p><small>${esc(taskTime(t))}${t.activity?` · ${esc(t.activity.label)} · 已结束 ${num(t.activity.commands)} 条命令、${num(t.activity.patches)} 次补丁操作`:""} · ${t.turns} / ${state.rounds} 轮</small></div>${badge(t.state)}${icons("next",15)}</button>`).join(""):empty("tasks","暂无任务","在 Antigravity 中向 Gemini 提出第一项任务。");
}
function note(n,compact=false){
  return `<div class="note"><div class="between"><div class="tags">${pill(kinds[n.kind])}${n.active?"":pill("待确认","pending")}</div><small>${esc(n.at.slice(5,10))}</small></div>
    <p>${esc(compact&&n.body.length>75?n.body.slice(0,75)+"…":n.body)}</p>${compact?"":`<div class="between"><small>${n.task?esc(n.task)+" · #"+n.seq:"本机录入"}</small><div class="actions">${n.active?"":`<button class="primary" data-approve="${n.id}">确认保留</button>`}<button data-delete="${n.id}" class="warn">删除</button></div></div>`}</div>`;
}
const durationLabel=seconds=>seconds%60===0?(seconds/60)+" 分钟":seconds+" 秒";
function limitsEditor(){
 const {limits,base_limits:base,meta}=state;
 const unit=limits.timeout%60===0?60:1;
 const input=(name,label,value,scale=1)=>`<label>${label}<input type="number" name="${name}" value="${value}" required min="1" max="${Math.floor(2147483647/scale)}" step="1"></label>`;
 const save=values=>{
  if(project()!==meta.project||state?.meta.binding!==meta.binding){toast("项目已改变，请重新选择");return}
  change({action:"limits",limits:values,previous:limits});
 };
 modal("派发设置",`<div class="access-target"><h3>${esc(meta.name)}</h3><p>${esc(meta.root)}</p></div>
  <div class="limit-fields">
  ${input("rounds","每个任务最多派发（轮）",limits.rounds)}
  ${input("daily","项目每日上限（次）",limits.daily)}
  ${input("timeout","单次超时（"+(unit===60?"分钟":"秒")+"）",limits.timeout/unit,unit)}
  </div>
  <p>本项目所有分支共用。保存后下次派发生效，已用次数保留。每日按 UTC 计数。</p>
  <p>连续失败 ${state.failure_limit} 次会暂停本项目。核查后可手动恢复。</p>
  <button class="link" id="reset-limits" type="button">恢复配置文件设置 · ${base.rounds} 轮 / ${base.daily} 次 / ${durationLabel(base.timeout)}</button>`,
  data=>save({rounds:Number(data.rounds),daily:Number(data.daily),timeout:Number(data.timeout)*unit}),"保存设置");
 $("#reset-limits").onclick=()=>{$("#edit").close();save(null)};
}
function threadLabel(main){
 if(!main?.mode)return "无法读取";
 if(main?.handoff_seq||Object.values(main?.roles||{}).some(x=>x.handoff_seq))return "已准备交接";
 const label={off:"原有模式",new:"下次开始共用",starting:"创建待确认",roles:"按角色复用",resume:"共用一条"};
 if(main?.mode==="roles"&&Object.values(main.roles).some(s=>s.mode==="starting"))return "按角色 · 创建待确认";
 return label[main.mode]||"无法读取";
}
function threadSummary(main){
 const label=threadLabel(main);
 if(!main||label==="无法读取")return "无法核实对话设置";
 if(main.mode==="off")return "原有模式 · 未启用跨任务复用";
 if(main.mode==="starting")return "创建待确认 · 请先核对上次执行记录";
 if(main.mode==="roles"){
  const slots=Object.values(main.roles||{});
  const count=slots.filter(x=>x.mode==="resume").length;
  return "已保存 · 按角色复用 · 已绑定 "+count+" 个角色"+(label==="按角色复用"?"":" · "+label);
 }
 return "已保存 · "+label+(main.thread_id?" · 尾号 "+main.thread_id.slice(-8):"");
}
function threadReceipt(main,selection){
 if(!main||(main.thread_id||main.mode)!==selection)return "未能确认保存，请刷新核对当前分支的对话设置";
 return selection==="off"?"已保存 · "+threadSummary(main):threadSummary(main);
}
async function threadEditor(){
 if(oldConsole(state)){toast(restartHint);return}
 const {project:id,binding,branch,name}=state.meta,previous=state.project_thread;
 try{
  const choices=await call({action:"thread_choices",project:id,binding});
  if(locked||!state||project()!==id||state.meta.binding!==binding||$("#edit").open)return;
  const labels={};
  for(const [key,x] of Object.entries(choices)){
   labels[key]="接着聊 · "+x.task+" · "+(roles[x.role]||"")+" · "+when(x.at)+" · "+key.slice(-8);
  }
  labels.new="共用一条新对话 · 下次派单时创建";
  labels.roles="按角色复用 · 讨论、推导、编程各一条";
  labels.off="原有模式 · 按任务或临时执行";
  const selected=previous.thread_id||previous.mode;
  const reset=previous.mode==="roles"&&Object.values(previous.roles).some(x=>x.mode==="starting");
  if(reset)labels.roles="重置角色对话 · 下次按需创建";
  if(previous.thread_id&&!labels[previous.thread_id])labels[previous.thread_id]="当前主对话 · "+previous.thread_id.slice(-8);
  modal("项目主对话",`<h3>${esc(name)} · ${esc(branch)}</h3>
   <p>当前为${esc(threadLabel(previous))}。换任务仍可接着聊，每项工作单独验收。</p>
   <label>后续派单<select name="selection" required>
   <option value="" disabled ${previous.mode==="starting"?"selected":""}>请选择后续对话</option>${options(labels,selected)}</select></label>
   <p>选择已有对话或共用一条时，各角色会看到同一段上下文。希望独立评议时选按角色复用。</p>
   <small>仅当前项目绑定和分支生效。不会合并、删除或重命名旧对话。保存不调用模型。</small>`,
   data=>{
    if(state?.meta.binding!==binding||project()!==id)return;
    if(data.selection===selected&&!reset){toast("选项未变 · "+threadSummary(previous));refresh(true);return}
    change({action:"project_thread",selection:data.selection,previous});
   },"保存设置");
 }catch(e){toast(e.message)}
}
function devLabel(d){
 return [d.network?"允许联网":"离线",d.gradle?"Gradle 专用缓存":"Gradle 默认缓存",
   (d.roots?.length??d.extra_count??0)+" 个额外目录"].join(" · ");
}
function devEditor(){
 const {meta,development:previous,gradle_cache}=state;
 modal("开发权限",`<div class="access-target"><h3>${esc(meta.name)} · ${esc(meta.branch)}</h3><p>${esc(meta.root)}</p></div>
  <p>仅影响此绑定后续的工程任务。讨论和推导始终只读。不要给不信任的项目授权。</p>
  <label class="toggle"><input type="checkbox" name="network" ${previous.network?"checked":""}>允许工程命令联网</label>
  <small>可下载依赖，也能向外发送数据。此权限不限制域名，不会自动配置代理。</small>
  <label class="toggle"><input type="checkbox" name="gradle" ${previous.gradle?"checked":""}>使用项目专用 Gradle 缓存</label>
  <small>创建并授权下方目录，设置本轮 GRADLE_USER_HOME。首次使用通常需要联网。关闭后保留缓存。</small>
  <p class="cache-path">${esc(gradle_cache)}</p>
  <label>额外可写目录（可选）<textarea name="roots" rows="3" placeholder="每行一个已有的绝对路径，最多 4 个">${esc(previous.roots.join("\n"))}</textarea></label>
  <small>允许修改或删除所列目录中的文件。建议只选专用目录，避免个人配置、共享缓存和凭据。</small>`,
  data=>{
    if(meta.binding!==state?.meta.binding)return;
    const options={network:data.network==="on",gradle:data.gradle==="on",
      roots:data.roots.split(/\r?\n/).map(s=>s.trim()).filter(Boolean)};
    if(options.network===previous.network&&options.gradle===previous.gradle&&JSON.stringify(options.roots)===JSON.stringify(previous.roots)){
      toast("设置未变");return;
    }
    const apply=()=>{if(meta.binding===state?.meta.binding)change({action:"development",options,previous})};
    const expand=options.network&&!previous.network||options.gradle&&!previous.gradle||options.roots.some(p=>!previous.roots.includes(p));
    if(!expand){apply();return}
    modal("确认新增权限",`<h3>${esc(meta.name)} · ${esc(meta.branch)}</h3><p>${esc(devLabel(options))}</p>
      ${options.network?'<p class="access-queue">联网适用于整个工程任务，命令和构建脚本可能将可读数据发送到外部。</p>':""}
      ${[...(options.gradle?[gradle_cache]:[]),...options.roots].map(x=>`<p class="cache-path">可写 · ${esc(x)}</p>`).join("")}
      <small>保存后持续有效，包括后续启动的队列任务。可在开发权限中取消勾选或移除目录。</small>`,apply,"确认并保存");
  },"保存设置");
}
function androidRows(r){
 if(!r.items)return `<p class="access-queue">未能完成环境检查。${esc(r.hints?.join("、")||"请检查沙箱能否启动 Python")}</p>`;
 const labels={java:"Java 版本",platform:"Android SDK 平台",tools:"构建工具 aapt2",wrapper:"Gradle Wrapper 文件",
   distribution:"Wrapper 对应的本地 Gradle",cache_write:"Gradle 用户目录临时写入",compose:"Compose 缓存",room:"Room 缓存",ksp:"KSP 缓存"};
 const hints={missing:"未找到",unknown:"未确认",no:"不可写",unavailable:"无法运行 Java 检测",not_directory:"并非目录"};
 return Object.entries(r.items).map(([k,v])=>{
  const dir=k.startsWith("dir"),name=dir?"Java 可写 · "+r.folders[Number(k.slice(3))]:labels[k];
  const ok=v==="yes"||/^\d+$/.test(v);
  return `<div class="android-row"><span>${esc(name)}</span>${pill(v==="yes"?(dir||k==="cache_write"?"通过":"已找到"):esc(hints[v]||v),ok?"good":"pending")}</div>`;
 }).join("");
}
function androidReport(result){
 const dialog=$("#edit");
 dialog.innerHTML=`<h2>Android 环境</h2><p>${esc(result.at_utc)} UTC · ${result.mxc?"MXC":"跟随 Codex"} · 离线检查</p>
   ${androidRows(result)}
   <p>检查的是沙箱中找到的 Java。Gradle 实际使用的 JDK 可能不同。缓存命中不代表依赖版本齐全，打包仍需单独验证。</p>
   <div class="actions"><button id="dismiss" class="primary">关闭</button></div>`;
 $("#dismiss").onclick=()=>dialog.close();dialog.showModal();
}
function androidEditor(){
 const {meta,last_android_check:last,last_write_check:prior}=state;
 const target=(last?.folders||prior?.requested_folders||[]).filter(s=>s!==".");
 modal("Android 自检",`<h3>${esc(meta.name)} · ${esc(meta.branch)}</h3>
   <p>在当前沙箱中检查 Java、SDK、Gradle 和常见依赖缓存。用 Java 核对模块目录，并在项目根和已有的 Gradle 用户目录试写和清理临时项。</p>
   <label>模块目录 · 每行一个，最多 6 个<textarea name="folders" rows="4">${esc((target.length?target:["app"]).join("\n"))}</textarea></label>
   <small>根目录自动包含。不运行项目构建脚本，不下载依赖，不调用模型。</small>`,async data=>{
    if(locked||meta.binding!==state?.meta.binding)return;
    locked=true;request++;
    const controls=["#android","#project","#exit","#pause","#refresh"].map($);
    controls.forEach(b=>b.disabled=true);$("#android").textContent="检查中…";
    try{
     const result=await call({action:"android_check",project:meta.project,binding:meta.binding,
                 folders:data.folders.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)});
     state.last_android_check=result;
     androidReport(result);
    }catch(e){toast(e.message)}
    finally{locked=false;controls.forEach(b=>b.disabled=false);render()}
   },"开始自检");
}
const buildLabels={running:"正在本机打包",built:"已生成或更新调试 APK",failed:"构建失败",unchanged:"命令成功，APK 与上次相同",
 unverified:"命令成功，未核实标准调试包",cancelled:"已停止",changed:"项目已变更，结果待核查",timeout:"已超时",
 log_limit:"日志过大，已停止",interrupted:"构建中断",error:"启动或产物核查失败"};
function shareLabel(b){
 if(!b?.shared)return "";
 return b.hub_read?"Hub "+b.hub_read.version+" 已取到 #"+b.id+" 摘要":"#"+b.id+" 已共享 · 等待 Hub 读取";
}
function buildPanel(s){
 const b=s.last_host_build,n=s.last_repo_check;
 const summary=n?Object.values(n.hosts).filter(v=>/^[1-5]\d\d$/.test(v)).length:null;
 return `<section class="build-strip">
 <div><div><b>沙箱联网</b><p>${n?summary+" / 4 个站点有 HTTP 响应 · "+esc(when(n.at_utc)):s.development.network?"已授权，尚未检查仓库连接":"未授权 · 仅影响工程沙箱"}</p></div>
 <div class="actions">${n?'<button class="link" id="repo-last">查看结果</button>':""}<button id="repo" ${s.development.network?"":'disabled title="请先启用工程命令联网"'}>联网检查</button></div></div>
 ${s.windows?`<div><div><b>Windows 本机构建</b><p>${b?esc(buildLabels[b.state]||"待核查")+" · "+esc(when(b.at_utc)):"在沙箱外运行 · 仅调试包 · 每次单独授权"}</p>
 ${b?.shared?`<p class="share-receipt">${esc(shareLabel(b))}</p>`:""}</div>
 <div class="actions"><button id="host-tools" ${b?.state==="running"?"disabled":""}>构建环境</button>${b?'<button class="link" id="build-last">构建记录</button>':""}
 ${b?.state==="running"?'<button class="warn" id="build-cancel">停止构建</button>':'<button id="build">本机构建</button>'}</div></div>`:""}</section>`;
}
function repoReport(n){
 const labels={dns:"域名解析失败",tls:"TLS 失败",timeout:"连接超时",connection:"连接失败"};
 const dialog=$("#edit");
 dialog.innerHTML=`<h2>沙箱联网检查</h2><p>${n.mxc?"MXC":"跟随 Codex"} · ${esc(n.at_utc)} UTC</p>
 ${n.stage==="complete"?Object.entries(n.hosts).map(([k,v])=>`<div class="android-row"><b>${esc(k)}</b>${pill(labels[v]||"HTTP "+v,/^[23]/.test(v)?"good":"pending")}</div>`).join(""):'<p class="access-queue">未收到探针结果，请检查沙箱和 Python 能否启动。无法据此判定断网。</p>'}
 <p>通过 Python 直连站点根路径，未跟随跳转。收到响应不保证 Gradle 代理、具体依赖下载或本机构建可用。</p>
 <div class="actions"><button id="dismiss">关闭</button></div>`;
 $("#dismiss").onclick=()=>dialog.close();dialog.showModal();
}
async function localAction(meta,action,extra={}){
 if(locked||state?.meta.binding!==meta.binding||project()!==meta.project)return;
 locked=true;request++;
 const controls=["#project","#exit","#refresh","#pause"].map($);
 controls.forEach(b=>b.disabled=true);
 if(action==="host_build")toast("请核对 Windows 本机确认框，未确认不会构建");
 if(action==="repo_check")toast("正在沙箱里检查四个仓库站点…");
 try{
  const result=await call({action,project:meta.project,binding:meta.binding,...extra});
  if(action==="repo_check"){state.last_repo_check=result;render();repoReport(result)}
  else toast(action==="host_build"?"已启动一次本机构建，可在总览查看进度":action==="host_cancel"?"已请求停止":extra.share?"已共享 · 请让 Gemini 读取本机构建摘要":"已撤回共享");
 }catch(e){toast(e.message)}
 finally{
  controls.forEach(b=>b.disabled=false);locked=false;
  await refresh(true);
 }
}
async function hostEditor(){
 const {meta}=state;
 if(locked)return;
 locked=true;request++;
 const key={project:meta.project,binding:meta.binding};
 try{
  const r=await call({...key,action:"host_paths"});
  if(project()!==meta.project||state?.meta.binding!==meta.binding)return;
  const labels={jdk:"JDK 根目录",sdk:"Android SDK 根目录",gradle:"Gradle 启动文件"};
  const hints={jdk:"选择 jbr 或 JDK 目录，里面应有 bin 下的 java.exe 和 javac.exe。",sdk:"选择包含 platforms 的目录。留空时优先自动查找。",gradle:"可选。填写可信安装目录中的 bin\\gradle.bat 完整路径，或从列表选择。"};
  const fields=Object.keys(labels).map(k=>{
   const candidates=r.found[k],value=r.saved[k]||(k!=="gradle"?candidates[0]:"")||"";
   const tag=r.saved[k]?"已保存":value?"自动找到":candidates.length?"可选 "+candidates.length+" 项":"待填写";
   return `<label>${labels[k]} · ${tag}<input name="${k}" list="tools-${k}" maxlength="500" autocomplete="off" value="${esc(value)}" placeholder="${k==="gradle"?"留空时使用 Wrapper 或弹窗选择":"留空时自动查找"}"></label>
    <datalist id="tools-${k}">${candidates.map(v=>`<option value="${esc(v)}"></option>`).join("")}</datalist><small>${esc(hints[k])}</small>`;
  }).join("");
  modal("构建环境",`<h3>${esc(meta.name)} · ${esc(meta.branch)}</h3>
   <p>只用于当前项目和分支的 Windows 本机构建。请核对可信路径。不会修改 Windows 环境变量。</p>
   ${fields}
   <p>${r.wrapper?"项目自带 gradlew.bat，优先使用该脚本。":"未找到项目 Wrapper。若 Gradle 留空，构建时会弹窗选择并在确认后记住。"}</p>
   <p id="tool-error" class="warn" role="alert"></p>`,async data=>{
    if(locked||project()!==meta.project||state?.meta.binding!==meta.binding)return;
    const paths=Object.fromEntries(Object.keys(labels).map(k=>[k,String(data[k]||"").trim()]));
    locked=true;request++;
    try{
     await call({...key,action:"save_host_paths",paths,previous:r.saved});
     toast("构建环境已保存。点「本机构建」后核对 Windows 确认框。");
    }catch(e){
     if(project()===meta.project&&state?.meta.binding===meta.binding){
      $("#tool-error").textContent=e.message;$("#edit").showModal();
     }else toast(e.message);
    }finally{locked=false}
   },"保存环境");
 }catch(e){toast(e.message)}
 finally{locked=false}
}
function buildEditor(){
 const {meta}=state;
 modal("本机打包 · 仅本次",`<div class="access-target"><h3>${esc(meta.name)} · ${esc(meta.branch)}</h3><p>${esc(meta.root)}</p></div>
 <p><code>:app:assembleDebug --no-daemon --console=plain</code></p>
 <p class="access-queue">在 Codex 沙箱外运行。项目脚本和插件可以使用你的 Windows 权限读写文件并联网。请先审查源码和本地改动，确认信任此项目。</p>
 <p>首选项目的 gradlew.bat。缺少时使用已保存的 Gradle 或在 Windows 窗口选择。Java、SDK 和 Gradle 路径可在「构建环境」修改。使用独立本机缓存，与沙箱联网开关无关。</p>
 <small>仅生成调试包，不安装。错误摘要默认仅在本机显示。最长 30 分钟，可在总览停止。</small>`,()=>localAction(meta,"host_build"),"继续到 Windows 确认");
}
function buildDetails(){
 const {meta,last_host_build:b}=state;
 const dialog=$("#edit"),a=b.apk;
 dialog.innerHTML=`<h2>${esc(buildLabels[b.state]||"待核查")}</h2>
 <p>${esc(meta.name)} · ${esc(meta.branch)} · #${num(b.id)} · ${esc(b.at_utc)} UTC</p>
 ${b.error_type?`<p>${esc(b.error_type)} · ${esc(b.os_error??"未取得系统错误码")}</p>`:""}
 ${b.exit_code===9009&&/JAVA_HOME|java.*PATH/i.test(b.error_excerpt||"")?'<p class="access-queue">这次启动没有找到 Java。请关闭此窗口，在「构建环境」核对 JDK 根目录后重新构建。</p>':""}
 <p>${esc(b.task)} · 退出码 ${esc(b.exit_code??"—")} · ${esc(b.duration_s??"—")} 秒</p>
 ${a?`<p class="cache-path">${esc(a.path)} · ${num(a.size)} 字节<br>SHA-256 · ${esc(a.sha256)}<br>${a.structure_ok?"含清单及 DEX，未验证签名或运行效果":"未核实清单和 DEX"}</p>`:""}
 ${b.error_excerpt?`<pre>${esc(b.error_excerpt)}</pre><p>${b.shared?esc(shareLabel(b)):"请检查摘要有无隐私信息。共享后 Gemini 可读取并交给 GPT 排查。"}</p>`:""}
 ${b.shared?`<p>${b.hub_read?`读取工具 · ${esc(b.hub_read.tool)} · ${esc(b.hub_read.at_utc)} UTC。仅说明 Hub 取到了摘要，无法确认 Gemini 是否已读或处理。`:"请让 Gemini 用 gempt_hub 的 build_status 查询本项目。若找不到工具，重启该 MCP 服务。关闭此窗口后，总览会自动刷新读取状态。"}</p>
 <small>撤回共享无法清除已读副本。</small>`:""}
 <small>构建记录独立于模型任务，未自动验收。</small>
 <div class="actions">${b.error_excerpt?`<button id="share-build">${b.shared?"撤回共享":"向 Gemini 共享此摘要"}</button>`:""}<button id="dismiss">关闭</button></div>`;
 if(b.error_excerpt)$("#share-build").onclick=()=>{dialog.close();localAction(meta,"host_share",{id:b.id,share:!b.shared})};
 $("#dismiss").onclick=()=>dialog.close();dialog.showModal();
}

function home(){
 const s=state,m=s.meta,writable=m.access==="work";
 return `<div class="heading project-head"><div><div class="title"><h1>${esc(m.name)}</h1>${pill(writable?"可写":"只读",writable?"pending":"good")}
   <span class="pill">${icons("branch",13)}${esc(m.branch)}</span>${s.windows?pill("只读 · "+(s.read_mxc?"MXC":"跟随 Codex"),""):""}${s.windows&&writable?pill("写入 · "+(s.mxc?"MXC":"跟随 Codex"),""):""}${s.paused?pill("已暂停派发","paused"):""}</div><p>${esc(m.root)}</p></div>
   <div class="actions"><button id="threads" ${oldConsole(s)?"disabled":""}>项目主对话</button><button id="limits">派发设置</button><button id="readcheck">只读自检</button>${writable?`<button id="sandbox">${icons("play",14)}写入自检</button>`:""}<button id="access" class="${writable?"":"primary"}" title="修改此项目的执行权限">${icons(writable?"lock":"unlock",16)}${writable?"恢复只读":"设为可写"}</button></div></div>
   <div class="limit-summary"><span>对话 <b>${esc(threadSummary(s.project_thread))}</b></span><span>每个任务 <b>${s.limits.rounds} 轮</b></span><span>每日 <b>${s.limits.daily} 次</b></span><span>单次超时 <b>${durationLabel(s.limits.timeout)}</b></span><span>连续失败 <b>${s.consecutive_failures} / ${s.failure_limit}</b></span></div>
   ${writable&&s.development&&!oldConsole(s)?`<section class="dev-strip"><div><b>工程环境</b><p>${esc(devLabel(s.development))}</p></div>
   <div class="actions">${s.last_android_check?'<button class="link" id="android-last">上次自检结果</button>':""}<button id="dev">开发权限</button><button id="android">Android 自检</button></div></section>`:""}
   ${writable&&s.development&&!oldConsole(s)?buildPanel(s):""}
   ${s.last_read_check?`<p class="check-summary">最近只读自检 · ${esc(s.last_read_check.at_utc)} UTC · ${s.last_read_check.tested_override==="mxc"?"MXC":"跟随 Codex"} · ${s.last_read_check.ok?"通过":"未通过"}</p>`:""}
   ${writable&&s.last_write_check?`<p class="check-summary">最近写入自检 · ${esc(s.last_write_check.at_utc)} UTC · ${s.last_write_check.tested_override==="mxc"?"MXC":"跟随 Codex"} · ${s.last_write_check.ok?"通过":"未通过"} · 已检查 ${s.last_write_check.checks.length} 个目录</p>`:""}
   ${routes()}<div class="grid"><section class="card"><div class="section"><h2>最近任务</h2>${link("tasks","查看全部")}</div><div class="list">${entries(s.tasks.slice(0,6))}</div></section>
   <div>${chart()}<section class="card"><div class="section"><h2>项目记忆</h2>${link("memory","管理")}</div>${s.notes.slice(0,2).map(n=>note(n,true)).join("")||empty("memory","暂无记忆","在这里确认要长期保留的项目经验。")}</section></div></div>`;
}
function event(e){
  const a=e.audit;
  let audit="";
  if(a){
    const details=[a.branch,a.entrypoint,a.transport,a.thread_scope==="project"?"项目主对话":a.thread_scope==="role"?"角色主对话":null,a.sandbox,a.windows_sandbox,a.session_op,a.duration_ms!=null?(a.duration_ms/1000).toFixed(1)+" s":null,a.usage?num(a.usage.total)+" Token":null].filter(Boolean);
    if(a.development)details.push(devLabel(a.development));
    const check=a.sandbox==="read-only"?"只读自检":"写入自检";
    if(a.helper_exit_nonzero)details.push("沙箱设置助手异常退出 · 请核对当前分支的"+check);
    if(a.helper_launch_canceled)details.push("最后一条命令的沙箱设置助手启动已取消 · 请核对本项目的"+check);
    if(a.patch_failed)details.push(a.git_ok&&a.file_count===0?"补丁失败 · Git 未发现文件变化":"有补丁失败 · 请核查最终文件与测试");
    const lines=[a.thread_id?"线程 "+a.thread_id:"",a.turn_id?"轮次 "+a.turn_id:"",
      a.memory_ids?.length?"注入记忆 #"+a.memory_ids.join("、#"):"",
      ...(a.commands||[]).map((c,i)=>"["+i+"] 退出码 "+(c.exit_code??"—")+"  "+c.command+(c.later_patch?"  (之后又有补丁)":"")),
      ...(a.files||[]).map(f=>f.path+"  SHA-256 "+(f.sha256||"未记录"))].filter(Boolean);
    audit=`<p>${esc(details.join(" · "))}</p>${lines.length?`<details><summary>执行证据与会话</summary>${esc("\n"+lines.join("\n"))}</details>`:""}`;
  }
  return `<div class="event"><div class="tags"><b>#${e.seq} ${esc(verbs[e.action]||e.action)}</b>${badge(e.state)}<small>${esc(e.model)} · ${esc(when(e.at))}</small></div><p>${esc(e.note)}</p>${audit}
    ${a?.paged?`<button class="link" data-report="${e.seq}">查看完整报告 · ${num(a.report_chars)} 字符</button>`:""}</div>`;
}
function render(){
 const s=state,u=s.usage;
 nav();$("#pause").disabled=false;$("#pause").innerHTML=s.paused?icons("play",15)+" 恢复派发":icons("pause",15)+" 暂停派发";
 let body="";
 if(page==="home")body=home();
 if(page==="models")body=head("模型路由","项目设置优先于 config.toml。切换后对下一次派发生效。")+routes()+
 `<div class="card"><h2>协作边界</h2><div class="note"><h3>Gemini · 沟通与独立核查</h3><p>独立构思，再让讨论模型从另一角度提案。重大分歧由你决定。</p></div><div class="note"><h3>只读讨论与推导</h3><p>两个角色可以共用模型。是否共用上下文取决于项目主对话设置。讨论不会自动转为执行。</p></div><div class="note"><h3>执行与验收</h3><p>切换模型不会改变项目权限。工程执行需项目允许写入，完成后由 Gemini 核查命令和产物。</p></div></div>`;
 if(page==="tasks")body=head("任务记录","按任务查看提问、决策、报告和执行证据。每项任务最多 "+s.rounds+" 轮。")+
 `<div class="timeline"><div class="card"><div class="filters"><input id="filter" placeholder="搜索任务" aria-label="搜索任务"></div><div class="list scroll" id="rows">${entries(s.tasks,true)}</div></div>
 <div class="card"><div class="section"><h2>${esc(s.task||"任务详情")}</h2></div>${s.timeline.map(event).join("")||"尚无事件"}</div></div>`;
 if(page==="memory")body=head("项目记忆","仅已确认的内容会注入后续任务。独立方案讨论只带入硬约束。",`<button id="add" class="primary">${icons("plus")}新增记忆</button>`)+
 `<div class="card"><div class="filters"><input id="filter" placeholder="搜索文本或来源任务" aria-label="搜索记忆"><select id="kind" aria-label="记忆种类"><option value="">全部类型</option>${options(kinds)}</select></div>
 <div id="rows">${s.notes.map(n=>note(n)).join("")||empty("memory","还没有已保存的记忆","手动添加，或让 Gemini 从指定的任务报告中提出候选。")}</div></div>`;
 if(page==="queue")body=head("工作队列",s.paused?"已暂停派发。运行中的轮次会继续完成。":"每次只启动一个就绪项。由 Gemini 在获准后调用 queue run，恢复排队不会启动模型。")+
 `<div class="card"><div class="section"><h2>等待派发 · ${s.queue.length}</h2>${pill(s.paused?"派发暂停":"允许派发",s.paused?"paused":"good")}</div>${s.queue.map(j=>`<div class="note"><div class="title"><b>#${j.id} ${esc(j.task)}</b>${pill(j.stale?"绑定已失效":j.paused?"暂停":"就绪",j.stale?"bad":j.paused?"paused":"good")}</div><p>${esc(j.summary)}</p><div class="between"><small>${roles[j.role]} · ${esc(j.model)} · ${esc(when(j.at))}</small><div class="actions">${j.stale?"":`<button data-job="${j.id}" data-op="${j.paused?"resume":"pause"}">${j.paused?"恢复":"暂停"}</button>`}<button class="warn" data-job="${j.id}" data-op="cancel">取消</button></div></div></div>`).join("")||empty("queue","队列为空","可告诉 Gemini 将下一项工作加入队列，先不启动。")}</div><div class="card"><h2>正在运行</h2><div class="list">${s.tasks.some(t=>t.state==="running")?entries(s.tasks.filter(t=>t.state==="running")):empty("play","没有运行中的任务","暂停不强制终止进程，也不会回滚文件。")}</div></div>`;
 if(page==="usage")body=head("调用统计",u.day+" · 按 UTC 自然日统计本项目派发，包含失败轮次。",'<button id="limits">派发设置</button>')+
 `<div class="metrics">${[["已派发 / 每日上限",u.calls+" / "+u.limit],["报告了 Token 的轮次",u.measured+" / "+u.calls],["可估算成本的轮次",u.priced+" / "+u.calls]].map(x=>`<div class="card"><p>${x[0]}</p><div class="big">${x[1]}</div></div>`).join("")}</div>
 <div class="grid"><section class="card"><h2>按模型统计</h2><table><thead><tr><th>角色</th><th>模型</th><th>调用</th><th>Token</th></tr></thead><tbody>${u.groups.map(g=>`<tr><td>${esc(roles[g.action]||g.action)}</td><td>${esc(g.model)}</td><td>${g.calls}</td><td>${g.measured?num(g.tokens):"—"}</td></tr>`).join("")}</tbody></table><div class="note"><h3>${u.estimated_usd===null?"未估算费用":"已计价部分约 $"+u.estimated_usd.toFixed(5)}</h3><p>只统计已回报用量。原生会话按本轮增量估算。可在配置中填写参考单价，金额不代表订阅账单或账号剩余额度。</p></div></section>${chart()}</div>`;
 if(s.pause_reason==="failures")body=`<div role="status" class="pause-alert"><strong>已连续失败 ${s.consecutive_failures} 次，本项目已暂停派发</strong><p>在任务记录中核查最近的执行证据。解决问题后，点击右上角「恢复派发」。队列不会自动启动。</p></div>`+body;
 if(oldConsole(s))body=`<div role="alert" class="pause-alert"><strong>控制台页面和后台版本不一致</strong><p>${restartHint}</p></div>`+body;
 $("#content").innerHTML=body;
}

function options(map,selected){
 return Object.entries(map).map(([k,v])=>`<option value="${esc(k)}" ${k===selected?"selected":""}>${esc(v)}</option>`).join("");
}
function filter(){
 const input=$("#filter");if(!input||!state)return;
 const q=input.value.toLowerCase();
 $("#rows").innerHTML=page==="tasks"?entries(state.tasks.filter(t=>(t.task+" "+t.title).toLowerCase().includes(q)),true):
 state.notes.filter(n=>(n.body+" "+n.task).toLowerCase().includes(q)&&(!$("#kind").value||n.kind===$("#kind").value)).map(n=>note(n)).join("")||"<p>没有匹配的记忆。</p>";
}
function modal(title,fields,submit,label="保存"){
 const dialog=$("#edit");
 dialog.innerHTML=`<form><h2>${esc(title)}</h2>${fields}<div class="actions"><button type="button" id="back">返回</button><button class="primary">${esc(label)}</button></div></form>`;
 $("#back").onclick=()=>dialog.close();
 $("#edit form").onsubmit=event=>{
  event.preventDefault();const data=Object.fromEntries(new FormData(event.currentTarget));
  dialog.close();submit(data);
 };
 dialog.showModal();
}
async function readReport(seq){
 const {project:id,binding}=state.meta,selected=state.task;
 try{
  const result=await call({action:"report",project:id,binding,task:selected,report_seq:seq});
  const dialog=$("#edit");
  if(dialog.open||project()!==id||state?.meta.binding!==binding||state.task!==selected||page!=="tasks")return;
  dialog.innerHTML=`<h2>报告 #${seq} · ${num(result.chars)} 字符</h2><pre id="full-report"></pre>
    <div class="actions"><button id="dismiss" class="primary">关闭</button></div>`;
  $("#full-report").textContent=result.text;
  $("#dismiss").onclick=()=>dialog.close();
  dialog.showModal();
 }catch(e){toast(e.message)}
}
function checkSandbox(read=false){
 const current=read?state.read_mxc:state.mxc, kind=read?"只读":"写入";
 const {project:id,binding,name,root}=state.meta;
 const prior=(state.last_write_check?.requested_folders||[]).filter(p=>p!==".").join("\n");
 modal("检查"+kind+"沙箱",`<div class="access-target"><h3>${esc(name)}</h3><p>${esc(root)}</p></div>
  <p>${read?"仅启动固定回显命令，核对只读沙箱能否运行。不会读取项目文件内容、写入项目、调用模型或派单。":"检查根目录和下方指定目录。每处会创建、核对并清理随机临时文件和空文件夹。不会调用模型、修改已有文件或推进任务。"}</p>
  ${state.windows?`<label>Windows 沙箱 · ${esc(state.meta.branch)}
   <select name="mode"><option value="current">保持当前 · ${current?"MXC":"跟随 Codex"}</option>
   ${current?'<option value="default">恢复跟随 Codex，即使自检失败也恢复</option>':'<option value="mxc">全部通过后启用 MXC</option>'}</select></label>
   <small>只影响当前项目绑定和分支的后续 ${read?"math / discuss，仍为只读":"work"}，不修改 Codex 全局设置。MXC 需要兼容的 Windows 11。</small>`:""}
  ${read?"":`<label>可选子目录 · 每行一个，最多 6 个<textarea name="folders" rows="4" placeholder="src&#10;src/tests">${esc(prior)}</textarea></label>
  <small>只填项目内已有的相对路径。留空仅检查根目录。</small>`}`,async data=>{
   const folders=read?[]:data.folders.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
   if(locked||project()!==id||state?.meta.binding!==binding)return;
   locked=true;request++;
   const controls=["#project","#refresh","#pause","#exit","#sandbox","#readcheck","#access"].map($).filter(Boolean);
   controls.forEach(c=>c.disabled=true);
   $(read?"#readcheck":"#sandbox").textContent="检查中…";
   try{
    const result=await call({...(read?{action:"read_check"}:{action:"sandbox_check",folders}),project:id,binding,mode:data.mode||"current"});
    if(state?.meta.binding===binding){
     if(!read&&state.mxc!==result.mxc){state.last_android_check=null;state.last_repo_check=null}
     state[read?"read_mxc":"mxc"]=result.mxc;
     state[read?"last_read_check":"last_write_check"]=read?result.last_read_check:result.last_write_check;
    }
    const stage={connect:"连接原生服务",process:"启动沙箱命令",file:"Python 文件读写与清理"}[result.stage];
    const modeNote=state.windows?`<p>本次测试 · ${result.tested_mxc?"MXC":"跟随 Codex"}<br>后续执行 · ${result.mxc?"MXC":"跟随 Codex"}</p>`:"";
    const message=result.ok?(read?"只读命令已启动并回显正确。未调用模型。":"所列目录的文件读写、创建文件夹和清理均成功。未调用模型。"):
     "未通过 · "+stage+"。请先暂停派单。"+(result.stage==="file"?"命令已启动，请核查下方失败项。":"");
    const details=result.checks?.length?result.checks.map(row=>
     `<p class="probe-row"><b>${esc(row.folder==="."?"根目录":row.folder)}</b> · ${row.ok?"通过":"未通过 · "+esc(row.hints.join("、")||"未取得具体错误码")}</p>`
    ).join(""):result.hints.length?`<p class="access-queue">错误线索 · ${esc(result.hints.join("、"))}</p>`:"";
    const dialog=$("#edit");
    dialog.innerHTML=`<h2>${kind}${result.ok?"自检通过":"自检未通过"}</h2><h3>${esc(name)}</h3>${modeNote}<p>${esc(message)}</p>${details}
      <div class="actions"><button id="dismiss" class="primary">关闭</button></div>`;
    $("#dismiss").onclick=()=>dialog.close();
    dialog.showModal();
   }catch(e){toast(e.message)}
   finally{controls.forEach(c=>c.disabled=false);locked=false;render()}
  },"开始自检");
}
function accessEditor(){
 const {name,project:id,binding,root,branch,access}=state.meta;
 const grant=access==="read-only",target=grant?"work":"read-only";
 const warning=grant
  ?"允许执行模型在这个项目中修改文件、运行测试和实验。确认后不会自动派单。"
  :"停止接收新的工程执行任务。正在运行的任务会继续，已经写入的文件会保留。";
 const waiting=state.queue.filter(item=>!item.stale).length;
 modal(grant?"将项目设为可写？":"将项目恢复为只读？",`
  <div class="access-target"><h3>${esc(name)} · ${esc(id)}</h3><p>${esc(root)}</p><p>当前分支 · ${esc(branch)}</p></div>
  <p>${warning}</p><p class="access-scope">此设置对该项目所有分支持续生效。切换后，请重新核对主对话和沙箱设置，并让 Gemini 重新选择项目。</p>
  ${waiting?`<p class="access-queue">当前有 ${waiting} 项排队任务将失效，需取消后重新入队。</p>`:""}`,()=>{
   if(project()!==id||state?.meta.project!==id||state.meta.binding!==binding){
    toast("项目已改变，请刷新后重新确认");return;
   }
   change({action:"access",access:target});
  },grant?"确认设为可写":"确认恢复只读");
}
function modelEditor(role){
 const m=state.models;
 const presets=[...new Set([...Object.keys(roles).map(k=>m[k]),...state.tasks.map(t=>t.model)].filter(Boolean))];
 modal(roles[role]+" · 模型",`<p>使用当前账号可用的模型 ID。列表来自项目配置及历史，保存时不调用模型验证。排队项若变更模型需重新入队。</p>
 <label for="model">模型 ID</label><input required name="model" id="model" list="choices" maxlength="128" autocomplete="off" value="${esc(m[role])}">
 <datalist id="choices">${presets.map(s=>`<option value="${esc(s)}"></option>`).join("")}</datalist>
 <label for="effort">推理强度</label><input id="effort" name="effort" list="efforts" maxlength="32" placeholder="沿用 CLI 默认" value="${esc(m[role+"_effort"])}">
 <datalist id="efforts"><option value="low"></option><option value="medium"></option><option value="high"></option><option value="xhigh"></option></datalist>
 ${state.overrides.includes(role)?'<button type="button" id="reset" class="link">恢复跟随配置</button>':""}`,
 data=>change({action:"route",role,...data}));
 if($("#reset"))$("#reset").onclick=()=>{$("#edit").close();change({action:"route",role,model:null})};
}
function connected(ok){
 document.body.classList.toggle("off",!ok);
 $("#status").textContent=ok?"本机已连接 · "+new Date().toLocaleTimeString("zh-CN",{hour12:false}):"连接已中断";
}
async function change(data){
 if(locked||!state||state.meta.project!==project())return;
 locked=true;request++;$("#project").disabled=true;$("#refresh").disabled=true;
 try{
  const result=await call({...data,project:project(),binding:state.meta.binding,task:page==="tasks"?task:""});
  if(result.meta.project===project()){
   state=result;render();
   if(data.action==="development")toast("已保存 · "+devLabel(result.development));
   else if(data.action==="project_thread")toast(threadReceipt(result.project_thread,data.selection));
   else toast(data.action==="access"?(result.meta.access==="work"?"已设为可写":"已恢复只读")+"，请让 Gemini 重新选择项目":"已更新本机设置");
  }
 }catch(e){toast(e.message)}
 finally{locked=false;$("#project").disabled=false;$("#refresh").disabled=false}
 if(data.action==="project_thread"||(data.action==="access"&&state?.meta.access!==data.access))await refresh(true);
}
async function refresh(force=false){
 if(locked||!project())return;
 if(!force&&($("#edit").open||document.hidden||$("#filter")?.value||$("#kind")?.value||$("details[open]")))return;
 const tick=++request;
 try{
  const next=await call({action:"snapshot",project:project(),task:page==="tasks"?task:""});
  if(tick!==request||locked||$("#edit").open||next.meta.project!==project())return;
  connected(true);
  if(force||next.tasks.some(t=>t.state==="running")||JSON.stringify(state)!==JSON.stringify(next)){
   const q=force?"":$("#filter")?.value,kind=force?"":$("#kind")?.value;
   const pos=$(".scroll")?.scrollTop;
   state=next;render();
   if(q&&$("#filter"))$("#filter").value=q;
   if(kind&&$("#kind"))$("#kind").value=kind;
   if(q||kind)filter();
   if(pos&&$(".scroll"))$(".scroll").scrollTop=pos;
  }
 }catch(e){
  if(tick!==request)return;connected(false);
  if(force||state){
   state=null;$("#pause").disabled=true;nav();
   $("#content").innerHTML=empty("refresh","无法读取"+pages[page],e.message)+link(page,"重新读取");
  }
 }
}
async function start(){
 try{
  const projects=await call({action:"projects"});
  const prev=project();
  $("#project").innerHTML=options(Object.fromEntries(projects.map(p=>[p.project,p.name])),prev);
  if(project()!==prev){request++;state=null;task=null;$("#pause").disabled=true;$("#content").textContent="正在切换项目…"}
  if(!projects.length){state=null;task=null;$("#pause").disabled=true;nav();
   $("#project").innerHTML='<option value="">暂无项目</option>';connected(true);
   $("#content").innerHTML=empty("home","还没有已登记项目","在 Antigravity 中告诉 Gemini「用 GemPT 接入这个项目」，核对本机确认框后点击刷新。");return;
  }
  await refresh(true);
 }catch(e){connected(false);$("#content").innerHTML=empty("refresh","无法连接控制台",e.message)}
}
$("#project").onchange=()=>{request++;state=null;task=null;$("#content").innerHTML="<p>读取中…</p>";$("#pause").disabled=true;nav();refresh(true)};
$("#refresh").innerHTML=icons("refresh",15)+" 刷新";
$("#refresh").onclick=start;
$("#exit").onclick=()=>{
 if(locked)return;
 modal("退出本机控制台","<p>所有已打开的控制台页面将断开。Gemini 仍可使用 Hub，正在执行的项目任务会继续运行。</p>",async()=>{
  if(locked)return;
  locked=true;request++;
  try{
   await call({action:"exit_console"});
   document.body.innerHTML=empty("home","控制台已退出","可以关闭此标签页。双击桌面快捷方式或在开始菜单搜索 GemPT 可再次打开。");
  }catch(e){locked=false;toast(e.message)}
 },"确认退出");
};
$("#pause").onclick=()=>modal(state.paused?"恢复派发":"暂停派发","<p>此设置作用于当前项目。运行中的轮次会继续完成。恢复会将连续失败次数清零，保留已用额度，不会自动调用模型。</p>",()=>change({action:"dispatch_pause",paused:!state.paused}),"确认");
document.addEventListener("input",e=>{if(["filter","kind"].includes(e.target.id))filter()});
document.addEventListener("click",e=>{
 const b=e.target.closest("button");if(!b||locked)return;
 const d=b.dataset;
 // A failed snapshot clears state. Navigation must still be able to fetch a fresh one.
 if(d.page||d.task){
  page=d.page||"tasks";task=d.task||null;$("#notice").hidden=true;nav();
  if(!project())return start();
  if(!state||page==="tasks")$("#content").textContent="正在读取"+pages[page]+"…";
  else render();
  return refresh(true);
 }
 if(!state)return;
 if(b.id==="repo"){
  const {meta}=state;
  modal("检查沙箱联网",`<h3>${esc(meta.name)} · ${esc(meta.branch)}</h3><p>在工程沙箱中分别向 dl.google.com、repo.maven.apache.org、plugins.gradle.org 和 services.gradle.org 发送 HTTPS HEAD 请求。不携带项目文件，不安装依赖，不调用模型。</p>`,()=>localAction(meta,"repo_check"),"开始检查");return
 }
 if(b.id==="repo-last"){repoReport(state.last_repo_check);return}
 if(b.id==="host-tools"){hostEditor();return}
 if(b.id==="build"){buildEditor();return}
 if(b.id==="build-last"){buildDetails();return}
 if(b.id==="build-cancel"){
  const {meta,last_host_build:a}=state;
  modal("停止本机构建？","<p>已写入的中间文件和缓存会保留。</p>",()=>localAction(meta,"host_cancel",{id:a.id}),"停止构建");return
 }
 if(b.id==="dev"){devEditor();return}
 if(b.id==="android"){androidEditor();return}
 if(b.id==="android-last"){androidReport(state.last_android_check);return}
 if(d.report){readReport(Number(d.report));return}
 if(b.id==="threads"){threadEditor();return}
 if(b.id==="limits"){limitsEditor();return}
 if(b.id==="readcheck"){checkSandbox(true);return}
 if(b.id==="sandbox"){checkSandbox();return}
 if(b.id==="access"){accessEditor();return}
 if(d.route)modelEditor(d.route);
 if(b.id==="add")modal("新建项目记忆",`<p>确认的内容可提供给后续模型。请勿保存密钥、账号或个人敏感信息。</p>
 <label for="newkind">记忆类型</label><select id="newkind" name="kind">${options(kinds,"finding")}</select><label for="body">简短说明</label>
 <textarea id="body" name="body" required maxlength="600" rows="5"></textarea>`,data=>change({action:"add",...data}),"确认保存");
 if(d.approve||d.delete){
  const id=Number(d.approve||d.delete),n=state.notes.find(x=>x.id===id);
  modal(d.approve?"确认用于后续任务":"从项目记忆中删除",`<p>${esc(n.body)}</p><p>不改动历史事件、证据或已有原生会话。</p>`,()=>change({action:d.approve?"approve":"delete",id}),"确认");
 }
 if(d.job){
  const run=()=>change({action:"job",op:d.op,id:Number(d.job)});
  if(d.op==="cancel")modal("取消排队","<p>移除该等待项，保留已有的任务历史。</p>",run,"确认取消");
  else run();
 }
});
nav();start();setInterval(()=>refresh(),5000);
