'use strict';
// 跨日研究只记录公开榜内出现，不把未上榜解释为零交易或清仓。
const LhbResearch = (()=>{
  const escape=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const num=(n,d=1)=>n==null?'—':Number(n).toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d});
  const percent=n=>n==null?'—':num(n)+'%';
  const amount=n=>n==null?'—':Math.abs(n)>=1e8?num(n/1e8,2)+'亿':num(n/1e4,0)+'万';
  const tone=n=>n==null?'':n>0?'pos':n<0?'neg':'';
  const key=s=>s.seat_id&&s.seat_id!=='0'?s.seat_id:s.name;
  const eligible=(s,include=false)=>!/机构专用|股通专用|交易单元|自然人|中小投资者/.test(s.name)&&(include||!/东方财富/.test(s.name));
  const short=s=>s.replace(/股份有限公司|有限责任公司|有限公司/g,'').replace(/证券营业部$/,'');
  const height=n=>n==null?'待核验':n===0?'未封板':num(n,0)+'板';
  function matrix(entries,period='daily',include=false){
    const map=new Map();
    entries.forEach((entry,i)=>entry.events.filter(e=>e.period===period).forEach(e=>['buy','sell'].forEach(side=>e[side].forEach(s=>{
      if(!eligible(s,include))return;
      const id=key(s);
      if(!map.has(id))map.set(id,{key:id,name:s.name,cells:entries.map(()=>({buy:[],sell:[],events:new Set()}))});
      const cell=map.get(id).cells[i];cell[side].push({value:s[side],id:e.id});cell.events.add(e.id);
    }))));
    return [...map.values()].sort((a,b)=>b.cells.filter(c=>c.events.size).length-a.cells.filter(c=>c.events.size).length||a.name.localeCompare(b.name));
  }
  function behavior(row,index){
    const cell=row.cells[index],prior=row.cells.slice(0,index);
    if(!cell?.events.size)return '该日未见于所选榜';
    const before=prior.some(c=>c.events.size),last=index>0&&prior[index-1].events.size>0;
    const labels=[last?'连续交易日上榜':before?'窗口内再次出现':'窗口内首次观察'];
    if(cell.buy.length&&cell.sell.length)labels.push('当日双榜');
    else if(cell.sell.length&&prior.some(c=>c.buy.length))labels.push('此前买榜后出现卖榜');
    else labels.push(cell.buy.length?'买榜出现':'卖榜出现');
    if(cell.events.size>1)labels.push('多口径分列');
    return labels.join(' · ');
  }
  function pointLabel(entry){return !entry.record_available?'记录缺失':entry.events.length?`${entry.events.some(e=>e.period==='daily')?'单日':''}${entry.events.some(e=>e.period==='daily')&&entry.events.some(e=>e.period==='multi')?' / ':''}${entry.events.some(e=>e.period==='multi')?'累计':''}`:'未上榜';}
  function candleLayout(entries,width=800,height=310){
    const valid=q=>q&&['open','high','low','close'].every(k=>Number.isFinite(q[k])&&q[k]>0)
      &&q.low<=Math.min(q.open,q.close)&&q.high>=Math.max(q.open,q.close);
    const quotes=entries.filter(e=>valid(e.context)).map(e=>e.context);
    if(!quotes.length)return null;
    const left=52,right=14,top=16,bottom=height-32,step=(width-left-right)/entries.length;
    const low=Math.min(...quotes.map(q=>q.low)),high=Math.max(...quotes.map(q=>q.high));
    const pad=Math.max(high-low,high*.02)*.08,min=low-pad,max=high+pad;
    const y=price=>top+(max-price)/(max-min)*(bottom-top);
    return {width,height,left,right,top,bottom,step,low,high,
      ticks:Array.from({length:5},(_,i)=>{const price=max-(max-min)*i/4;return {price,y:y(price)};}),
      bars:entries.map((e,i)=>{
        const q=e.context,x=left+(i+.5)*step;
        if(!valid(q))return {date:e.date,x,valid:false};
        return {date:e.date,x,valid:true,width:Math.min(22,step*.58),
          open:q.open,high:q.high,low:q.low,close:q.close,
          highY:y(q.high),lowY:y(q.low),openY:y(q.open),closeY:y(q.close),
          direction:q.close>q.open?'up':q.close<q.open?'down':'flat'};
      })};
  }
  return {escape,num,percent,amount,tone,key,eligible,short,height,matrix,behavior,pointLabel,candleLayout};
})();
if(typeof module!=='undefined')module.exports=LhbResearch;
if(typeof document!=='undefined')(()=>{
  const {escape:E,num:N,percent:P,amount:M,tone:C,key,eligible,short,height:H,matrix,behavior,pointLabel,candleLayout}=LhbResearch;
  const $=id=>document.getElementById(id);
  const state={day:null,review:null,code:null,study:null,selected:null,period:'daily',include:false,lowAll:false,repeatAll:false,version:0,studyVersion:0,busy:false};
  const stock=r=>`<button class="stock-name" data-study="${E(r.code)}">${E(r.name)}</button><small>${E(r.code)}</small>`;
  const change=n=>`<span class="${C(n)}">${P(n)}</span>`;
  const count=(n,unit)=>n==null?'—':n+unit;
  const phasePoolCheck=pool=>!pool||pool.status==='missing'?'缺数据':pool.status==='partial'?`核验 ${pool.checked}/${pool.total}`:'已核验';
  const empty=(text,n=1)=>`<tr><td colspan="${n}" class="empty">${E(text)}</td></tr>`;
  const table=(headers,body,cls='')=>`<table class="research-table ${cls}"><thead><tr>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table>`;
  async function get(url,options){const r=await fetch(url,{cache:'no-store',...options});const b=await r.json();if(!r.ok)throw Error(b.error||'请求失败');return b;}
  function coreSeats(events){
    const daily=events.filter(e=>e.period==='daily');
    if(!daily.length)return events.length?'<span class="muted">仅累计榜，点击查看</span>':'<span class="muted">当日未上榜</span>';
    if(daily.length>1)return '<span class="muted">单日多口径，点击分列查看</span>';
    const rows=daily[0].buy.filter(s=>eligible(s,state.include)).slice(0,2);
    return rows.length?rows.map(s=>`<div title="${E(s.name)}">${E(short(s.name))} <span class="pos">${M(s.buy)}</span></div>`).join(''):'<span class="muted">未见符合筛选的买榜席位</span>';
  }
  function renderReview(){
    const v=state.review;if(!v)return;
    const verified=Object.values(v.market_coverage).filter(Boolean).length;
    const sync=v.sync||{};
    $('research-status').textContent=`龙虎榜 ${v.complete_days}/${v.window_days} 日已归档 · ${v.window_start} — ${v.window_end} · 截至复盘日的涨停池已核验 ${verified}/${v.observed_days} 日${sync.running?` · ${sync.stage} ${sync.done}/${sync.total}`:''}${sync.errors?.length?` · ${sync.errors.length}项补数失败，可重试`:''}`;
    $('sync-window').disabled=Boolean(sync.running);
    const p=v.phase;
    const pools=p.pool_checks;
    const coverage=pools?`当日${phasePoolCheck(pools.today)} · 前日${phasePoolCheck(pools.previous)}`:'';
    const tentative=p.label==='涨停池部分核验'?' · 暂列':'';
    $('phase-summary').innerHTML=`<div class="phase-verdict"><div class="kicker">本日观察</div><strong>${E(p.label)}</strong><p>${E(coverage)}${coverage?'<br>':''}${p.evidence.map(E).join('<br>')}</p></div>
      <div class="phase-stat"><span>此前高位晋级${tentative}</span><strong>${p.high_promoted??'—'}<small> / ${p.high_count??'—'}</small></strong><p>此前 ≥ ${p.threshold??'—'} 板 · ${P(p.high_rate)}</p></div>
      <div class="phase-stat"><span>此前1–2板晋级${tentative}</span><strong>${p.low_promoted??'—'}<small> / ${p.low_count??'—'}</small></strong><p>${P(p.low_rate)}</p></div>
      <div class="phase-stat"><span>今日高度 / 首板数</span><strong>${count(p.highest,'板')}<small> / ${count(p.first_count,'只')}</small></strong><p>主板非ST${pools?' · '+E(phasePoolCheck(pools.today)):''}</p></div>`;
    const rows=v.phases.map(r=>{
      const checks=r.pool_checks;
      const brokenPending=checks&&(checks.previous.status==='partial'||checks.earlier.status==='partial');
      return `<tr><td>${r.date.slice(5)}</td><td>${count(r.highest,'板')} / ${count(r.first_count,'只')}</td>
        <td>${r.high_promoted??'—'}/${r.high_count??'—'} <small>${P(r.high_rate)}</small></td>
        <td>${change(r.high_median)}<small>行情 ${r.high_quotes}/${r.high_count??'—'}</small></td>
        <td>${r.high_deep??'—'} / ${r.high_quotes}</td><td>${r.low_promoted??'—'}/${r.low_count??'—'} <small>${P(r.low_rate)}</small></td>
        <td>${change(r.broken_median)}<small>行情 ${r.broken_quotes}/${r.broken_count??'—'}${brokenPending&&r.broken_count!=null?' · 暂列':''}</small></td>
        <td>${E(r.label)}${checks?`<small>当日${E(phasePoolCheck(checks.today))} · 前日${E(phasePoolCheck(checks.previous))}</small>`:''}</td></tr>`;
    });
    $('phase-table').innerHTML=table(['交易日','最高板 / 首板数','高位晋级','高位涨幅中位数','跌幅≥5% / 行情样本','低板晋级','昨日断板股反馈','观察'],rows.join(''));
    renderHigh();renderLowOptions();renderLow();renderRepeat();
  }
  function relayRows(rows){return rows.map(r=>`<tr><td>${stock(r)}<span class="badge">${r.new_high?'今日新晋高位':r.broken_from_height?`断板前${r.broken_from_height}板`:'此前高位样本'}</span></td><td>${H(r.previous_height)} → ${H(r.height)}<small>${change(r.change)}</small></td><td>${P(r.prior5)} / ${P(r.prior10)}</td><td class="wrap">${E(r.style)}<small>量比 ${N(r.volume_ratio,2)} · 换手 ${P(r.turnover)}${r.first?' · 首封 '+E(r.first):''}</small></td><td class="seat-preview">${coreSeats(r.events)}</td></tr>`).join('');}
  function renderHigh(){
    const v=state.review;if(!v)return;
    const rows=[...v.high,...(v.new_high||[])];
    $('high-count').textContent=`此前高位 ${v.high.length} 只 · 今日新晋 ${(v.new_high||[]).length} 只`;
    const heads=['股票','梯队变化 / 当日反馈','此前5日 / 10日涨幅','股票当日特征','单日买榜研究席位 · 前2席'];
    $('high-table').innerHTML=table(heads,relayRows(rows)||empty(v.market_coverage[v.date]?'当前无可核验高位样本':'涨停池缺失，暂不判定高位梯队',5));
    const brokenCount=Object.hasOwn(v,'broken_count')?v.broken_count:v.phase.broken_count;
    $('broken-title').textContent=`昨日断板的高位股，今天如何反馈 · ${brokenCount??'待核验'}${brokenCount!=null?'只':''}`;
    $('broken-table').innerHTML=table(heads,relayRows(v.broken)||empty(brokenCount===0?'该日没有符合此前高位定义的昨日断板样本':'前序涨停池不足，断板样本待核验',5));
  }
  function renderLowOptions(){
    const prior=$('low-group').value;const groups=new Map();
    state.review.low.forEach(r=>{
      if(r.industry)groups.set('i:'+r.industry,'行业 · '+r.industry);
      r.themes.forEach(t=>groups.set('t:'+t.code,'概念 · '+t.name));
    });
    $('low-group').innerHTML='<option value="">全部低板</option>'+[...groups].sort((a,b)=>a[1].localeCompare(b[1],'zh')).map(([k,v])=>`<option value="${E(k)}">${E(v)}</option>`).join('');
    if(groups.has(prior))$('low-group').value=prior;
  }
  function renderLow(){
    if(!state.review)return;
    const group=$('low-group').value,position=$('low-position').value;
    const rows=state.review.low.filter(r=>(!group||(group.startsWith('i:')?r.industry===group.slice(2):r.themes.some(t=>t.code===group.slice(2))))&&(!position||r.prior5!=null&&(position==='fresh'?r.prior5<20:r.prior5>=20)));
    $('low-count').textContent=`${rows.length} 只候选 · ${rows.filter(r=>r.events.length).length} 只当日上榜`;
    $('low-more').textContent=state.lowAll?'收起':'展开全部';$('low-more').disabled=rows.length<=8;
    $('low-table').innerHTML=table(['股票 / 所属行业','今日板数','此前5日 / 10日涨幅','首封 → 最后封板','开板 / 换手 / 量比','窗口内首次观察涨停','榜单'],(state.lowAll?rows:rows.slice(0,8)).map(r=>`<tr><td>${stock(r)}<small>${E(r.industry||'行业待核验')}</small></td><td>${H(r.height)}<small>${H(r.previous_height)} → 今日</small></td><td>${change(r.prior5)} / ${change(r.prior10)}<small>${E(r.position)}</small></td><td>${E(r.first||'—')} → ${E(r.last||'—')}</td><td>${r.breaks??'—'}次 / ${P(r.turnover)} / ${N(r.volume_ratio,2)}</td><td>${r.first_seen_up.slice(5)}<small>${r.up_history_complete?'窗口记录完整':'有历史缺口，仅为已观察首次'}</small></td><td>${r.events.some(e=>e.period==='daily')?'单日':''}${r.events.some(e=>e.period==='multi')?' 累计':''}${!r.events.length?'未上榜':''}</td></tr>`).join('')||empty(state.review.pool_error||'当前筛选没有已核验低板候选',7));
  }
  function renderRepeat(){
    if(!state.review)return;
    const query=$('repeat-search').value.trim();
    const rows=state.review.recurring.filter(r=>(query?[r.code,r.name].join(' ').includes(query):r.dates.length>=2));
    $('repeat-count').textContent=`截至 ${state.day} · 观察 ${state.review.observed_days} 个交易日 · ${rows.length} 只`;
    $('repeat-more').textContent=state.repeatAll?'收起':'展开全部';$('repeat-more').disabled=rows.length<=8;
    $('repeat-table').innerHTML=table(['股票','上榜天数','单日榜 / 累计榜天数','首次 → 最近上榜','最近上榜日特征','日期足迹'],(state.repeatAll?rows:rows.slice(0,8)).map(r=>`<tr><td>${stock(r)}</td><td><strong>${r.dates.length}</strong></td><td>${r.daily_dates.length} / ${r.multi_dates.length}</td><td>${r.dates[0].slice(5)} → ${r.dates.at(-1).slice(5)}</td><td>${E(r.context.style)}</td><td><div class="date-dots" aria-label="上榜日期" title="${r.dates.join('、')}">${state.review.window_dates.filter(d=>d<=state.day).map(d=>`<span class="${r.dates.includes(d)?'on':''}" title="${d}${r.dates.includes(d)?' 上榜':' 未上榜或待补齐'}"></span>`).join('')}</div></td></tr>`).join('')||empty('当前没有匹配的个股',6));
  }
  async function loadReview(day,clear=false){
    const version=++state.version;state.day=day;
    if(clear){state.studyVersion++;state.review=null;state.study=null;state.code=null;state.lowAll=false;state.repeatAll=false;$('study-title').textContent='点击上方股票，展开时间轴';$('study-overview').hidden=true;$('study-timeline').innerHTML='';$('study-chart').innerHTML='';$('study-body').innerHTML='';$('study-status').textContent='';$('research-status').textContent='正在载入 '+day+' 的研究档案…';['phase-summary','phase-table','high-table','broken-table','low-table','repeat-table'].forEach(id=>$(id).innerHTML='<div class="empty">正在读取…</div>');}
    try{const v=await get('/api/review?date='+day);if(version!==state.version)return;state.review=v;renderReview();}
    catch(e){if(version===state.version)$('research-status').textContent='研究数据暂不可用：'+e.message;}
  }
  async function openStudy(code,scroll=false){
    const version=++state.studyVersion;state.code=code;state.study=null;
    $('study-title').textContent=code+' · 正在读取';$('study-overview').hidden=true;$('study-body').innerHTML='';$('study-timeline').innerHTML='';$('study-chart').innerHTML='';$('study-status').textContent='';
    if(scroll)$('study-section').scrollIntoView({behavior:'smooth',block:'start'});
    try{const v=await get(`/api/trajectory?date=${state.day}&code=${code}`);if(version!==state.studyVersion)return;state.study=v;state.selected=v.dates.at(-1);renderStudy();}
    catch(e){if(version===state.studyVersion)$('study-status').textContent=e.message;}
  }
  function renderChart(){
    if(!state.study)return;
    const entries=state.study.entries,selected=entries.find(e=>e.date===state.selected),q=selected.context;
    const model=candleLayout(entries,Math.max(280,Math.floor($('study-chart').clientWidth)));
    const quote=`<div class="candle-quote"><strong>${state.selected}</strong><span>开 <b>${N(q.open,2)}</b></span><span>高 <b>${N(q.high,2)}</b></span><span>低 <b>${N(q.low,2)}</b></span><span>收 <b>${N(q.close,2)}</b></span></div>`;
    if(!model){$('study-chart').innerHTML=quote+'<div class="candle-empty">本窗口缺少完整开高低收，暂不绘制日K线。<br>右侧上榜记录仍可查看。</div>';return;}
    const m=model,every=Math.ceil(entries.length/6);
    const grid=m.ticks.map(t=>`<g class="candle-grid"><line x1="${m.left}" x2="${m.width-m.right}" y1="${t.y}" y2="${t.y}"/><text x="${m.left-9}" y="${t.y+4}" text-anchor="end">${N(t.price,2)}</text></g>`).join('');
    const bars=m.bars.map((b,i)=>{
      const e=entries[i],active=b.date===state.selected;
      const label=`${b.date} ${b.valid?`开${N(b.open,2)} 高${N(b.high,2)} 低${N(b.low,2)} 收${N(b.close,2)}`:'完整行情缺失'} · ${pointLabel(e)}`;
      const shape=b.valid?`<line class="candle-wick" x1="${b.x}" x2="${b.x}" y1="${b.highY}" y2="${b.lowY}"/>${b.direction==='flat'?`<line class="candle-doji" x1="${b.x-b.width/2}" x2="${b.x+b.width/2}" y1="${b.openY}" y2="${b.openY}"/>`:`<rect class="candle-body" x="${b.x-b.width/2}" y="${Math.min(b.openY,b.closeY)}" width="${b.width}" height="${Math.max(1,Math.abs(b.openY-b.closeY))}"/>`}`:`<text class="candle-missing" x="${b.x}" y="${(m.top+m.bottom)/2}" text-anchor="middle">—</text>`;
      const dateLabel=i===0||i===entries.length-1||(i%every===0&&entries.length-1-i>=Math.ceil(every/2));
      return `<g class="candle-day ${b.direction||'missing'} ${active?'active':''}" data-study-date="${b.date}" role="button" tabindex="0" aria-pressed="${active}" aria-label="${E(label)}"><title>${E(label)}</title><rect class="candle-hit" x="${b.x-m.step/2}" y="${m.top-5}" width="${m.step}" height="${m.bottom-m.top+17}"/>${shape}${e.events.length?`<circle class="candle-listed" cx="${b.x}" cy="${m.bottom+7}" r="2.5"/>`:''}${dateLabel?`<text class="candle-date" x="${b.x}" y="${m.height-5}" text-anchor="middle">${b.date.slice(5)}</text>`:''}</g>`;
    }).join('');
    $('study-chart').innerHTML=quote+`<svg viewBox="0 0 ${m.width} ${m.height}" role="group" aria-label="${E(state.study.name)}前复权日K线" class="candlestick-chart">${grid}${bars}</svg><p class="candle-caption">上下影线为日内高低价 · 底部圆点为上榜日 · 点击K线联动席位${m.bars.some(b=>!b.valid)?' · 缺失行情留空':''}</p>`;
  }
  function renderStudy(){
    const v=state.study;if(!v)return;
    $('study-title').innerHTML=`<strong>${E(v.name)}</strong> <span class="muted">${v.code} · 截至 ${v.as_of}</span>`;
    $('study-status').textContent=`本窗口 ${v.dates.length} 个交易日 · 榜单已核验 ${v.complete_days} 日 · 上榜 ${v.appearance_days} 日。未上榜不代表未交易；连续上榜不代表同一资金持续持仓。`;
    $('study-overview').hidden=false;
    renderChart();
    $('study-timeline').innerHTML=[...v.entries].reverse().map(e=>`<button data-study-date="${e.date}" class="day-cell ${e.events.length?'has-event':''} ${e.date===state.selected?'active':''}" aria-pressed="${e.date===state.selected}" aria-label="${e.date} ${pointLabel(e)}"><span>${e.date.slice(5)}</span><strong>${pointLabel(e)}</strong><small>${change(e.context.change)}</small><small>${H(e.context.height)}</small></button>`).join('');
    renderStudyBody();
    const timeline=$('study-timeline'),active=timeline.querySelector('.active');
    if(active)timeline.scrollTop+=active.getBoundingClientRect().top-timeline.getBoundingClientRect().top-timeline.clientHeight/2+active.clientHeight/2;
  }
  function revealColumn(container,cell){
    if(!cell||container.scrollWidth<=container.clientWidth)return;
    container.scrollLeft+=cell.getBoundingClientRect().left-container.getBoundingClientRect().left-container.clientWidth/2+cell.clientWidth/2;
  }
  function renderStudyBody(){
    const v=state.study;if(!v)return;
    const index=v.dates.indexOf(state.selected),entry=v.entries[index],ctx=entry.context;
    const events=entry.events.filter(e=>e.period===state.period),rows=matrix(v.entries,state.period,state.include);
    const cellText=c=>c.events.size>1?'多口径':c.buy.length&&c.sell.length?'买 / 卖':c.buy.length?'买':c.sell.length?'卖':'·';
    const cellsTitle=c=>[...c.buy.map(x=>'买榜 '+M(x.value)),...c.sell.map(x=>'卖榜 '+M(x.value))].join('；')||'未见于此榜，不等于没有交易';
    const matrixHtml=table(['营业部 / 观察次数',...v.dates.map(d=>d.slice(5))],rows.map(row=>`<tr><td title="${E(row.name)}">${E(short(row.name))}<small>${row.cells.filter(c=>c.events.size).length} 日 · ${E(behavior(row,index))}</small></td>${row.cells.map((c,i)=>`<td class="${v.dates[i]===state.selected?'selected-cell':''}"><button data-study-date="${v.dates[i]}" title="${E(cellsTitle(c))}" class="matrix-cell ${c.buy.length?'pos':c.sell.length?'neg':''}">${v.entries[i].record_available?cellText(c):'?'}</button></td>`).join('')}</tr>`).join('')||empty('所选周期没有符合筛选的研究席位',v.dates.length+1),'seat-matrix');
    function detailsTable(side,e){return `<div><h3>${side==='buy'?'买入前五':'卖出前五'} <small class="muted">公开披露 · 金额</small></h3>${table(['营业部','买入','卖出'],e[side].map(s=>`<tr><td>${s.rank}. ${E(s.name)}${eligible(s,state.include)?'<span class="badge">研究席位</span>':''}</td><td class="pos">${M(s.buy)}</td><td class="neg">${M(s.sell)}</td></tr>`).join('')||empty('未取得席位明细',3))}</div>`;}
    const eventHtml=events.map(e=>`<details class="event-card" ${events.length===1?'open':''}><summary>${E(state.selected)} · ${state.period==='daily'?'单日榜':'累计榜'} · ${E(e.reasons.join('；'))}</summary><p class="note">披露汇总：买入 ${M(e.buy_total)} / 卖出 ${M(e.sell_total)} / 净额 ${M(e.net)}。${e.warnings.map(E).join('；')}</p><div class="study-sides">${detailsTable('buy',e)}${detailsTable('sell',e)}</div></details>`).join('');
    $('study-body').innerHTML=`<div class="study-facts"><div><span>选中日期</span><strong>${state.selected}</strong></div><div><span>此前 → 当日</span><strong>${H(ctx.previous_height)} → ${H(ctx.height)}</strong></div><div><span>当日涨幅</span><strong>${change(ctx.change)}</strong></div><div><span>此前5日 / 10日</span><strong>${P(ctx.prior5)} / ${P(ctx.prior10)}</strong></div></div><p class="note">当日特征：${E(ctx.style)} · 首封 ${E(ctx.first||'—')} / 最后封板 ${E(ctx.last||'—')} · 开板 ${ctx.breaks??'—'} 次 · 换手 ${P(ctx.turnover)} · 量比 ${N(ctx.volume_ratio,2)}</p><div class="study-period"><div class="segments"><button data-study-period="daily" class="${state.period==='daily'?'active':''}" aria-pressed="${state.period==='daily'}">单日榜轨迹</button><button data-study-period="multi" class="${state.period==='multi'?'active':''}" aria-pressed="${state.period==='multi'}">累计榜轨迹</button></div><span class="muted">${state.period==='daily'?'买 / 卖表示进入对应前五；悬停查看金额':'列日期为披露日，累计期间可能重叠，不能串成逐日持仓'}</span></div><div class="scroll matrix-scroll">${matrixHtml}</div><p class="note">“首次、再次、连续”均限定当前观察窗口；“买榜后卖榜”仅是披露顺序，不推断建仓、加仓、做T或清仓。· 表示未见于所选榜，? 表示榜单记录缺失。多口径不相加。席位名称可能随营业部更名变化，以来源ID连接。</p>${eventHtml||`<div class="empty">${!entry.record_available?'该日记录尚未补齐':entry.events.length?'该日没有所选周期披露，可切换另一周期':'该日未上龙虎榜，行情仍保留用于跟踪反馈'}</div>`}<div class="study-links"><a href="https://data.eastmoney.com/stock/lhb/${v.code}.html" target="_blank" rel="noopener">原始龙虎榜 ↗</a><a href="https://quote.eastmoney.com/${v.code.startsWith('6')?'sh':'sz'}${v.code}.html" target="_blank" rel="noopener">日K与分时 ↗</a></div><div class="detail-note"><label for="study-note">这一阶段的学习笔记<textarea id="study-note" maxlength="5000" placeholder="当时位置和题材 / 候选买点需要什么分时证据 / 席位变化 / 后续是否验证"></textarea></label><span id="study-note-status" class="muted">按股票与选中日期保存到当前浏览器</span></div>`;
    const noteKey=`lhb-study-note-v1:${v.code}:${state.selected}`;try{$('study-note').value=localStorage.getItem(noteKey)||'';}catch{}
    $('study-note').oninput=()=>{try{localStorage.setItem(noteKey,$('study-note').value);$('study-note-status').textContent='已保存到当前浏览器';}catch{$('study-note-status').textContent='保存失败，请复制保留';}};
    const scroller=$('study-body').querySelector('.matrix-scroll');
    revealColumn(scroller,scroller.querySelector('.selected-cell'));
  }
  document.addEventListener('click',event=>{
    const stockButton=event.target.closest('[data-study]');if(stockButton){openStudy(stockButton.dataset.study,true);return;}
    const date=event.target.closest('[data-study-date]');if(date&&state.study){state.selected=date.dataset.studyDate;renderStudy();return;}
    const period=event.target.closest('[data-study-period]');if(period){state.period=period.dataset.studyPeriod;renderStudyBody();}
  });
  $('study-chart').addEventListener('keydown',event=>{
    const candle=event.target.closest('[data-study-date]');
    if(candle&&['Enter',' '].includes(event.key)){
      event.preventDefault();state.selected=candle.dataset.studyDate;renderStudy();
      $('study-chart').querySelector(`[data-study-date="${state.selected}"]`)?.focus({preventScroll:true});
    }
  });
  new ResizeObserver(()=>{if(state.study&&!$('study-overview').hidden)renderChart();}).observe($('study-chart'));
  $('include-eastmoney').onchange=()=>{state.include=$('include-eastmoney').checked;renderHigh();renderStudyBody();};
  $('low-group').onchange=renderLow;$('low-position').onchange=renderLow;
  $('low-more').onclick=()=>{state.lowAll=!state.lowAll;renderLow();};
  $('repeat-more').onclick=()=>{state.repeatAll=!state.repeatAll;renderRepeat();};$('repeat-search').oninput=renderRepeat;
  $('sync-window').onclick=async()=>{try{await get('/api/sync',{method:'POST'});await loadReview(state.day);}catch(e){$('research-status').textContent=e.message;}};
  window.addEventListener('lhb-date',e=>loadReview(e.detail.day,true));
  const day=window.lhbCurrentDay?.();if(day)loadReview(day,true);
  setInterval(()=>{if(state.day&&!state.busy){state.busy=true;loadReview(state.day).finally(()=>state.busy=false);}},20000);
})();
