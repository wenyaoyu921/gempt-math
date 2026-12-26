// Optional Node unit test for the renderers. No browser, account or network required.
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const nodes={};
const document={
  querySelector(selector){return nodes[selector] ||= {innerHTML:"",value:"",open:false,showModal(){this.open=true}};},
  addEventListener(){}
};
const src=fs.readFileSync(__dirname+"/web/app.js","utf8");
const test=`
state={
  limits:{rounds:50,daily:100,timeout:3600},base_limits:{rounds:50,daily:100,timeout:3600},rounds:50,
  consecutive_failures:0,failure_limit:3,
  meta:{project:"demo",binding:"live",name:"工作区",root:"C:/lab",access:"read-only",branch:"main"},
  models:{math:"new-reason",work:"work-v2",discuss:"idea-v1"},overrides:["math"],
  tasks:[{task:"example",title:"<script>oops</script>",state:"discussion",at:"2026-01-01 01:00:00",turns:1}],
  notes:[{id:1,body:"<script>oops</script>",at:"2026-01-01",kind:"constraint",active:0}],
  queue:[{id:1,task:"example",role:"math",at:"2026-01-01",summary:"<script>oops</script>"}],
  task:"example",timeline:[{seq:2,action:"report",state:"discussion",note:"<script>oops</script>",
    audit:{paged:true,report_chars:28000,patch_failed:true,helper_launch_canceled:true,git_ok:true,file_count:0,commands:[{command:"<script>bad</script>",exit_code:0}],files:[]}}],
  usage:{day:"2026-01-01",limit:10,calls:1,remaining:9,priced:0,measured:0,tokens:0,estimated_usd:null,
    groups:[{model:"idea-v1",action:"discuss",calls:1,measured:0}],trend:[{calls:1,day:"2026-01-01"}]}
};
for(const [key,part] of Object.entries({home:"工作区",tasks:"执行证据",usage:"未估算费用",models:"new-reason",queue:"就绪",memory:"待确认"})){
  page=key;render();
  const view=$("#content").innerHTML;
  assert.ok(view.includes(part),key);
  if(key==="tasks"){
    assert.ok(view.includes('data-report="2"'));
    assert.ok(view.includes("补丁失败 · Git 未发现文件变化"));
    assert.ok(view.includes("沙箱设置助手启动已取消"));
  }
  assert.ok(!view.includes("<script>"),key);
}
page="home";render();
assert.ok($("#content").innerHTML.includes("设为可写"));
assert.ok($("#content").innerHTML.includes("派发设置"));
assert.ok($("#content").innerHTML.includes("项目主对话"));
assert.equal(threadLabel({mode:"roles",roles:{}}),"按角色复用");
assert.equal(threadLabel({mode:"resume"}),"共用一条");
assert.ok($("#content").innerHTML.includes("60 分钟"));
limitsEditor();
assert.ok($("#edit").innerHTML.includes('name="timeout" value="60"'));
state.pause_reason="failures";state.consecutive_failures=3;state.paused=true;render();
assert.ok($("#content").innerHTML.includes("已连续失败 3 次"));
assert.ok($("#pause").innerHTML.includes("恢复派发"));
state.paused=false;state.pause_reason=null;state.consecutive_failures=0;render();
assert.ok(!$("#content").innerHTML.includes("写入自检"));
assert.ok($("#content").innerHTML.includes("只读自检"));
state.windows=true;
checkSandbox(true);
assert.ok(!$("#edit").innerHTML.includes('name="folders"'));
assert.ok($("#edit").innerHTML.includes('value="mxc"'));
assert.ok($("#edit").innerHTML.includes("仍为只读"));
state.read_mxc=true;
state.last_read_check={ok:true,at_utc:"2026-01-01",tested_override:"mxc"};
render();
assert.ok($("#content").innerHTML.includes("最近只读自检"));
checkSandbox(true);
assert.ok($("#edit").innerHTML.includes('value="default"'));
state.windows=false;
state.meta.root="C:/研究/<script>bad</script>";
accessEditor();
assert.ok($("#edit").innerHTML.includes("确认设为可写"));
assert.ok($("#edit").innerHTML.includes("1 项排队任务将失效"));
assert.ok($("#edit").innerHTML.includes("C:/研究/&lt;script&gt;"));
assert.ok(!$("#edit").innerHTML.includes("<script>"));
state.meta.access="work";
state.last_write_check={at_utc:"2026-01-01 10:00:00",ok:true,tested_override:"mxc",
   requested_folders:[".","src","test&code"],checks:[{folder:".",ok:true}]};
render();
assert.ok($("#content").innerHTML.includes("最近写入自检"));
assert.ok($("#content").innerHTML.includes("恢复只读"));
assert.ok($("#content").innerHTML.includes("写入自检"));
checkSandbox();
assert.ok($("#edit").innerHTML.includes('name="folders"'));
assert.ok($("#edit").innerHTML.includes("test&amp;code"));
assert.ok(!$("#edit").innerHTML.includes('name="mode"'));
state.windows=true;
checkSandbox();
assert.ok($("#edit").innerHTML.includes('value="mxc"'));
state.mxc=true;
checkSandbox();
assert.ok($("#edit").innerHTML.includes('value="default"'));
assert.ok($("#edit").innerHTML.includes("开始自检"));
assert.ok(!$("#edit").innerHTML.includes("<script>"));
accessEditor();
assert.ok($("#edit").innerHTML.includes("确认恢复只读"));
modelEditor("math");
assert.ok($("#edit").innerHTML.includes("恢复跟随配置"));
state.tasks=[];state.notes=[];state.queue=[];state.timeline=[];state.usage.trend=[];
for(const key of Object.keys(pages)){page=key;render();assert.ok($("#content").innerHTML.length>50)}
`;
vm.runInNewContext(src.split("nav();start();setInterval")[0]+test,{document,location:{hash:"#example"},assert});
console.log("All six renderers, access and model editors, empty states and escaping OK.");
