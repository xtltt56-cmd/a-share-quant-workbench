"use strict";
const $ = id => document.getElementById(id);
const productName = document.title;
const icons={
  watchlist:'<path d="m12 3 2.7 5.5 6.1.9-4.4 4.3 1 6-5.4-2.8-5.4 2.8 1-6L3.2 9.4l6.1-.9z"/>',
  overview:'<path d="M4 13h6V4H4zM14 20h6V11h-6zM4 20h6v-3H4zM14 7h6V4h-6z"/>',
  daily:'<path d="M5 3v4M19 3v4M3 9h18M5 5h14a2 2 0 0 1 2 2v13H3V7a2 2 0 0 1 2-2Z"/><path d="m7 15 3-3 2 2 4-4 2 2"/>',
  monitor:'<path d="M3 12h4l2-5 4 10 2-5h6"/><path d="M4 4h16v16H4z"/>',
  holdings:'<path d="M4 8h16v11H4zM8 8V5h8v3M4 12h16"/><path d="M10 12v2h4v-2"/>',
  models:'<path d="M7 7h10v10H7zM9 2v5M15 2v5M9 17v5M15 17v5M2 9h5M17 9h5M2 15h5M17 15h5"/><path d="m10 13 2-2 2 2"/>',
  agent:'<path d="M5 5h14v11H9l-4 4zM8 9h8M8 12h5"/>',
  system:'<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2.8 2.8-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6v.2h-4V21a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9A1.7 1.7 0 0 0 3 14H2.8v-4H3a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9L4.2 7 7 4.2l.1.1a1.7 1.7 0 0 0 1.9.3A1.7 1.7 0 0 0 10 3V2.8h4V3a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1L19.8 7l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1h.2v4H21a1.7 1.7 0 0 0-1.6 1Z"/>',
  collapse:'<path d="m14 6-6 6 6 6"/>',density:'<path d="M4 6h16M4 12h16M4 18h16"/>',
  theme:'<path d="M21 12.7A8 8 0 1 1 11.3 3 6.2 6.2 0 0 0 21 12.7Z"/>',
  refresh:'<path d="M20 6v5h-5M4 18v-5h5"/><path d="M6.1 9a7 7 0 0 1 11.5-2.6L20 9M4 15l2.4 2.6A7 7 0 0 0 17.9 15"/>',
  search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
  folder:'<path d="M3 6h7l2 2h9v11H3z"/>',close:'<path d="m6 6 12 12M18 6 6 18"/>'
};
document.querySelectorAll('[data-icon]').forEach(el=>{const path=icons[el.dataset.icon];if(path)el.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+path+'</svg>';});
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const present = v => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
const number = (v, digits=2) => present(v) ? Number(v).toLocaleString("zh-CN",{minimumFractionDigits:digits,maximumFractionDigits:digits}) : "暂无";
const labels = {GOOD:"良好",DEGRADED:"降级",FAILED:"失败",STALE:"过期",FRESH:"最新",OFFLINE:"离线",UNKNOWN:"未知",UNAVAILABLE:"暂不可用",REPLAY:"回放",READY:"就绪",WATCH:"观察",WAIT:"等待",OVERHEATED:"过热",RISK:"风险",STALE_DATA:"数据过期",BLOCKED:"暂不操作",OPEN:"交易时段",CLOSED:"已收盘",NON_TRADING:"非交易日",PRE_MARKET:"盘前",LUNCH_BREAK:"午间休市",MARKET_CLOSED:"市场已收盘",MARKET_NOT_OPEN:"尚未开盘",MARKET_LUNCH_BREAK:"午间休市",historical:"历史数据",paper:"纸面数据",fixture:"测试数据",NO_RELIABLE_GUIDANCE:"暂无可靠指导价",INSUFFICIENT_HISTORY:"历史数据不足 252 个交易日",UNSUPPORTED_SECURITY_RULES:"证券交易规则不受支持",PRICE_PLAN_MISSING:"尚未生成冻结价格计划",PLAN_OR_QUOTE_INVALID:"计划已过期或行情时间无效",INVALIDATION_NOT_BELOW_ENTRY:"失效价不低于入场下限",ENTRY_RANGE_INVERTED:"入场区间倒置",ENTRY_ABOVE_MAXIMUM:"入场上限超过最高可接受价",PRICE_BOUNDARIES_INCONSISTENT:"价格边界不一致",RISK_DISTANCE_TOO_HIGH:"风险距离过高",RISK_DISTANCE_TOO_LOW:"风险距离过低",ProviderRequestError:"数据源请求失败",ProviderConfigurationError:"数据源未配置",OFFLINE_MODE:"离线模式",BUY_CANDIDATE:"候选买入",ADD_CANDIDATE:"候选加仓",HOLD:"持有观察",REDUCE:"减仓观察",EXIT:"退出观察",INSUFFICIENT_DATA:"数据不足",NO_CALLER_PROVIDED_CONTEXT:"尚未提供可核验的行情上下文",NO_LIVE_MARKET_VALIDATION:"尚未完成实时行情核验",FORECAST_RECORDS_PRESENT:"已有预测记录",RANKING_CANDIDATES_PRESENT:"已有日选排名",NO_FORECAST_RECORDS:"暂无预测记录",PUBLIC_DATA_SOURCE:"公开数据源",UPDATE_FAILED:"更新失败"};
Object.assign(labels,{RESEARCH_REFERENCE:"研究参考区间",IN_ENTRY_ZONE:"位于参考区间",BELOW_ENTRY:"低于参考区间",ABOVE_ENTRY:"高于参考区间",ABOVE_MAXIMUM:"超过最高可接受价",INVALIDATED:"计划已失效",NO_ACTIVE_SOURCE:"暂无活动数据源",CACHED:"缓存数据",STOPPED:"已停止",ENTRY_ZONE:"位于参考区间",WATCH_ONLY:"仅供观察"});
Object.assign(labels,{CONDITIONS_MET:"条件已满足，待人工复核",WAIT_FOR_PRICE:"等待价格",PRICE_TOO_HIGH:"价格过高",RISK_ALERT:"风险提示",T_PLUS_ONE_BLOCKED:"受 T+1 限制",REDUCE_WATCH:"减仓观察",HOLD_WATCH:"持有观察",DATA_QUALITY_NOT_GOOD:"行情质量未达到良好",PRICE_BELOW_INVALIDATION:"价格低于失效价",PRICE_ABOVE_MAXIMUM:"价格超过最高可接受价",IN_ENTRY_RANGE:"价格位于参考区间",WAIT_FOR_ENTRY_RANGE:"等待价格进入参考区间"});
Object.assign(labels,{RESEARCH_ONLY:"仅供研究参考",NO_QUOTE_AVAILABLE:"暂无可用行情",NO_VALID_PRICE_PLAN:"暂无有效价格计划",MANUAL_EXECUTION_REQUIRED:"仅限人工执行"});
Object.assign(labels,{CLEAR:"未发现标题级重大风险",REVIEW:"需要人工核查",NOT_CHECKED:"尚未检查",WAITING:"等待首次检查",CACHE_REJECTED:"缓存校验失败",PARTIAL:"部分完成",NOT_CONFIGURED:"尚未配置",PUBLIC_EVENT_RISK:"公告事件风险",PUBLIC_RISK_PROVIDER_FAILED:"公告风险服务异常",PUBLIC_RISK_NOT_CHECKED:"尚未完成该股票的公告检查",DELISTING_RISK:"退市风险",OTHER_RISK_WARNING:"其他风险警示",REGULATORY_INVESTIGATION:"监管立案",TRADING_SUSPENSION:"停牌风险",BANKRUPTCY_RISK:"破产或重整风险",REGULATORY_ACTION:"监管措施",LITIGATION_RISK:"重大诉讼或仲裁",OWNERSHIP_RISK:"股权或减持风险",DEBT_RISK:"债务风险",IMPAIRMENT_RISK:"资产减值风险",EARNINGS_RISK:"业绩风险",MARKET_ABNORMALITY:"交易异常风险",AUDIT_RISK:"审计风险",CNINFO_REQUEST_FAILED:"巨潮请求失败",CNINFO_SYMBOL_NOT_FOUND:"巨潮未识别证券代码"});
const zh = v => labels[v] || (v ? String(v).replace("AKShare / Sina","AKShare / 新浪").replace("AKShare / Eastmoney","AKShare / 东方财富").replace("AKShare / Tencent","AKShare / 腾讯") : "暂无");
Object.assign(labels,{PUBLIC_RISK_EXPIRED:"公告检查超过有效期",PUBLIC_RISK_FUTURE_TIMESTAMP:"公告检查时间异常",PUBLIC_RISK_REFRESH_FAILED:"公告刷新失败，旧检查不能作为通过依据",CALENDAR_UNAVAILABLE:"缺少对应年份的正式交易日历",RUNNING:"正在刷新",SUCCESS:"已完成",RETRY_EXHAUSTED:"已达到重试上限",NOT_RUN:"尚未执行",NEEDS_ATTENTION:"需要核查",OPTIONAL:"可选连接",NOT_ENABLED:"未启用",NO_VALIDATED_REALTIME_QUOTE:"暂无通过核验的实时行情",NOT_IN_CURRENT_CANDIDATES:"不在当前日选范围",OK:"正常",PERMISSION_DENIED:"文件权限不足"});
Object.assign(labels,{DAILY_INPUT_STALE:"日线输入未达到应完成交易日",DAILY_INPUT_FUTURE:"日线输入晚于当前已完成交易日",DAILY_UPDATE_FAILED:"日线更新未成功完成",PRICE_PLAN_NOT_APPLICABLE:"价格计划不在当前适用日",baostock:"BaoStock 日线数据"});
Object.assign(labels,{PENDING:"等待后台补齐",RECOVERED:"已恢复完整批次",STALE_DAILY_INPUT:"该股票日线尚未补齐至目标交易日",PUBLIC_RISK_CLEARANCE_REQUIRED:"既往风险需以解除证据人工核验",CHECKPOINT_REJECTED:"任务检查点校验失败",CHECKPOINT_WRITE_FAILED:"任务检查点无法保存",FUTURE_DATA:"输入日期异常",MISSING:"缺少数据"});
Object.assign(labels,{CHECKED:"标题及类别已核验",FOREIGN_LISTING_INACTIVE:"证券已移出当前名录",
  FOREIGN_ANNOUNCEMENT_UNVERIFIED:"公告尚未完整核验",FOREIGN_ANNOUNCEMENT_REVIEW:"公告需要人工复核"});
const riskZh = v => v==="UNKNOWN"?"检查未完成":zh(v);
const time = value => {if(!value)return "暂无";const d=new Date(value);return isNaN(d) ? esc(value) : d.toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});};
const badge = (text,state="") => '<span class="badge '+(["GOOD","FRESH","READY","CONDITIONS_MET","IN_ENTRY_RANGE","CLEAR"].includes(state)?"good":["FAILED","BLOCKED","RISK","RISK_ALERT","INVALIDATED"].includes(state)?"danger":["STALE","STALE_DATA","NO_RELIABLE_GUIDANCE","WAIT","WAIT_FOR_PRICE","PRICE_TOO_HIGH","REVIEW","UNKNOWN","PARTIAL","NOT_CHECKED","UPDATE_FAILED"].includes(state)?"warning":"")+'">'+esc(zh(text))+'</span>';
const empty = text => '<div class="empty"><strong>'+esc(text)+'</strong><span>数据可用后将在这里显示</span></div>';
const stat = (name,value,note="") => '<div class="stat"><div class="stat-label">'+esc(name)+'</div><div class="stat-value">'+esc(value)+'</div><small>'+esc(note)+'</small></div>';
const def = (name,value) => '<div class="definition"><span>'+esc(name)+'</span><span>'+esc(value ?? "暂无")+'</span></div>';
const stockButton = x => '<button class="stock-button" data-stock="'+esc(x.symbol||x.code)+'">'+esc(x.name||x.symbol||x.code)+'<small>'+esc(x.symbol||x.code)+'</small></button>';
const table = (headers,rows) => rows.length ? '<table><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(row=>Array.isArray(row)?'<tr>'+row.map((cell,i)=>'<td data-label="'+esc(headers[i]||'')+'">'+cell+'</td>').join("")+'</tr>':row).join("")+'</tbody></table>' : empty("暂无符合条件的数据");
const range = g => present(g?.entry_lower)&&present(g?.entry_upper) ? number(g.entry_lower)+" – "+number(g.entry_upper) : "暂无可靠区间";
const eventRiskStatus = x => {const risk=x?.event_risk||{},level=risk.level||"NOT_CHECKED",reasons=(risk.reason_codes||[]).map(zh).join("；"),detail=level==="NOT_CHECKED"?"等待后台检查":reasons||((risk.events||[]).length+" 条近期公告");return badge(riskZh(level),level)+('<small class="cell-note">'+esc(detail)+'</small>');};
let connected=false,lastRead=null,progress={};
let state={},account={},guidance={},governance={},modelHealth={},workflow={},activeStock="",chart=null,chartRequest=0,evidenceRequest=0,refreshing=false,buyToken="",importToken="",lastFocus=null;
const prefs={get(k, fallback){try{return JSON.parse(localStorage.getItem(k))??fallback;}catch{return fallback;}},set(k,v){try{localStorage.setItem(k,JSON.stringify(v));}catch{}}};
const marketParam = new URLSearchParams(location.search).get("market");
const marketPreference = marketParam || prefs.get("quant-market", "CN");
const marketDataCoverage = {
  CN: [
    ["证券搜索", "本地证券名录与行情索引", "搜索范围取决于当前可读取的本地名录。"],
    ["日线研究", "BaoStock", "按交易日校验日线。数据过期时限制当前信号。"],
    ["盘中观察", "腾讯公开报价，兼容 AKShare 公共源", "按行情时间和优先股票覆盖率核验。失效的缓存标为过期。"],
    ["公告风险", "巨潮资讯", "公开公告筛查。未完成和触发风险的项目进入核查。"],
  ],
  US: [
    ["证券搜索", "Nasdaq Trader 免费公开名录", "搜索受支持的在册股票。更新失败时使用最近名录或内置样本。"],
    ["日线研究", "新浪财经或 Alpaca Basic 的 SIP 历史日线", "个股按需载入日线。日选使用固定研究样本。"],
    ["盘中观察", "Alpaca Basic 的 IEX 单交易所成交", "使用免费账户凭据，仅覆盖 IEX。缺少凭据或新鲜成交时显示降级状态。"],
    ["公告风险", "SEC EDGAR", "已识别公司的公开申报。来源异常时提示覆盖缺口。"],
  ],
  HK: [
    ["证券搜索", "港交所免费公开证券名录", "搜索受支持的在册股票。更新失败时使用最近名录或内置样本。"],
    ["日线研究", "新浪财经港股日线", "个股按需载入日线。日选使用固定研究样本。"],
    ["盘中观察", "新浪财经港股公开快照", "按报价时间核验自选股票。过期或缺失时显示降级状态。"],
    ["公告风险", "披露易", "公开公告索引。无法确认完整性时保留覆盖提示。"],
  ],
};
function marketDataCoverageTable(market) {
  return '<div class="table-scroll">' + table(["功能", "免费来源", "覆盖与降级"],
    marketDataCoverage[market].map(row => row.map(esc))) + '</div>';
}
const selectedMarket = ["CN", "US", "HK"].includes(marketPreference) ? marketPreference : "CN";
$("market-switch").value = selectedMarket;
if (marketParam) prefs.set("quant-market", selectedMarket);
$("market-switch").onchange = () => {
  const url = new URL(location.href);
  url.searchParams.set("market", $("market-switch").value);
  if (["#entry", "#import-section"].includes(url.hash)) url.hash = "holdings";
  if (url.hash === "#agent-settings") url.hash = "system";
  location.assign(url);
};
let watch = new Set();
let activeSecurity = null;
document.documentElement.dataset.theme=prefs.get("quant-theme","dark");
document.body.classList.toggle("compact",prefs.get("quant-compact",false));
const pageInfo={watchlist:["我的自选","查看已收藏股票及可用行情。"],overview:["投资总览","先看数据状态，再看候选与价格。"],daily:["日选研究","比较候选分数、价格边界与适用日期。"],monitor:["盘中监控","核验行情时效与价格计划状态。"],holdings:["我的持仓","管理人工成交与券商导入快照。"],models:["模型观察","只用未来结果对证模型表现。"],agent:["AI 分析","联网补充研究，交叉核验规则与最新公开信息。"],system:["数据与系统","检查来源、时效和运行状态。"]};
function route(){
  let page = location.hash.slice(1);
  if (["entry", "import-section"].includes(page)) page = "holdings";
  if (page === "agent-settings") page = "system";
  if (!pageInfo[page]) page = location.pathname === "/advisory" ? "holdings" : "overview";
  const overseas = selectedMarket !== "CN";
  document.body.classList.toggle("overseas-market", overseas);
  const overseasSettings = overseas && location.hash === "#agent-settings";
  document.querySelectorAll("[data-view]").forEach(el => {
    el.hidden = el.dataset.view !== page || (overseas && page !== "agent" && !overseasSettings);
  });
  document.querySelectorAll("[data-page]").forEach(el => {
    el.classList.toggle("active", el.dataset.page === page);
    if (el.dataset.page === page) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
  $("page-title").textContent = $("breadcrumb").textContent = pageInfo[page][0];
  $("page-subtitle").textContent = overseas ? "" : pageInfo[page][1];
  const marketName = {CN:"A股", US:"美股", HK:"港股"}[selectedMarket];
  document.title = pageInfo[page][0] + " · " + marketName + " · " + productName;
  $("foreign-view").hidden = !overseas || page === "agent" || overseasSettings;
  document.querySelector(".agent-mode-banner").hidden = overseas && page !== "agent";
  if (overseas) window.renderForeignMarket?.(page);
  if ((!overseas && ["#entry", "#import-section", "#agent-settings"].includes(location.hash))
      || overseasSettings) {
    $(location.hash.slice(1)).scrollIntoView({behavior:"smooth"});
  } else window.scrollTo({top:0, behavior:"instant"});
}
window.addEventListener("hashchange",route);route();
async function api(path,body,header){const controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),20000);try{const response=await fetch(path,{cache:"no-store",signal:controller.signal,...(body!==undefined?{method:"POST",headers:{"Content-Type":"application/json","X-Quant-Workbench-Request":header||"manual-advisory"},body:JSON.stringify(body)}:{})});const result=await response.json();if(!response.ok)throw Error(result.notice_zh||"请求未完成，请检查数据或重新预览");return result;}finally{clearTimeout(timeout);}}
function dailyPoolCaption(){
  const input = workflow.stages?.daily?.refresh?.input_summary;
  if(!input?.symbols?.length)return "范围为本机日线证券池，等待本轮覆盖统计";
  const labels = {FAILED:"更新失败",MISSING:"缺少日线",STALE_DATA:"日线过期",
    FUTURE_DATA:"日期超前",INSUFFICIENT_HISTORY:"历史长度不足"};
  const counts = {};
  for(const row of input.symbols){
    if(row.symbol!=="000300")counts[row.status]=(counts[row.status]||0)+1;
  }
  const total = Object.values(counts).reduce((sum,count)=>sum+count,0);
  const excluded = Object.entries(counts).filter(([status])=>status!=="FRESH")
    .map(([status,count])=>(labels[status]||zh(status))+" "+count+" 只");
  return "本机日线池 "+total+" 只，输入达标 "+(counts.FRESH||0)+" 只"
    +(excluded.length?"，"+excluded.join("、"):"");
}
function renderDaily(){const query=$("daily-search").value.trim().toLowerCase();let rows=[...(state.official_daily_candidates||[])].filter(x=>(String(x.name)+x.symbol).toLowerCase().includes(query)&&(!$("daily-plan").checked||(present(x.price_guidance?.entry_lower)&&present(x.price_guidance?.entry_upper))));if($("daily-sort").value==="symbol")rows.sort((a,b)=>a.symbol.localeCompare(b.symbol));else rows.sort((a,b)=>Number(b.normalized_score)-Number(a.normalized_score));$("daily-count").textContent=rows.length+" 只候选";$("daily-description").textContent=(state.daily_data_notice_zh||"本系统策略生成的日线候选")+" · 截止 "+(state.daily_data_cutoff||"暂无")+" · "+dailyPoolCaption();$("daily-table").innerHTML=table(["股票名称 / 代码","样本内候选分数","参考买入区间","价格指导","公告风险","信号日期","操作"],rows.map(x=>[
  stockButton(x),
  '<div class="score-line"><strong>'+number(x.normalized_score)+'</strong><span class="score-meter"><i style="width:'+Math.max(0,Math.min(100,Number(x.normalized_score)||0))+'%"></i></span></div>',
  esc(range(x.price_guidance)),
  planStatus(x),
  eventRiskStatus(x),
  esc(x.signal_date),
  '<div class="row-actions"><button data-stock="'+esc(x.symbol)+'">详情</button><button data-agent-stock="'+esc(x.symbol)+'">AI 分析</button></div>'
]));}
function renderMonitor(){const query=$("monitor-search").value.trim().toLowerCase(),filter=$("monitor-filter").value;const daily=new Set((state.official_daily_candidates||[]).map(x=>x.symbol)),held=new Set([...(account.positions||[]),...(account.imported_account_snapshot?.positions||[])].map(x=>x.code||x.symbol));const opened=new Set([...$("monitor-table").querySelectorAll("details[open]")].map(e=>e.dataset.symbol));const rows=(state.intraday_monitor||[]).filter(x=>(String(x.name)+x.symbol).toLowerCase().includes(query)&&(filter==="all"||filter==="daily"&&daily.has(x.symbol)||filter==="holdings"&&held.has(x.symbol)||filter==="watch"&&watch.has(x.symbol)));$("session").textContent=zh(state.session);$("session").className="badge "+(state.session==="OPEN"?"good":"warning");$("monitor-table").innerHTML=table(["股票名称 / 代码","最新可用报价","涨跌幅","监控状态","参考买入区间","公告风险","行情时间","数据质量"],rows.map(x=>[
  stockButton(x),
  '<span class="numeric">'+number(x.current_price??x.last)+'</span>',
  '<span class="'+(Number(x.change_pct)>0?"up":Number(x.change_pct)<0?"down":"")+'">'+(present(x.change_pct)?(Number(x.change_pct)>0?"+":"")+number(x.change_pct)+"%":"暂无")+'</span>',
  badge(x.state,x.state),esc(range(x.price_guidance)),eventRiskStatus(x),
  '<span title="'+esc(x.quote_timestamp)+'">'+time(x.quote_timestamp)+'</span>',
  badge(x.data_quality,x.data_quality)
]));
$("monitor-table").insertAdjacentHTML("beforeend",'<div class="monitor-cards">'+rows.map(x=>'<details data-symbol="'+esc(x.symbol)+'" '+(opened.has(x.symbol)?'open':'')+'><summary><strong>'+esc(x.name||x.symbol)+'<small>'+esc(x.symbol)+'</small></strong><span>'+number(x.current_price??x.last)+'</span>'+badge(x.state,x.state)+'</summary>'+def("报价口径",quoteUsable(x)?"有效实时行情":"历史或未核验报价")+def("行情时间",time(x.quote_timestamp))+def("参考区间",range(x.price_guidance))+def("公告风险",riskZh(x.event_risk?.level||"NOT_CHECKED"))+'<button data-stock="'+esc(x.symbol)+'">查看价格计划</button></details>').join("")+'</div>');
}
function planStatus(x){
  const g=x.price_guidance||{},date=g.valid_for||g.valid_for_date;
  const today=new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
  let status=x.signal_stale?"信号待更新":zh(g.state||"PRICE_PLAN_MISSING");
  if(date && /^\d{4}-\d{2}-\d{2}$/.test(date)) status=date>today?"尚未到适用日 · "+status:date<today?"计划已过期 · "+status:"适用日 · "+status;
  const reason=!present(g.entry_lower)?(g.reason_codes||[]).map(zh).join("；"):"";
  return badge(status,x.signal_stale||date&&date!==today?"STALE":g.state)+'<small class="cell-note">'+esc(date?"适用 "+date:reason||"适用日期未提供")+'</small>'+(reason&&date?'<small class="cell-note">'+esc(reason)+'</small>':'');
}
function planApplies(g){
  const date=g?.valid_for||g?.valid_for_date;
  return date===new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Shanghai"});
}
function quoteUsable(x){
  const age=(Date.now()-Date.parse(x.quote_timestamp))/1000;
  return connected && state.session==="OPEN" && x.data_quality==="GOOD" && present(x.current_price??x.last) && Number.isFinite(age) && age>=-5 && age<=60;
}
function renderState(){
  const daily=state.official_daily_candidates||[],monitor=state.intraday_monitor||[];
  const risk=state.public_risk_health||{};
  const quality=state.data_quality||"UNKNOWN",session=state.session||"OFFLINE";
  const cutoff=state.daily_data_cutoff||daily[0]?.signal_date||"尚无数据";
  const guided=daily.filter(x=>present(x.price_guidance?.entry_lower)&&present(x.price_guidance?.entry_upper)).length;
  $("connection").textContent=zh(quality)+" · "+zh(session);
  $("connection").className="connection "+(quality==="GOOD"?"good":["FAILED","OFFLINE"].includes(quality)?"bad":"");
  $("top-cutoff").textContent="日线 "+cutoff;
  $("overview-stats").innerHTML=stat("日选候选",daily.length+" 只","已生成价格区间 "+guided+" 只")+stat("盘中监控",monitor.length+" 只",zh(session))+stat("我的持仓",(account.positions||[]).length+" 只","本机账本")+stat("数据质量",zh(quality),"更新 "+time(state.last_update||state.updated_at));
  $("top-candidates").innerHTML=table(["排名","股票","候选分数","参考买入区间","状态",""],daily.slice(0,6).map((x,i)=>[
    '<span class="muted">'+String(i+1).padStart(2,"0")+'</span>',stockButton(x),
    '<div class="score-line"><strong>'+number(x.normalized_score)+'</strong><span class="score-meter"><i style="width:'+Math.max(0,Math.min(100,Number(x.normalized_score)||0))+'%"></i></span></div>',
    esc(range(x.price_guidance)),planStatus(x),
    '<button data-stock="'+esc(x.symbol)+'">详情</button>'
  ]));
  const items=[];
  if(quality!=="GOOD")items.push(["行情需要核验","当前："+zh(quality),"#system","检查"]);
  if(daily.some(x=>x.signal_stale))items.push(["日选等待更新","过期候选仅供回看","#daily","查看"]);
  if(guided<daily.length)items.push(["指导区间不完整",(daily.length-guided)+" 只候选缺少区间","#daily","查看"]);
  if((risk.blocked_count||0)+(risk.review_count||0)>0)items.push(["公告需要人工核查",((risk.blocked_count||0)+(risk.review_count||0))+" 只股票触发标题级风险规则","#daily","查看"]);
  if((risk.unknown_count||0)>0||["UPDATE_FAILED","NOT_CONFIGURED","PARTIAL"].includes(risk.status))items.push(["公告检查未全部完成",[
    risk.expired_count?risk.expired_count+" 条检查过期":"",
    risk.unknown_count?risk.unknown_count+" 只尚未确认":"",
  ].filter(Boolean).join("，")||risk.notice_zh||"请核验公告来源","#system","检查"]);
  if(!(account.positions||[]).length)items.push(["登记实际持仓","当前本机账本为空","#entry","登记"]);
  const shown=items.length?items:[["暂无额外待处理","仍需核对有效日期","#system","状态"]];
  $("attention-count").textContent=items.length?items.length+" 项":"已检查";
  $("attention").innerHTML=shown.map(x=>'<div class="attention-item"><i class="attention-dot"></i><div><b>'+esc(x[0])+'</b><p>'+esc(x[1])+'</p></div><a href="'+x[2]+'">'+x[3]+' →</a></div>').join("");
  const stale=present(state.stale_quote_count)?Number(state.stale_quote_count):monitor.filter(x=>x.data_quality==="STALE").length;
  $("risk-summary").innerHTML='<div class="risk-row"><span class="risk-label"><i class="'+(quality==="GOOD"?"good":"warning")+'"></i>行情质量</span>'+badge(quality,quality)+'</div>'+ '<div class="risk-row"><span class="risk-label"><i class="'+(stale?"danger":"good")+'"></i>过期报价</span><strong>'+number(stale,0)+' 条</strong></div>'+'<div class="risk-row"><span class="risk-label"><i class="'+((risk.blocked_count||risk.review_count||risk.unknown_count)?"warning":"good")+'"></i>公告风险</span><strong>'+number((risk.blocked_count||0)+(risk.review_count||0),0)+' 只需核查</strong></div>'+ '<div class="risk-row"><span class="risk-label"><i class="warning"></i>执行方式</span><span>仅人工下单</span></div>';
  $("overview-freshness").innerHTML='<div class="status-row"><span>日线数据截止</span><strong>'+esc(cutoff)+'</strong></div><div class="status-row"><span>最后更新时间</span><strong>'+time(state.last_update||state.updated_at)+'</strong></div><div class="status-row"><span>当前数据源</span><strong>'+esc(zh(state.active_source||state.active_provider))+'</strong></div>';
  $("overview-model").innerHTML='<div class="model-record"><div><strong>'+esc(governance.champion_id||"暂无已登记冠军")+'</strong><small>治理登记模型</small></div><div><strong>'+esc(zh(governance.state))+'</strong><small>治理状态</small></div><div><strong>'+number(governance.audit_count,0)+'</strong><small>审计事件</small></div></div><div class="status-row"><span>对证原则</span><strong>只比较未来结果</strong></div>';
  $("system-stats").innerHTML=stat("当前数据源",zh(state.active_source||state.active_provider))+stat("行情总数",number(state.quote_count,0))+stat("过期行情数",number(state.stale_quote_count,0))+stat("故障切换",number(state.fallback_count,0)+" 次");
  $("system-details").innerHTML=def("数据源类别",state.source_class==="PUBLIC DATA SOURCE"?"公开数据源":zh(state.source_class))+def("最后更新时间",time(state.last_update||state.updated_at))+def("日线数据截止",state.daily_data_cutoff)+def("日线数据状态",zh(state.daily_data_status))+def("数据年龄",present(state.data_age_seconds)?number(state.data_age_seconds,0)+" 秒":"暂无")+def("请求延迟",present(state.latency_ms)?number(state.latency_ms,0)+" 毫秒":"暂无")+def("连续更新",state.continuous_updates?"是":"否")+def("最近异常",state.last_error?zh(state.last_error):"无已报告异常");
  $("overview-freshness").innerHTML+=def("日线状态",zh(state.daily_data_status))+def("行情缓存说明",state.data_quality==="GOOD"?"行情已通过质量核验":"缓存报价不可视为实时行情；休市不会使旧缓存恢复有效");
  $("system-details").innerHTML+=def("公告风险来源",risk.source||"CNINFO")+def("公告检查状态",zh(risk.status))+def("公告检查时间",time(risk.fetched_at))+def("公告检查范围",risk.window_start&&risk.window_end?risk.window_start+" 至 "+risk.window_end:"暂无")+def("公告检查结果",(risk.checked_count||0)+" 只；需核查 "+((risk.review_count||0)+(risk.blocked_count||0))+" 只；未完成 "+(risk.unknown_count||0)+" 只")+def("公告检查说明",risk.notice_zh||"暂无")+def("后台检查时间",time(state.updated_at))+def("本页成功读取",time(lastRead))+def("本次连接成功报价",state.provider_telemetry?.quote_count??"未提供")+def("本次连接请求失败",state.provider_telemetry?.error_count??"未提供");
  renderDaily();renderMonitor();
  document.dispatchEvent(new Event("quant:state-updated"));
}
function positionsTable(rows){return table(["股票","总数量（股）","可用数量","成本价"],rows.map(x=>[stockButton(x),number(x.total_quantity,0),number(x.available_quantity,0),number(x.average_cost)]));}
function renderAccount(){renderAllocation();$("account-stats").innerHTML=stat("本机账本现金",number(account.cash),"元 · 非券商实时资金")+stat("已实现盈亏",number(account.realized_pnl),"元 · 仅依据完整登记")+stat("本机持仓",(account.positions||[]).length+" 只")+stat("券商快照",(account.imported_account_snapshot?.positions||[]).length+" 只");$("holding-table").innerHTML=positionsTable(account.positions||[]);const imported=account.imported_account_snapshot;$("imported-date").textContent=imported?("来源："+imported.source_name+" · 截至 "+imported.as_of):"尚未确认导入券商持仓快照";$("imported-table").innerHTML=positionsTable(imported?.positions||[]);$("holding-plans").innerHTML=(account.price_guidance||[]).map(g=>'<div class="quiet-note"><strong>'+esc(g.name||g.symbol)+'</strong> · '+badge(g.state,g.state)+'<div class="status-row"><span>公告风险</span><strong>'+esc(riskZh(g.event_risk?.level||"NOT_CHECKED"))+'</strong></div><div class="status-row"><span>保护价</span><strong>'+number(g.protection_price)+'</strong></div><div class="status-row"><span>减仓区间</span><strong>'+number(g.reduce_lower)+' – '+number(g.reduce_upper)+'</strong></div><div class="status-row"><span>建议卖出</span><strong>'+number(g.suggested_sell_quantity,0)+' 股</strong></div><small>'+esc(g.notice_zh||"")+'</small></div>').join("");$("guidance").innerHTML=def("当前结论",guidance.action_zh||zh(guidance.state||"INSUFFICIENT_DATA"))+def("依据",guidance.explanation_zh||(guidance.reason_codes||[]).map(zh).join("；")||"暂无可核验的指导上下文")+def("数据截止",guidance.evidence_cutoff||"暂无")+def("人工执行",guidance.notice_zh||"所有成交由用户在券商客户端完成");}
function progressPanel(){
  const settlementLabels={
    REFRESHED_OUTCOME_NOT_READY:"结果数据尚未通过核验",OUTCOME_CONFLICT:"结果记录冲突",
    OUTCOME_ADJUSTMENT_CONFLICT:"收盘价与交易所涨跌幅口径冲突",
    MISSING:"缺少结果数据",SUSPENDED:"停牌",STALE:"结果数据过期",CONFLICT:"结果口径冲突",
  };
  const reasons=Object.entries(progress.settlement_reasons||{}).map(
    ([code,count])=>(settlementLabels[code]||code)+" "+number(count)+" 条"
  );
  if(progress.status!=="OK")return '<div class="notice">'+esc(progress.notice_zh||"前瞻进度尚未读取")+'</div>';
  return '<div class="stats">'+stat("已记录预测",progress.prediction_count)+stat("等待到期",progress.waiting_count)+stat("到期待结算",progress.overdue_count)+stat("已完成对证",progress.settled_count)+'</div>'+def("最近预测",time(progress.latest_prediction_at))+def("最近结算",time(progress.latest_settlement_at))
    +def("模型版本数",progress.model_count)
    +def("近期未采集",progress.missed_sessions?.join("、")||"暂无记录")
    +def("结算阻塞",reasons.join("；")||(progress.overdue_count?"等待核验":"暂无"))
    +def("证据口径",progress.notice_zh)+(progress.overdue_count?'<div class="notice">存在到期未结算记录，需核验结算任务和结果数据；当前不能据此判定模型成熟。</div>':'');
}
function renderModels(){$("models").innerHTML=progressPanel()+'<div class="model-record"><div><strong>'+esc(governance.champion_id||"暂无已登记冠军")+'</strong><small>治理登记模型</small></div><div><strong>'+esc(zh(governance.state))+'</strong><small>治理状态</small></div><div><strong>'+number(governance.audit_count,0)+'</strong><small>审计事件</small></div></div>'+def("模型记录",zh(modelHealth.model_status))+def("数据验证",zh(modelHealth.data_status))+def("预测对证成绩","接口尚未提供可比较的成绩明细")+def("晋级规则","仅使用预测后的未来数据；由人工审核批准");}
function renderWorkflow(){
  const s=workflow.stages||{},d=s.daily||{},r=d.refresh||{};
  $("workflow-retry").disabled=!["FAILED","RETRY_EXHAUSTED","BLOCKED"].includes(r.status)||r.error_code==="CHECKPOINT_REJECTED";
  if(!workflow.stages){$("workflow-details").innerHTML='<div class="notice">工作流状态暂未读取成功；不视为核验通过。</div>';return;}
  $("workflow-details").innerHTML=table(["阶段","状态","核验信息"],[
    ["实时行情",badge(s.realtime?.status,s.realtime?.status),esc("行情时间 "+time(s.realtime?.quote_timestamp)+"；"+(s.realtime?.ready?"已通过时效检查":"尚未通过实时核验"))],
    ["日线与候选",badge(d.status,d.status),esc("数据截止 "+(d.input_cutoff||"暂无")+"；应完成交易日 "+(d.expected_session||"无法判断")+"；"+(d.candidate_count||0)+" 只候选")],
    ["日线刷新任务",badge(r.status,r.status),esc("本轮尝试 "+(r.attempts||0)+" 次；最后成功 "+time(r.last_success_at)+"；下一重试 "+time(r.next_retry_at)+(r.error_code?"；"+zh(r.error_code):""))],
    ["公告风险",badge(s.public_risk?.status,s.public_risk?.status),esc(s.public_risk?.notice_zh||"暂无核验说明")],
    ["分析 Agent",badge(s.agent?.status,s.agent?.status),esc(s.agent?.notice_zh||"尚未接入真实语言模型")],
    ["券商只读连接",badge(s.broker_read_only?.status,s.broker_read_only?.status),"人工辅助模式不要求开通 QMT；本系统不会提交委托"]
  ])+def("优先报价覆盖",s.realtime?.priority_required
    ?s.realtime.priority_fresh+" / "+s.realtime.priority_required+" 只符合时效要求"
    :"暂无优先标的")
    +def("行情请求耗时","优先报价 "+number(s.realtime?.priority_request_ms)
    +" ms · 全市场 "+number(s.realtime?.full_market_request_ms)+" ms")
    +def("必要日线覆盖",r.input_summary?((r.input_summary.symbols||[]).filter(x=>x.status==="FRESH").length+" / "+(r.input_summary.symbols||[]).length+" 只已达到完整输入条件；失败 "+(r.input_summary.symbols_failed||0)+" 只"):"等待后台首次核验")+def("交易日历",workflow.calendar?.coverage_warning
    ?"正式日历仅覆盖未来 "+number(workflow.calendar.lookahead_sessions)+" 个交易日，请检查新版日历"
    :workflow.calendar?.version)+def("本次核验时间",time(workflow.observed_at));
}
async function load(){
  if(refreshing)return;refreshing=true;
  try{
    const paths=["/api/state","/api/advisory/holdings","/api/advisory/guidance","/api/models/governance","/api/advisory/health","/api/models/progress","/api/workflow/health"];
    const result=await Promise.allSettled(paths.map(p=>api(p)));
    if(result[0].status!=="fulfilled")throw Error("本地服务暂不可用，保留的数据仅供回看。");
    connected=true;lastRead=new Date().toISOString();state=result[0].value;
    $("alert").innerHTML=result.slice(1).some(r=>r.status==="rejected")?'<div class="notice">部分账户或模型接口读取失败，相关信息可能停留在上次读取。</div>':"";
    if(result[1].status==="fulfilled")account=result[1].value;
    if(account.holdings_sync_status==="UPDATE_FAILED")$("alert").insertAdjacentHTML("beforeend",'<div class="notice">成交或导入已记录，但监控范围联动未完成。请安全退出并重新打开系统同步；不要重复登记同一笔成交。</div>');
    if(result[2].status==="fulfilled")guidance=result[2].value;
    if(result[3].status==="fulfilled")governance=result[3].value;
    if(result[4].status==="fulfilled")modelHealth=result[4].value;
    progress=result[5].status==="fulfilled"?result[5].value:{status:"UNAVAILABLE",notice_zh:"前瞻进度接口暂不可用"};
    workflow=result[6].status==="fulfilled"?result[6].value:{};
    renderState();renderAccount();renderModels();renderWorkflow();
  }catch(e){
    connected=false;$("connection").className="connection bad";
    $("connection").textContent="连接中断";
    $("alert").innerHTML='<div class="notice">'+esc(e.message)+'</div>';
  }finally{
    refreshing=false;
    if($("stock-dialog").open)renderStock();
  }
}
async function action(button,fn,target){button.disabled=true;try{await fn();}catch(e){$(target).textContent=e.name==="AbortError"?"请求超时，请稍后重试。":e.message;}finally{button.disabled=false;}}
$("refresh").onclick=()=>action($("refresh"),async()=>{await api("/api/refresh",{},"refresh");await load();},"alert");
$("workflow-retry").onclick=async()=>{await action($("workflow-retry"),async()=>{const result=await api("/api/workflow/retry",{},"workflow-retry");$("workflow-retry-message").textContent=result.notice_zh;await load();},"workflow-retry-message");renderWorkflow();};
for(const id of ["daily-search","daily-sort","daily-plan"])$(id).addEventListener("input",renderDaily);
for(const id of ["monitor-search","monitor-filter"])$(id).addEventListener("input",renderMonitor);
function syncPreferenceButtons(){$("theme").setAttribute("aria-pressed",String(document.documentElement.dataset.theme==="light"));$("density").setAttribute("aria-pressed",String(document.body.classList.contains("compact")));}
$("theme").onclick=()=>{const theme=document.documentElement.dataset.theme==="dark"?"light":"dark";document.documentElement.dataset.theme=theme;prefs.set("quant-theme",theme);syncPreferenceButtons();if($("stock-dialog").open)loadChart();};
$("density").onclick=()=>{document.body.classList.toggle("compact");prefs.set("quant-compact",document.body.classList.contains("compact"));syncPreferenceButtons();};
syncPreferenceButtons();
function mergedStock(symbol){
  const daily=(state.official_daily_candidates||[]).find(x=>x.symbol===symbol)||{};
  const monitor=(state.intraday_monitor||[]).find(x=>x.symbol===symbol)||{};
  const holding=(account.positions||[]).find(x=>x.code===symbol)||{};
  const imported=(account.imported_account_snapshot?.positions||[]).find(x=>x.code===symbol)||{};
  const catalogName=activeSecurity?.symbol===symbol ? activeSecurity.name : null;
  return {...imported,...holding,...daily,...monitor,symbol,
    name:catalogName||monitor.name||daily.name||holding.name||imported.name||symbol,
    price_guidance:monitor.price_guidance||daily.price_guidance};
}
const factorNames = {
  money_flow:"资金流", momentum:"动量", trend:"趋势", relative_strength:"相对强弱",
  volume_turnover:"量能与换手", quality:"质量", valuation:"估值", volatility_risk:"波动风险",
  ret20:"20日复权涨跌", ret60:"60日复权涨跌", volatility20:"20日波动",
};
function scoreExplanation(row, score) {
  const evidence = row?.score_explanation;
  if (!evidence) return '<p class="muted">该批次暂无因子明细。</p>';
  const labels = ["因子", "原值", "配置权重", "标准分", "贡献分"];
  const percentFactors = ["ret20", "ret60", "volatility20"];
  const factors = evidence.factors.map(factor => {
    const raw = present(factor.raw) && percentFactors.includes(factor.name)
      ? number(factor.raw * 100, 4) + "%" : number(factor.raw, 5);
    return [
      esc(factorNames[factor.name] || factor.name), raw,
      number(factor.weight * 100, 0) + "%", number(factor.score), number(factor.contribution, 4),
    ];
  });
  return '<p class="muted">' + esc([
    "样本内研究分数 " + number(score),
    "样本排名 " + evidence.population_rank + "/" + evidence.population,
    row.model_version || evidence.method,
    row.data_cutoff || row.as_of,
  ].filter(Boolean).join(" · ")) + '</p><div class="table-scroll">' + table(labels, factors) + '</div>';
}
function renderStock(){const x=mergedStock(activeStock),g=x.price_guidance||{},risk=x.event_risk||{},events=risk.events||[];$("stock-title").textContent=x.name+" · "+activeStock;$("stock-summary").innerHTML='<button class="watch-button" id="toggle-watch">'+(window.quantWatchlist?.has(activeStock,activeSecurity?.exchange)?"★ 已加入自选":"☆ 加入自选")+'</button>'+def("最新可用行情",number(x.current_price??x.last))+def("行情时间",time(x.quote_timestamp))+def("日选信号日期",x.signal_date||"不在本期日选")+def("数据质量",zh(x.data_quality))+def("公告风险",riskZh(risk.level||"NOT_CHECKED"))+def("公告检查时间",time(risk.checked_at));$("toggle-watch").onclick=()=>window.quantWatchlist?.toggle(activeStock,activeSecurity);
const lo=Number(g.entry_lower),hi=Number(g.entry_upper),max=Number(g.maximum_acceptable_price),invalid=Number(g.invalidation_price);let track="";if([lo,hi,max,invalid].every(Number.isFinite)&&invalid>0&&invalid<lo&&lo<=hi&&hi<=max&&max>invalid){const span=max-invalid;const current=x.current_price??x.last;const validQuote=quoteUsable(x)&&planApplies(g);track='<div class="price-track" title="从失效价到最高可接受价；蓝色为参考买入区间"><span class="price-zone" style="left:'+((lo-invalid)/span*100)+'%;width:'+((hi-lo)/span*100)+'%"></span>'+(validQuote?'<span class="price-marker" title="当前有效行情 '+number(current)+'" style="left:'+Math.max(0,Math.min(100,(Number(current)-invalid)/span*100))+'%"></span>':'')+'</div>';}
$("price-plan").innerHTML='<h3>价格指导</h3><p>'+planStatus(x)+'</p>'+track+'<div class="plan-values"><div><small>参考买入区间</small><strong>'+esc(range(g))+'</strong></div><div><small>最高可接受价</small><strong>'+number(g.maximum_acceptable_price)+'</strong></div><div><small>失效价</small><strong>'+number(g.invalidation_price)+'</strong></div></div>'+def("适用日期",g.valid_for||g.valid_for_date||g.calculation_date||"以已有计划记录为准")+def("说明",(g.reason_codes||[]).map(zh).join("；")||(!g.entry_lower?"尚未提供可靠价格计划":"供人工核对；仍需核验当前行情与计划有效性"));
const current=x.current_price??x.last;
$("price-plan").innerHTML+=def("当前相对区间",!quoteUsable(x)?"行情未通过实时核验，暂不判断":!planApplies(g)?"计划不在当前适用日或缺少日期，暂不判断":!present(g.entry_lower)||!present(g.entry_upper)?"缺少参考区间":Number(current)<lo?"低于参考区间":Number(current)>hi?"高于参考区间":"位于参考区间")+def("本页成功读取",time(lastRead));
$("stock-reasons").innerHTML='<div class="quiet-note"><h3>候选依据</h3>'+((x.reasons||[]).length?(x.reasons||[]).map(s=>'<p>'+esc(s)+'</p>').join(""):'<p>暂无已记录的候选理由</p>')+scoreExplanation(x,x.normalized_score)+'</div><div class="quiet-note"><h3>近期公告</h3>'+(events.length?events.map(e=>'<p><a href="'+esc(e.source_url)+'" target="_blank" rel="noopener noreferrer">'+esc(e.title)+'</a> <small>'+time(e.announced_at)+' · '+esc(zh(e.level))+'</small></p>').join(""):'<p>当前检查窗口内暂无已记录公告，或公告检查尚未完成。</p>')+'</div>'+def("策略版本",x.strategy_version||"暂无");}
document.addEventListener("click",e=>{
  const target=e.target.closest("[data-stock]");
  if(!target)return;
  lastFocus=target;
  activeStock=target.dataset.stock;
  activeSecurity=target.dataset.exchange
    ? {exchange:target.dataset.exchange,symbol:activeStock,name:target.dataset.stockName}
    : null;
  $("stock-watch-message").textContent="";
  $("stock-history-status").textContent="";
  evidenceRequest++;
  $("stock-evidence").textContent="点击查看当前数据与限制；输入变化后请重新核验。";
  $("stock-evidence-button").disabled=false;
  renderStock();
  $("stock-dialog").showModal();
  loadChart();
});
$("close-stock").onclick=()=>$("stock-dialog").close();$("stock-dialog").addEventListener("close",()=>{chartRequest++;evidenceRequest++;if(chart){chart.dispose();chart=null;}if(lastFocus?.isConnected)lastFocus.focus();});$("chart-range").onchange=()=>{$("stock-history-status").textContent="";loadChart();};
$("stock-evidence-button").onclick=async()=>{
  const button=$("stock-evidence-button"),symbol=activeStock,request=++evidenceRequest;
  button.disabled=true;$("stock-evidence").textContent="正在读取本地核验依据…";
  try{
    const held=[...(account.positions||[]),...(account.imported_account_snapshot?.positions||[])].some(x=>x.code===symbol);
    const context=await api((held?"/api/analysis/holding-context":"/api/analysis/context")+"?symbol="+encodeURIComponent(symbol));
    if(request!==evidenceRequest||symbol!==activeStock||!$("stock-dialog").open)return;
    const blockers=context.blocking_reasons||[],facts=context.supporting_facts||[];
    $("stock-evidence").innerHTML=def("数据截止",context.input_cutoff)+def("日线状态",zh(context.daily_status))+def("核验时间",time(context.observed_at))+def("数据来源",zh(context.source))+def("指导可用性",blockers.length?"存在限制，不能据此直接买卖":"未发现已记录的阻塞项，仍须人工核对")+'<h4>已记录依据</h4>'+(facts.length?'<ul>'+facts.map(x=>'<li>'+esc(x)+'</li>').join("")+'</ul>':'<p>暂无已记录的候选依据。</p>')+'<h4>限制与待核验项</h4>'+(blockers.length?'<ul>'+blockers.map(x=>'<li>'+esc(zh(x))+'</li>').join("")+'</ul>':'<p>仍需结合当前适用日期核对。</p>')+def("证据摘要",context.evidence_id)+'<p class="muted">'+esc(context.summary_zh)+'</p>';
  }catch(e){if(request===evidenceRequest)$("stock-evidence").textContent="核验依据读取失败；请稍后重试，不视为通过。";}
  finally{if(request===evidenceRequest)button.disabled=false;}
};
async function loadChart(){const request=++chartRequest;$("chart-note").textContent="正在读取本地日线…";$("download-stock-history").hidden=true;if(chart){chart.dispose();chart=null;}$("stock-chart").innerHTML="";try{const data=await api("/api/stocks/history?symbol="+encodeURIComponent(activeStock)+"&limit="+$("chart-range").value+(activeSecurity?.exchange?"&exchange="+encodeURIComponent(activeSecurity.exchange):""));if(request!==chartRequest||!$("stock-dialog").open)return;const bars=data.bars||[];$("chart-note").textContent=data.notice_zh+" · "+(data.source||"未知来源")+" · "+(data.data_version||"")+" · "+bars.length+" 条"+(data.end_date?" · 截止 "+data.end_date:"");$("download-stock-history").hidden=bars.length>=Number($("chart-range").value);if(!bars.length){$("stock-chart").innerHTML=empty("暂无本地日线");return;}if(!window.echarts){$("stock-chart").innerHTML=empty("图表资源加载失败，请刷新页面");return;}chart=echarts.init($("stock-chart"));const dark=document.documentElement.dataset.theme==="dark",text=dark?"#a3b0c4":"#738096",line=dark?"#2b3b50":"#e6ebf1";chart.setOption({animation:false,legend:{data:["日K线","MA20","MA60"],textStyle:{color:text},top:0},tooltip:{trigger:"axis",confine:true},axisPointer:{link:[{xAxisIndex:"all"}]},grid:[{left:55,right:15,top:32,height:"51%"},{left:55,right:15,top:"70%",height:"14%"}],xAxis:[{type:"category",data:bars.map(x=>x.date),axisLabel:{color:text},axisLine:{lineStyle:{color:line}}},{type:"category",gridIndex:1,data:bars.map(x=>x.date),axisLabel:{show:false},axisLine:{show:false}}],yAxis:[{scale:true,axisLabel:{color:text},splitLine:{lineStyle:{color:line}}},{scale:true,gridIndex:1,axisLabel:{show:false},splitLine:{show:false}}],dataZoom:[{type:"inside",xAxisIndex:[0,1]},{type:"slider",xAxisIndex:[0,1],bottom:0,height:16,borderColor:line}],series:[{name:"日K线",type:"candlestick",data:bars.map(x=>[x.open,x.close,x.low,x.high]),itemStyle:{color:"#d94d5d",color0:"#19876f",borderColor:"#d94d5d",borderColor0:"#19876f"}},...[20,60].map(period=>({name:"MA"+period,type:"line",symbol:"none",lineStyle:{width:1,color:period===20?"#bb913b":"#8a77ca"},data:bars.map((x,i)=>i<period-1?null:bars.slice(i-period+1,i+1).reduce((sum,b)=>sum+b.close,0)/period)})),{name:"成交量（股）",type:"bar",xAxisIndex:1,yAxisIndex:1,data:bars.map(x=>({value:x.volume,itemStyle:{color:x.close>=x.open?"#d94d5d66":"#19876f66"}}))}]});}catch(e){if(request===chartRequest)$("chart-note").textContent="本地日线读取失败，请稍后重试。";}}
window.addEventListener("resize",()=>chart?.resize());
let autofilledName="";
$("code").addEventListener("input",()=>{
  const symbol=$("code").value;
  const nameField=$("name");
  const stock=mergedStock(symbol);
  if(stock.name!==symbol){
    nameField.value=autofilledName=stock.name;
  }else if(autofilledName && nameField.value===autofilledName){
    nameField.value=autofilledName="";
  }
});
function invalidateBuy(){buyToken="";$("buy-confirm").hidden=true;$("buy-preview").textContent="";}
$("buy-form").addEventListener("input",invalidateBuy);
$("buy-form").onsubmit=e=>{e.preventDefault();const button=e.submitter;action(button,async()=>{invalidateBuy();const payload={name:$("name").value.trim(),code:$("code").value.trim(),quantity:Number($("quantity").value),price:$("price").value};const fingerprint=JSON.stringify(payload);const result=await api("/api/advisory/buy-preview",payload);const current=JSON.stringify({name:$("name").value.trim(),code:$("code").value.trim(),quantity:Number($("quantity").value),price:$("price").value});if(current!==fingerprint)return;buyToken=result.confirmation_token;$("buy-preview").innerHTML='<div class="quiet-note">'+def("股票",payload.name+" "+payload.code)+def("数量",payload.quantity+" 股")+def("成交价",payload.price+" 元")+def("预估总成本",result.estimated_total_cost)+def("说明",result.notice_zh)+'</div>';$("buy-confirm").hidden=!buyToken;},"buy-preview");};
$("buy-confirm").onclick=()=>action($("buy-confirm"),async()=>{const token=buyToken;if(!token)return;buyToken="";$("buy-confirm").hidden=true;const result=await api("/api/advisory/buy-confirm",{confirmation_token:token});$("buy-preview").textContent=result.notice_zh||"成交记录已保存";await load();},"buy-preview");
async function scan(){const result=await api("/api/advisory/imports");const selected=$("import-file").value;$("import-file").innerHTML='<option value="">请选择文件</option>'+(result.files||[]).map(x=>'<option value="'+esc(x.file_id)+'">'+esc(x.file_name)+' · '+number(x.size_bytes/1024,1)+' KB</option>').join("");if([...$("import-file").options].some(x=>x.value===selected))$("import-file").value=selected;$("import-message").textContent=result.notice_zh||"扫描完成";}
function invalidateImport(){importToken="";$("import-confirm").hidden=true;$("import-preview").textContent="";}
$("import-file").onchange=invalidateImport;$("scan").onclick=()=>action($("scan"),async()=>{invalidateImport();await scan();},"import-message");
$("import-preview-button").onclick=()=>action($("import-preview-button"),async()=>{invalidateImport();const file=$("import-file").value;if(!file)throw Error("请先扫描并选择文件");const result=await api("/api/advisory/import-preview",{file_id:file});if($("import-file").value!==file)return;importToken=result.confirmation_token;$("import-preview").innerHTML=def("来源 / 日期",result.source_name+" / "+result.as_of)+def("可接受行数",result.accepted_rows)+def("拒绝行数",(result.rejected_rows||[]).length)+'<div class="table-scroll">'+table(["股票","数量","价格 / 成本"],(result.rows||[]).map(x=>[esc(x.name)+" "+esc(x.code),number(x.quantity??x.total_quantity,0),number(x.price??x.average_cost)]))+'</div>'+(result.rejected_rows||[]).map(x=>def("第 "+x.row_number+" 行",x.reason)).join("")+(result.warnings||[]).map(x=>'<p>'+esc(x)+'</p>').join("");$("import-message").textContent=result.notice_zh;$("import-confirm").hidden=!importToken;},"import-message");
$("import-confirm").onclick=()=>action($("import-confirm"),async()=>{const token=importToken;if(!token)return;importToken="";$("import-confirm").hidden=true;const result=await api("/api/advisory/import-confirm",{confirmation_token:token});$("import-message").textContent=result.notice_zh||"导入完成";await load();},"import-message");
$("safe-exit").onclick=()=>action($("safe-exit"),async()=>{if(!confirm("确定停止工作台及其管理的研究任务吗？"))return;await api("/api/system/quit",{},"safe-exit");$("exit-message").textContent="已提交安全退出请求，可关闭页面。";},"exit-message");
function renderAllocation(){const rows=(account.positions||[]).map(x=>({...x,cost:Number(x.average_cost)*Number(x.total_quantity)})).filter(x=>Number.isFinite(x.cost)&&x.cost>0);const total=rows.reduce((sum,x)=>sum+x.cost,0);$("allocation-panel").hidden=!total;$("allocation").innerHTML=rows.sort((a,b)=>b.cost-a.cost).map(x=>'<div class="allocation-row"><span>'+esc(x.name||x.code)+'</span><div class="allocation-track"><div class="allocation-fill" style="width:'+(x.cost/total*100)+'%"></div></div><span>'+number(x.cost/total*100,1)+'%</span></div>').join("");}
function updateNav(){const collapsed=document.body.classList.contains("nav-collapsed");$("collapse-nav").setAttribute("aria-expanded",String(!collapsed));document.querySelectorAll("[data-page]").forEach(el=>el.title=pageInfo[el.dataset.page][0]);}
document.body.classList.toggle("nav-collapsed",prefs.get("quant-nav-collapsed",false));updateNav();
$("collapse-nav").onclick=()=>{document.body.classList.toggle("nav-collapsed");prefs.set("quant-nav-collapsed",document.body.classList.contains("nav-collapsed"));updateNav();chart?.resize();};
if (selectedMarket === "CN") {
  $("system-data-coverage").innerHTML = marketDataCoverageTable(selectedMarket);
  load();
  setInterval(() => { if (!document.hidden) load(); }, 15000);
}
