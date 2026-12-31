'use strict';
const fmt = (n,d=2) => n == null || !Number.isFinite(Number(n)) ? '—' : Number(n).toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d});
const money = n => n == null ? '—' : Math.abs(n)>=1e8 ? fmt(n/1e8)+'亿' : fmt(n/1e4)+'万';
const esc = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct = n => n == null ? '—' : fmt(n)+'%';
const sign = n => n == null ? '' : n>0 ? 'pos' : n<0 ? 'neg' : '';
const anonymous = name => /机构专用|股通专用|交易单元|自然人|中小投资者/.test(name);
const seatKey = s => s.seat_id || s.name;
function comparable(events) {
  const counts = new Map();
  events.forEach(e=>counts.set(e.code,(counts.get(e.code)||0)+1));
  return events.filter(e=>counts.get(e.code)===1);
}
function seatStats(events) {
  const map = new Map();
  comparable(events).forEach(e=>['buy','sell'].forEach(side=>e[side].forEach(s=>{
    if(anonymous(s.name)) return;
    const key=seatKey(s);
    if(!map.has(key)) map.set(key,{key,name:s.name,buy:0,sell:0,buyMissing:false,sellMissing:false,stocks:new Map()});
    const row=map.get(key);
    if(s[side]==null) row[side+'Missing']=true; else row[side]+=s[side];
    row.stocks.set(e.code,e.name);
  })));
  return [...map.values()].map(r=>({...r,buy:r.buyMissing?null:r.buy,sell:r.sellMissing?null:r.sell,count:r.stocks.size,stocks:[...r.stocks].map(([code,name])=>({code,name}))}));
}
function csvText(day,events) {
  const cell=v=>'"'+(typeof v==='number'?String(v):String(v??'').replace(/^[=+@\-]/,"'$&")).replace(/"/g,'""')+'"';
  const rows=[['日期','周期','股票代码','名称','市场','涨跌幅(%)','买入额(元)','卖出额(元)','榜单净额(元)','换手率(%)','上榜原因'],...events.map(e=>[day,e.period==='daily'?'单日':'累计',e.code,e.name,e.market,e.change,e.buy_total,e.sell_total,e.net,e.turnover,e.reasons.join('；')])];
  return '\ufeff'+rows.map(r=>r.map(cell).join(',')).join('\r\n');
}
function previousSession(day,dates) {
  return day ? dates.filter(d=>d<day).sort().at(-1)||null : null;
}
if(typeof module !== 'undefined') module.exports={fmt,money,esc,anonymous,comparable,seatStats,csvText,previousSession};
if(typeof document !== 'undefined') {
const $=id=>document.getElementById(id);
let state={day:null,defaultDate:null,dates:[],follow:true,period:'daily',data:null,selected:null,loading:false,version:0};
let watched;
try{watched=new Set(JSON.parse(localStorage.getItem('lhb-watch-v1')||'[]'));}catch{watched=new Set();}
function noteKey(e){return 'lhb-note-v1:'+state.day+':'+e.id;}
function status(message,error=false){$('status').textContent=message;$('status').classList.toggle('error',error);}
function events(){return (state.data?.events||[]).filter(e=>e.period===state.period);}
function filtered(){
  const q=$('search').value.trim().toLowerCase(), market=$('market').value, only=$('watch-only').checked;
  const key=$('sort').value;
  return events().filter(e=>(!market||e.market.includes(market))&&(!q||[e.name,e.code,...e.buy.map(s=>s.name),...e.sell.map(s=>s.name)].join(' ').toLowerCase().includes(q))&&(!only||[...e.buy,...e.sell].some(s=>!anonymous(s.name)&&watched.has(seatKey(s)))))
    .sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity)||a.code.localeCompare(b.code));
}
function watchButton(s){return anonymous(s.name)?'':`<button class="watch" data-watch="${esc(seatKey(s))}" aria-label="${watched.has(seatKey(s))?'取消关注':'关注'}${esc(s.name)}" title="关注营业部">${watched.has(seatKey(s))?'★':'☆'}</button>`;}
function render(){
  const list=filtered(), unique=comparable(list), daily=state.period==='daily';
  $('daily-count').textContent=new Set((state.data?.events||[]).filter(e=>e.period==='daily').map(e=>e.code)).size;
  $('multi-count').textContent=new Set((state.data?.events||[]).filter(e=>e.period==='multi').map(e=>e.code)).size;
  const sum=k=>unique.length&&unique.every(e=>e[k]!=null)?unique.reduce((n,e)=>n+e[k],0):null;
  const metrics=[['上榜股票',state.data?String(new Set(list.map(e=>e.code)).size):'—','当前筛选 · '+(daily?'单日榜':'累计榜')],['榜单买入额',daily?money(sum('buy_total')):'—',daily?'同股无歧义记录合计':'期间可能重叠，不作合计'],['榜单卖出额',daily?money(sum('sell_total')):'—',daily?'公开披露范围内':'逐条查看席位明细'],['榜单净额',daily?money(sum('net')):'—',daily?'买入额 − 卖出额':'累计交易不能拆成单日']];
  $('metrics').innerHTML=metrics.map(([label,value,sub],i)=>`<div class="metric"><span>${label}</span><strong class="${i===3&&daily?sign(sum('net')):''}">${value}</strong><small>${sub}</small></div>`).join('');
  $('metric-note').textContent=state.data?`A股披露 ${state.data.raw_count} 条 · 全日 ${state.data.stock_count} 只股票 · 折叠同口径单日重复披露 ${state.data.collapsed} 条。${list.length!==unique.length?'当前有同股多口径记录，相关股票已排除合计与营业部排名。':'汇总额按当前筛选计算。'} `:'等待真实榜单，不以零代替缺测。';
  $('result-count').textContent=`${new Set(list.map(e=>e.code)).size} 只 / ${list.length} 条`;
  if(!list.some(e=>e.id===state.selected)) state.selected=list[0]?.id||null;
  $('stock-body').innerHTML=list.length?list.map(e=>`<tr class="${e.id===state.selected?'selected':''}"><td><button class="stock-name" data-stock="${esc(e.id)}">${esc(e.name)}</button><small>${esc(e.code)} · ${esc(e.market)}</small>${e.reasons.length>1?`<span class="badge">${e.reasons.length} 项原因已合并</span>`:''}${e.warnings.length?'<span class="badge">口径提示</span>':''}</td><td class="${sign(e.change)}">${pct(e.change)}</td><td>${money(e.buy_total)}</td><td>${money(e.sell_total)}</td><td class="${sign(e.net)}">${money(e.net)}</td><td>${pct(e.turnover)}</td></tr>`).join(''):`<tr><td colspan="6" class="empty">${!state.data?'等待数据返回…':!events().length?'该日期暂无此类披露。':'当前筛选没有匹配股票。'}</td></tr>`;
  renderDetail(list.find(e=>e.id===state.selected));
  renderSeats(list);
  document.querySelectorAll('[data-period]').forEach(b=>{b.classList.toggle('active',b.dataset.period===state.period);b.setAttribute('aria-pressed',String(b.dataset.period===state.period));});
  $('export').disabled=!list.length;
}
function renderDetail(e){
  if(!e){$('detail').innerHTML='<div class="empty">选择一只股票，查看买卖席位。</div>';return;}
  const market=({'SH':'sh','SZ':'sz','BJ':'bj'})[e.exchange] || (e.code.startsWith('6')?'sh':/^[489]/.test(e.code)?'bj':'sz');
  const sideTable=(side,title)=>`<div><div class="side-heading">${title}<span>金额：万元</span></div><table><thead><tr><th>营业部 / 席位</th><th>买入</th><th>卖出</th></tr></thead><tbody>${e[side].length?e[side].map(s=>`<tr><td><span class="rank">${s.rank}</span>${watchButton(s)}${esc(s.name)}</td><td class="pos">${fmt(s.buy==null?null:s.buy/1e4)}</td><td class="neg">${fmt(s.sell==null?null:s.sell/1e4)}</td></tr>`).join(''):'<tr><td colspan="3" class="empty">席位明细缺失</td></tr>'}</tbody></table></div>`;
  $('detail').innerHTML=`<div class="detail-head"><h3>${esc(e.name)}<small>${esc(e.code)}</small></h3><span class="${sign(e.change)}">${pct(e.change)}</span></div><div class="detail-links"><a href="https://data.eastmoney.com/stock/lhb/${e.code}.html" target="_blank" rel="noopener">原始龙虎榜 ↗</a><a href="https://quote.eastmoney.com/${market}${e.code}.html" target="_blank" rel="noopener">日K / 分时行情 ↗</a></div><div class="detail-metrics"><div>披露期成交额<strong>${money(e.amount)}</strong></div><div>流通市值<strong>${money(e.float_cap)}</strong></div><div>榜单净额占成交<strong>${pct(e.net_ratio)}</strong></div></div><div class="reason">${e.reasons.map(r=>`<div>· ${esc(r)}</div>`).join('')}</div>${e.warnings.map(w=>`<div class="warning">${esc(w)}</div>`).join('')}<div class="sides">${sideTable('buy','买入前五')}${sideTable('sell','卖出前五')}</div><p class="note">“—”为未披露金额，不代表没有交易。${state.period==='multi'?'此表为累计榜，不能还原单日买卖。':''}</p><div class="detail-note"><label for="case-note">复盘笔记<textarea id="case-note" maxlength="5000" placeholder="题材与位置 / 候选买点及证据 / 次日验证"></textarea></label><span class="muted" id="note-status">自动保存在当前浏览器</span></div>`;
  try{$('case-note').value=localStorage.getItem(noteKey(e))||'';}catch{}
  $('case-note').addEventListener('input',()=>{try{localStorage.setItem(noteKey(e),$('case-note').value);$('note-status').textContent='已保存到当前浏览器';}catch{$('note-status').textContent='浏览器存储不可用，请自行复制保存';}});
}
function renderSeats(list){
  if(state.period!=='daily'){$('seat-body').innerHTML='<tr><td colspan="6" class="empty">累计榜披露期间可能不同，营业部合计仅在单日榜展示。</td></tr>';return;}
  const key=$('seat-sort').value;
  const rows=seatStats(list).filter(r=>!$('seat-watch').checked||watched.has(r.key)).sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity));
  const max=Math.max(1,...rows.map(r=>r.buy||0));
  $('seat-body').innerHTML=rows.length?rows.map(r=>`<tr><td>${watchButton({seat_id:r.key,name:r.name})}<button class="seat-name" data-seat="${esc(r.name)}">${esc(r.name)}</button></td><td>${r.count}</td><td>${money(r.buy)}<div class="bar" style="width:${Math.max(0,(r.buy||0)/max*100)}%"></div></td><td>${money(r.sell)}</td><td class="${sign(r.buy==null||r.sell==null?null:r.buy-r.sell)}">${money(r.buy==null||r.sell==null?null:r.buy-r.sell)}</td><td>${r.stocks.map(s=>`${esc(s.name)} ${s.code}`).join(' · ')}</td></tr>`).join(''):'<tr><td colspan="6" class="empty">当前筛选暂无可统计的营业部。</td></tr>';
}
async function json(url,options){const r=await fetch(url,{cache:'no-store',...options});const b=await r.json();if(!r.ok)throw Error(b.error||'请求失败');return b;}
function dateControls(){
  const previous=previousSession(state.day,state.dates);
  $('previous').disabled=!previous;
  $('previous').title=previous?'查看 '+previous:state.day?'已到30日窗口最早交易日':'正在读取交易日历';
}
async function loadDay(day,clear=true){
  if(!day)return;
  const version=++state.version;
  if(clear){state.day=day;state.data=null;state.selected=null;render();}
  if(clear) window.dispatchEvent(new CustomEvent('lhb-date',{detail:{day}}));
  $('date').value=day;$('display-date').textContent=day;$('mode-label').textContent=state.follow?'最新交易日':'历史复盘';
  dateControls();
  try{
    const result=await json('/api/day?date='+encodeURIComponent(day));
    if(version!==state.version)return;
    const changed=result.data?.fetched_at!==state.data?.fetched_at;
    state.data=result.data;state.loading=result.loading;
    $('refresh').disabled=result.loading;
    $('updated').textContent=result.data?'获取于 '+result.data.fetched_at.slice(0,19).replace('T',' '):'尚无已保存数据';
    status(result.error||(result.loading?(result.data?'正在核验来源，当前显示已保存榜单…':'正在获取榜单与买卖席位…'):result.data?(result.data.events.length?'已载入公开榜单。点击股票查看席位，点击 ☆ 关注营业部。':'来源未返回该日榜单，请检查是否休市或稍后刷新。'):'尚无数据，请点击刷新重试。'),Boolean(result.error));
    if(changed||clear)render();
  }catch(e){if(version===state.version){status(e.message,true);$('refresh').disabled=false;state.loading=false;}}
}
async function meta(loadDefault=true){
  const m=await json('/api/meta');state.defaultDate=m.default_date;state.dates=m.dates||[];
  if(m.dates?.length){$('date').min=m.dates[m.dates.length-1];$('date').max=m.dates[0];}
  dateControls();
  if(m.error)status(m.error,true);
  if(loadDefault&&state.follow&&m.default_date&&state.day!==m.default_date)await loadDay(m.default_date);
}
document.addEventListener('click',event=>{
  const watch=event.target.closest('[data-watch]');
  if(watch){const key=watch.dataset.watch;watched.has(key)?watched.delete(key):watched.add(key);try{localStorage.setItem('lhb-watch-v1',JSON.stringify([...watched]));}catch{status('浏览器存储不可用，关注仅在本次打开期间保留',true);}render();return;}
  const stock=event.target.closest('[data-stock]');if(stock){state.selected=stock.dataset.stock;render();if(innerWidth<1150)$('detail').scrollIntoView({behavior:'smooth',block:'start'});return;}
  const seat=event.target.closest('[data-seat]');if(seat){$('search').value=seat.dataset.seat;render();$('stocks-section').scrollIntoView({behavior:'smooth'});return;}
  const tab=event.target.closest('[data-period]');if(tab){state.period=tab.dataset.period;render();}
});
['search','market','sort','watch-only','seat-sort','seat-watch'].forEach(id=>$(id).addEventListener(id==='search'?'input':'change',render));
$('clear').onclick=()=>{$('search').value='';$('market').value='';$('watch-only').checked=false;render();};
$('go-date').onclick=()=>{if(!$('date').value||!$('date').reportValidity())return;state.follow=false;loadDay($('date').value);};
$('previous').onclick=()=>{const day=previousSession(state.day,state.dates);if(!day)return;state.follow=false;loadDay(day);};
$('latest').onclick=async()=>{state.follow=true;try{await meta(false);if(state.defaultDate)await loadDay(state.defaultDate);}catch(e){status(e.message,true);}};
$('refresh').onclick=async()=>{if(!state.day)return;try{await json('/api/refresh?date='+state.day,{method:'POST'});await loadDay(state.day,false);}catch(e){status(e.message,true);}};
$('export').onclick=()=>{
  const url=URL.createObjectURL(new Blob([csvText(state.day,filtered())],{type:'text/csv;charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=`龙虎榜_${state.day}_${state.period}.csv`;a.hidden=true;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
};
meta().catch(e=>status('服务暂不可用：'+e.message,true));
setInterval(()=>{if(state.day)loadDay(state.day,false);},5000);
setInterval(()=>meta().catch(()=>{}),60000);
window.lhbCurrentDay=()=>state.day;
}
