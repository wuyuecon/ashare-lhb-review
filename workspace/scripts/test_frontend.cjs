const assert=require('node:assert/strict');
const {money,esc,seatStats,comparable,csvText}=require('../web/app.js');
const s=(name,id,buy,sell)=>({name,seat_id:id,buy,sell});
const events=[{code:'600001',name:'样本一',buy:[s('营业部甲','a',100,null),s('机构专用','x',80,30)],sell:[s('营业部甲','a',null,70)]},{code:'000001',name:'样本二',buy:[s('营业部甲','a',50,10)],sell:[s('营业部乙','b',12,60)]}];
const rows=seatStats(events);
assert.equal(rows.length,2);
const a=rows.find(r=>r.key==='a');
assert.equal(a.buy,150);assert.equal(a.sell,70);assert.equal(a.count,2);
assert.equal(rows.find(r=>r.key==='b').buy,0); // 买榜金额未上榜为0，不等于营业部实际买入0。
assert.equal(comparable([...events,events[0]]).length,1);
assert.equal(money(null),'—');assert.equal(money(0),'0.00万');
assert.equal(esc('<img src=x onerror="evil">'),'&lt;img src=x onerror=&quot;evil&quot;&gt;');
const missing=seatStats([{code:'600002',name:'缺测',buy:[s('营业部甲','a',null,0)],sell:[]}]);
assert.equal(missing[0].buy,null);
const sample={...events[0],period:'daily',market:'主板',change:-2,buy_total:1000,sell_total:1200,net:-200,reasons:['模拟原因']};
const csv=csvText('2026-11-19',[sample]);
assert.equal(csv.split('\r\n').length,2);
assert.ok(csv.includes('"600001"'));
assert.ok(!csv.includes('营业部甲')); // 导出股票汇总，不混入席位明细。
assert.ok(csv.includes('"-')&&!csv.includes('"\'-')); // 负数保持数值。
console.log('Frontend: offline seat statistics, formatting and CSV checks passed.');
